"""Client per il router locale e per Wit.ai. Ogni chiamata passa dal Free Gate e finisce nel ledger."""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests
import soundfile as sf

from .core import FreeGate, GateError, Ledger, estimate_neurons


class CallFailed(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _clean_error(resp: requests.Response) -> str:
    return " ".join(resp.text.split())[:400]


class Client:
    def __init__(self, gate: FreeGate, ledger: Ledger, router_key: str | None, wit_token: str | None,
                 router_url: str, wit_url: str):
        self.gate = gate
        self.ledger = ledger
        self.router_key = router_key
        self.wit_token = wit_token
        self.router_url = router_url.rstrip("/")
        self.wit_url = wit_url.rstrip("/")
        self.local = requests.Session()
        self.local.trust_env = False          # il router e' locale: nessun proxy
        self.external = requests.Session()    # Wit.ai: segue le impostazioni di rete del sistema
        self._wit_times: list[float] = []

    # ------------------------------------------------------------------ comune
    def _send(self, session, provider: str, meta: dict, **kwargs) -> tuple[requests.Response, int]:
        """Invia una volta; ripete una sola volta se il server chiede di attendere poco."""
        for attempt in (1, 2):
            start = time.perf_counter()
            try:
                resp = session.post(timeout=300, **kwargs)
            except requests.RequestException as exc:
                self.ledger.add(**meta, ok=0, error=f"rete: {type(exc).__name__}: {str(exc)[:200]}")
                raise CallFailed(f"errore di rete: {type(exc).__name__}") from exc
            latency = int((time.perf_counter() - start) * 1000)
            if resp.status_code >= 400:
                self.gate.inspect_response(provider, resp.text)
            retry = resp.headers.get("retry-after")
            if resp.status_code == 429 and attempt == 1 and retry and retry.isdigit() and int(retry) <= 60:
                self.ledger.add(**meta, ok=0, status=429, latency_ms=latency, error=f"429, attesa {retry}s")
                time.sleep(int(retry) + 1)
                continue
            if resp.status_code != 200:
                err = _clean_error(resp)
                self.ledger.add(**meta, ok=0, status=resp.status_code, latency_ms=latency, error=err,
                                extra={"headers": _quota_headers(resp)})
                raise CallFailed(f"HTTP {resp.status_code}: {err}", resp.status_code)
            return resp, latency
        raise CallFailed("429 ripetuto", 429)

    def _verify_route(self, provider: str, model: str, routed: str, meta: dict, latency: int) -> None:
        if routed and (provider not in routed or model not in routed):
            self.ledger.add(**meta, ok=0, status=200, latency_ms=latency, routed_via=routed,
                            error="il router ha risposto con un provider o modello diverso")
            raise GateError(f"instradamento inatteso: richiesto {provider}/{model}, ricevuto {routed}")

    def _router_headers(self) -> dict:
        if not self.router_key:
            raise GateError("manca la chiave del router: esegui setup_keys.py")
        return {"Authorization": f"Bearer {self.router_key}", "X-FreeLLM-Cache": "off", "X-FreeLLM-Compress": "off"}

    # ------------------------------------------------------------------ testo e immagini
    def chat(self, provider: str, model: str, stage: str, messages: list, *, test: str, case_id: str,
             max_tokens: int, files: list[Path] = (), est_in_tokens: int = 2000,
             reasoning_effort: str | None = None, extra: dict | None = None) -> dict:
        url = f"{self.router_url}/v1/chat/completions"
        self.gate.check_url(provider, url)
        self.gate.check(provider, model, stage, files, tokens=est_in_tokens, out_tokens=max_tokens)
        body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2, "stream": False}
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        meta = dict(provider=provider, model=model, stage=stage, test=test, case_id=case_id)
        resp, latency = self._send(self.local, provider, meta, url=url, json=body, headers=self._router_headers())
        data = resp.json()
        routed = resp.headers.get("X-Routed-Via", "")
        self._verify_route(provider, model, routed, meta, latency)
        choice = data["choices"][0]
        usage = data.get("usage") or {}
        in_tok, out_tok = usage.get("prompt_tokens"), usage.get("completion_tokens")
        details = usage.get("completion_tokens_details") or {}
        content = choice["message"].get("content") or ""
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        cfg = self.gate.model_cfg(provider, model)
        # Senza dati di consumo si registra la stima prudente, marcata come tale.
        neurons = estimate_neurons(cfg, in_tok=in_tok or est_in_tokens,
                                   out_tok=out_tok if out_tok is not None else max_tokens)
        info = {"finish_reason": choice.get("finish_reason"), "usage_reported": bool(usage),
                "headers": _quota_headers(resp), "reasoning_effort": reasoning_effort,
                "has_reasoning_text": bool(choice["message"].get("reasoning") or
                                           choice["message"].get("reasoning_content")), **(extra or {})}
        return {"content": content, "latency_ms": latency, "in_tok": in_tok, "out_tok": out_tok,
                "reasoning_tok": details.get("reasoning_tokens"), "neurons": neurons, "routed": routed,
                "meta": meta, "extra": info}

    def record_chat(self, result: dict, output_path: str, extra: dict) -> None:
        self.ledger.add(**result["meta"], ok=1, status=200, latency_ms=result["latency_ms"],
                        in_tok=result["in_tok"], out_tok=result["out_tok"], reasoning_tok=result["reasoning_tok"],
                        neurons_est=result["neurons"] or None, routed_via=result["routed"],
                        output_path=output_path, extra={**result["extra"], **extra})

    # ------------------------------------------------------------------ audio
    def transcribe(self, provider: str, model: str, segment: Path, source: Path, *, test: str, case_id: str,
                   language: str, prompt: str | None) -> dict:
        """`segment` e' un ritaglio temporaneo di `source`, che deve essere materiale di prova registrato."""
        if provider == "wit":
            return self._wit(segment, source, test=test, case_id=case_id)
        url = f"{self.router_url}/v1/audio/transcriptions"
        self.gate.check_url(provider, url)
        seconds = sf.info(str(segment)).duration
        self.gate.check(provider, model, "stt", [source], audio_s=seconds)
        data = {"model": model, "language": language, "response_format": "verbose_json", "temperature": "0"}
        if prompt:
            data["prompt"] = prompt
        meta = dict(provider=provider, model=model, stage="stt", test=test, case_id=case_id)
        with open(segment, "rb") as fh:
            payload = fh.read()
        resp, latency = self._send(self.local, provider, meta, url=url, data=data,
                                   files={"file": (segment.name, payload, "audio/flac")},
                                   headers=self._router_headers())
        out = resp.json()
        routed = f"{resp.headers.get('X-Provider', '')}/{resp.headers.get('X-Model', '')}".strip("/")
        self._verify_route(provider, model, routed, meta, latency)
        neurons = estimate_neurons(self.gate.model_cfg(provider, model), audio_s=seconds)
        return {"text": out.get("text", ""), "segments": out.get("segments") or [], "latency_ms": latency,
                "audio_s": seconds, "neurons": neurons, "routed": routed, "meta": meta,
                "extra": {"headers": _quota_headers(resp)}}

    def _wit(self, segment: Path, source: Path, *, test: str, case_id: str) -> dict:
        url = f"{self.wit_url}/dictation?v=20240304"
        self.gate.check_url("wit", url)
        if not self.wit_token:
            raise GateError("manca il token Wit.ai: esegui setup_keys.py")
        info = sf.info(str(segment))
        limit = self.gate.config["providers"]["wit"]
        if info.duration > limit["max_seconds_per_request"]:
            raise GateError(f"segmento troppo lungo per Wit.ai: {info.duration:.0f}s")
        self.gate.check("wit", "dictation", "stt", [source], audio_s=info.duration)
        # Ritmo volutamente basso, ben sotto il limite pubblicato.
        now = time.monotonic()
        self._wit_times = [t for t in self._wit_times if now - t < 60]
        if len(self._wit_times) >= limit["max_requests_per_minute"]:
            time.sleep(60 - (now - self._wit_times[0]) + 0.5)
        self._wit_times.append(time.monotonic())
        samples, rate = sf.read(str(segment), dtype="int16")
        wav = segment.with_suffix(".wit.wav")
        sf.write(str(wav), samples, rate, subtype="PCM_16")
        meta = dict(provider="wit", model="dictation", stage="stt", test=test, case_id=case_id)
        session = self.local if self.gate.dry_run else self.external
        resp, latency = self._send(session, "wit", meta, url=url, data=wav.read_bytes(),
                                   headers={"Authorization": f"Bearer {self.wit_token}",
                                            "Content-Type": "audio/wav"})
        wav.unlink(missing_ok=True)
        resp.encoding = "utf-8"
        text, error = parse_wit(resp.text)
        if error:
            self.ledger.add(**meta, ok=0, status=200, latency_ms=latency, error=error)
            raise CallFailed(f"Wit.ai: {error}", 200)
        return {"text": text, "segments": [], "latency_ms": latency, "audio_s": info.duration, "neurons": 0,
                "routed": "wit/dictation", "meta": meta, "extra": {}}

    def record_stt(self, result: dict, output_path: str, extra: dict) -> None:
        self.ledger.add(**result["meta"], ok=1, status=200, latency_ms=result["latency_ms"],
                        audio_s=result["audio_s"], neurons_est=result["neurons"] or None,
                        routed_via=result["routed"], output_path=output_path,
                        extra={**result["extra"], **extra})


def _quota_headers(resp: requests.Response) -> dict:
    return {k: v for k, v in resp.headers.items()
            if k.lower().startswith(("x-ratelimit", "x-fallback", "retry-after", "x-routed", "x-provider"))}


def parse_wit(body: str) -> tuple[str, str | None]:
    """La risposta e' una sequenza di oggetti JSON; contano le frasi finali."""
    decoder, pos, finals, last = json.JSONDecoder(), 0, [], ""
    while True:
        start = body.find("{", pos)
        if start < 0:
            break
        try:
            obj, pos = decoder.raw_decode(body, start)
        except json.JSONDecodeError:
            return "", "risposta non leggibile"
        if "error" in obj or obj.get("code") in ("speech-rec", "timeout", "wit"):
            return "", str(obj.get("error") or obj.get("code"))[:200]
        if obj.get("is_final") or obj.get("type") == "FINAL_TRANSCRIPTION":
            finals.append(obj.get("text", ""))
            last = ""
        elif obj.get("text"):
            last = obj["text"]
    return " ".join(t for t in finals + [last] if t).strip(), None
