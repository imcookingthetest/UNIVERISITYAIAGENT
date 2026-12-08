"""Adapter HTTP: OpenAI-compatibile (chat e trascrizione), Cloudflare Workers AI diretto, Gemini diretto.

Stato di verifica reale: vedere reports/ e docs/. Tutto ciò che non è nel registro dei test live è solo scritto da
documentazione e provato contro un server finto locale.
"""
from __future__ import annotations

import base64
import re
from typing import Callable

import requests

from .base import (ChatProvider, ChatResult, NetworkBlocked, ProviderError, QuotaExhausted, Segment, SttProvider,
                   SttResult)
from .gate import assert_gemini_allowed, guarded_session

BLOCK_MARKERS = ("Secure Web Gateway", "URLBlocked", "Web Gateway", "Skyhigh", "McAfee Web")


def _session() -> requests.Session:
    """Sessione senza proxy implicito, con il cancello di fatturazione Gemini (providers/gate.py) davanti a Google."""
    return guarded_session()


def _diag(resp: requests.Response | None, started: float, **extra) -> dict:
    """Dati diagnostici dell'ultima chiamata (mai intestazioni di autorizzazione né chiavi)."""
    import time
    d = {"seconds": round(time.perf_counter() - started, 2), **extra}
    if resp is not None:
        d["http"] = resp.status_code
        d["headers"] = {k.lower(): v for k, v in resp.headers.items()
                        if any(t in k.lower() for t in ("neuron", "ratelimit", "retry-after", "cf-ai", "x-goog", "x-credits", "x-blaze"))}
    return d


def _now() -> float:
    import time
    return time.perf_counter()


_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_OPEN_THINK = re.compile(r"<think>.*\Z", re.S | re.I)


def strip_think(text: str) -> tuple[str, int]:
    """Alcuni modelli di ragionamento (MiniMax, Qwen, DeepSeek-R1 via provider compatibili) mettono il ragionamento DENTRO il contenuto tra
    <think> e </think>: visto dal vivo con MiniMax M2.7 su BlazeAPI il 2026-12-05. Negli appunti non deve finire. Un blocco rimasto aperto
    (risposta troncata durante il ragionamento) si toglie fino alla fine: se resta il vuoto, vale come risposta vuota (invalid_output).
    Restituisce (testo pulito, caratteri tolti)."""
    clean = _OPEN_THINK.sub("", _THINK.sub("", text))
    return (clean.strip() if clean != text else text), len(text) - len(clean)


def iso_epoch(value) -> float | None:
    """Data ISO-8601 (es. '2026-07-01T00:00:00.000Z', usata da Router9 nelle intestazioni di reset) -> secondi epoch UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def _api_code(resp: requests.Response) -> str | None:
    """Codice nel corpo di un errore ({"error": {"code": "model_requires_upgrade"}}), in minuscolo. None se assente."""
    m = re.search(r'"code"\s*:\s*"([A-Za-z0-9_.\-]{3,60})"', resp.text[:2000]) if resp.status_code >= 400 else None
    return m.group(1).lower() if m else None


def _api_status(resp: requests.Response) -> str | None:
    """Stato nel corpo dell'errore di Google ({"error": {"status": "UNAVAILABLE"}}): distingue un 503 di disponibilità da un 429 di quota."""
    m = re.search(r'"status"\s*:\s*"([A-Z_]{4,40})"', resp.text[:4000]) if resp.status_code >= 400 else None
    return m.group(1) if m else None


def _net_error(exc: requests.RequestException) -> ProviderError:
    """Errore di rete: un timeout (nessuna risposta entro il tempo) è distinto da una connessione che non si stabilisce."""
    kind = "timeout" if isinstance(exc, requests.Timeout) else "network"
    return ProviderError(f"rete: {type(exc).__name__}", retryable=True, error_class=kind)


def check_response(resp: requests.Response) -> None:
    """Trasforma errori HTTP e pagine di blocco in eccezioni tipizzate."""
    body = resp.text[:2000] if resp.status_code >= 400 or "html" in resp.headers.get("content-type", "") else ""
    if body and any(m.lower() in body.lower() for m in BLOCK_MARKERS):
        raise NetworkBlocked(f"HTTP {resp.status_code}: pagina di blocco del filtro di rete")
    if resp.status_code == 429:
        ra = resp.headers.get("retry-after")
        hint = float(ra) if ra and ra.replace(".", "").isdigit() else None
        if hint is None:                    # Google indica l'attesa nel corpo ("retryDelay": "20s")
            m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', resp.text[:4000])
            hint = float(m.group(1)) if m else None
        low = resp.text[:4000].lower()
        if "credit quota exhausted" in low or "monthly credit" in low:
            # Router9: crediti gratuiti del periodo finiti E nessun saldo prepagato. Non è un limite al minuto: il provider resta fermo
            # fino al reset indicato in X-Credits-Reset (mai ritentato prima).
            reset = iso_epoch(resp.headers.get("x-credits-reset"))
            import time
            raise QuotaExhausted("HTTP 429: crediti gratuiti del periodo esauriti", retry_after=max(60.0, reset - time.time()) if reset else 6 * 3600.0)
        if re.search(r"daily (token|free)|token limit|tokens? per day", low) and "per minute" not in low and "rpm" not in low:
            # BlazeAPI (docs: «429 — daily token limit or RPM exceeded»; il testo esatto non è documentato): i token gratuiti del giorno sono finiti.
            # Non è un limite al minuto: il provider resta fermo fino al prossimo reset giornaliero (mezzanotte UTC, o Retry-After se presente).
            import time
            now = time.time()
            midnight = (now // 86400 + 1) * 86400
            raise QuotaExhausted("HTTP 429: token gratuiti del giorno esauriti", retry_after=max(60.0, hint if hint is not None else midnight - now))
        scope = ("window" if ("4-hour" in low or "4 hour" in low) else
                 "day" if re.search(r"PerDay|per day|daily", resp.text[:4000], re.I) else
                 ("minute" if re.search(r"PerMinute|per minute", resp.text[:4000], re.I) else None))
        raise ProviderError("HTTP 429: limite di richieste", retryable=True, retry_after=hint if hint is not None else 60.0,
                            retry_after_given=hint is not None, quota_scope=scope, http_status=429, api_status=_api_status(resp))
    if resp.status_code == 403 and _api_code(resp) == "model_requires_upgrade":
        # Router9 Free: il modello non è nell'elenco gratuito del piano. Non è una chiave rifiutata: non si ritenta e non si segna la credenziale.
        raise ProviderError("HTTP 403: model not available on the Free plan (model_requires_upgrade)", retryable=False, http_status=403,
                            api_status="MODEL_REQUIRES_UPGRADE", error_class="plan_required")
    if resp.status_code in (401, 403):
        raise ProviderError(f"HTTP {resp.status_code}: accesso negato", retryable=False, http_status=resp.status_code,
                            api_status=_api_status(resp))
    if resp.status_code in (402,):
        raise ProviderError("HTTP 402: il servizio chiede un pagamento, richiesta non eseguita", retryable=False, http_status=402)
    if resp.status_code >= 400:
        if "4006" in body or "daily free allocation" in body.lower():
            raise QuotaExhausted("quota gratuita giornaliera esaurita", retry_after=3600.0)
        raise ProviderError(f"HTTP {resp.status_code}: {re.sub(r'\\s+', ' ', body)[:200]}",
                            retryable=resp.status_code >= 500, http_status=resp.status_code, api_status=_api_status(resp))


def _segments_from(data: dict, duration: float) -> list[Segment]:
    segs = [Segment(float(s.get("start", 0)), float(s.get("end", 0)), str(s.get("text", "")).strip())
            for s in (data.get("segments") or []) if str(s.get("text", "")).strip()]
    if not segs and str(data.get("text", "")).strip():
        segs = [Segment(0.0, duration, str(data["text"]).strip())]
    return segs


class OpenAICompatStt(SttProvider):
    """POST {base}/audio/transcriptions (multipart). Usato per OVH (anonimo) e per router compatibili."""

    def __init__(self, base_url: str, model: str, key: Callable[[], str | None] | None = None,
                 send_prompt: bool = False, timeout: float = 180.0):
        self.base, self.model, self.key, self.send_prompt, self.timeout = base_url.rstrip("/"), model, key, send_prompt, timeout

    def transcribe(self, wav_path, *, language, prompt=None, start_s=0.0, duration_s=None) -> SttResult:
        headers = {}
        if self.key:
            k = self.key()
            if not k:
                raise ProviderError("chiave mancante", retryable=False)
            headers["Authorization"] = f"Bearer {k}"
        data = {"model": self.model, "response_format": "verbose_json", "language": language}
        if prompt and self.send_prompt:
            data["prompt"] = prompt
        with open(wav_path, "rb") as fh:
            try:
                resp = _session().post(f"{self.base}/audio/transcriptions", headers=headers, data=data,
                                       files={"file": (wav_path.split("\\")[-1].split("/")[-1], fh, "audio/wav")},
                                       timeout=self.timeout)
            except requests.RequestException as exc:
                raise _net_error(exc) from exc
        check_response(resp)
        body = resp.json()
        dur = float(body.get("duration") or duration_s or 0.0)
        return SttResult(_segments_from(body, dur), body.get("language"), dur, {"audio_s": dur})


class CloudflareStt(SttProvider):
    """Workers AI: POST /accounts/{id}/ai/run/@cf/openai/whisper-large-v3-turbo con audio in base64."""

    def __init__(self, account_token: Callable[[], str | None], model: str = "@cf/openai/whisper-large-v3-turbo",
                 timeout: float = 180.0):
        self.cred, self.model, self.timeout = account_token, model, timeout

    def transcribe(self, wav_path, *, language, prompt=None, start_s=0.0, duration_s=None) -> SttResult:
        cred = self.cred()
        if not cred or ":" not in cred:
            raise ProviderError("credenziale Cloudflare mancante (formato ACCOUNT_ID:TOKEN)", retryable=False)
        account, token = cred.split(":", 1)
        with open(wav_path, "rb") as fh:
            payload = {"audio": base64.b64encode(fh.read()).decode(), "language": language, "vad_filter": True}
        if prompt:
            payload["initial_prompt"] = prompt[:800]
        t0, resp = _now(), None
        try:
            resp = _session().post(f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{self.model}",
                                   headers={"Authorization": f"Bearer {token}"}, json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            self.last = _diag(None, t0, error=type(exc).__name__)
            raise _net_error(exc) from exc
        self.last = _diag(resp, t0)
        check_response(resp)
        result = (resp.json().get("result") or {})
        info = result.get("transcription_info") or {}
        self.last.update(transcription_info=info, word_count=result.get("word_count"))
        dur = float(duration_s or info.get("duration") or 0.0)
        return SttResult(_segments_from(result, dur), info.get("language"), dur, {"audio_s": dur})


def _offset(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v.endswith("s"):
        try:
            return float(v[:-1])
        except ValueError:
            return 0.0
    return 0.0


def words_to_segments(words: list[dict], max_words: int = 30) -> list[Segment]:
    """Parole con tempi -> segmenti (chiusi a fine frase, a una pausa > 1 s o dopo max_words parole)."""
    segs, cur, start, last_end = [], [], 0.0, 0.0
    for w in words:
        token = str(w.get("word", "")).strip()
        if not token:
            continue
        s, e = _offset(w.get("startOffset", w.get("start"))), _offset(w.get("endOffset", w.get("end")))
        if cur and s - last_end > 1.0:
            segs.append(Segment(start, last_end, " ".join(cur)))
            cur = []
        if not cur:
            start = s
        cur.append(token)
        last_end = max(e, s)
        if token[-1:] in ".?!" or len(cur) >= max_words:
            segs.append(Segment(start, last_end, " ".join(cur)))
            cur = []
    if cur:
        segs.append(Segment(start, last_end, " ".join(cur)))
    return segs


class GeminiStt(SttProvider):
    """Gemini 3.5 Transcribe (modello a file, generateContent) con tempi per parola. Audio inline in base64."""

    def __init__(self, model: str, key: Callable[[], str | None], timeout: float = 240.0, word_timestamps: bool = True):
        self.model, self.key, self.timeout, self.word_timestamps = model, key, timeout, word_timestamps

    def transcribe(self, wav_path, *, language, prompt=None, start_s=0.0, duration_s=None) -> SttResult:
        assert_gemini_allowed()            # cancello di fatturazione: fail-closed, prima di qualsiasi altra cosa
        k = self.key()
        if not k:
            raise ProviderError("chiave mancante", retryable=False)
        with open(wav_path, "rb") as fh:
            audio = base64.b64encode(fh.read()).decode()
        cfg: dict = {"languageCodes": ["en-US" if language == "en" else language]}
        if self.word_timestamps:
            cfg["wordTimestamp"] = True
        body = {"contents": [{"parts": [{"inlineData": {"mimeType": "audio/wav", "data": audio}}]}],
                "generationConfig": {"audioTranscriptionConfig": cfg}}
        t0, resp = _now(), None
        try:
            resp = _session().post(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                                   headers={"x-goog-api-key": k}, json=body, timeout=self.timeout)
        except requests.RequestException as exc:
            self.last = _diag(None, t0, error=type(exc).__name__)
            raise _net_error(exc) from exc
        self.last = _diag(resp, t0)
        check_response(resp)
        data = resp.json()
        self.last.update(usage=data.get("usageMetadata"), finish=((data.get("candidates") or [{}])[0]).get("finishReason"))
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("risposta di trascrizione senza contenuto", retryable=True) from exc
        words, texts = [], []
        for p in parts:
            at = p.get("audioTranscription") or {}
            words += at.get("words") or []
            if at.get("text"):
                texts.append(at["text"])
            elif p.get("text"):
                texts.append(p["text"])
        dur = float(duration_s or 0.0)
        segs = words_to_segments(words) if words else ([Segment(0.0, dur, " ".join(texts).strip())] if texts else [])
        self.last.update(words=len(words), has_text=bool(texts))
        return SttResult(segs, language, dur, {"audio_s": dur})


def _image_part(data: bytes) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()}}


class OpenAICompatChat(ChatProvider):
    """POST {base}/chat/completions. Funziona con Cloudflare (endpoint compatibile), router locale, NVIDIA, Mistral, OVH."""

    def __init__(self, base_url: str, model: str, key: Callable[[], str | None] | None = None,
                 vision: bool = False, timeout: float = 240.0, bearer_prefix: str = "Bearer", extra_body: dict | None = None):
        self.base, self.model, self.key, self.supports_vision, self.timeout = base_url.rstrip("/"), model, key, vision, timeout
        self.prefix = bearer_prefix
        self.json_ok = True              # False: il modello non supporta response_format, si affida al prompt (extract_json è tollerante)
        self.extra_body = dict(extra_body or {})   # parametri propri del modello (es. ragionamento disattivato), verificati dal vivo

    def chat(self, messages, *, json_mode=False, max_tokens=4000, temperature=0.2, images=None) -> ChatResult:
        msgs = [dict(m) for m in messages]
        if images:
            if not self.supports_vision:
                raise ProviderError("il modello non è dichiarato con visione", retryable=False)
            last = msgs[-1]
            msgs[-1] = {"role": last["role"], "content": [{"type": "text", "text": last["content"]},
                                                           *[_image_part(i) for i in images]]}
        body = {**self.extra_body, "model": self.model, "messages": msgs, "max_tokens": max_tokens, "temperature": temperature}
        if json_mode and self.json_ok:
            body["response_format"] = {"type": "json_object"}
        headers = {}
        if self.key:
            k = self.key()
            if not k:
                raise ProviderError("chiave mancante", retryable=False)
            headers["Authorization"] = f"{self.prefix} {k}"
        t0, resp = _now(), None
        try:
            resp = _session().post(f"{self.base}/chat/completions", headers=headers, json=body, timeout=self.timeout)
        except requests.RequestException as exc:
            self.last = _diag(None, t0, error=type(exc).__name__)
            raise _net_error(exc) from exc
        self.last = _diag(resp, t0)
        check_response(resp)
        data = resp.json()
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderError("risposta senza contenuto", retryable=True, http_status=resp.status_code, error_class="invalid_output") from exc
        text, inline_reasoning = strip_think(text)
        usage = data.get("usage") or {}
        self.last.update(usage=usage, finish=choice.get("finish_reason"),
                         reasoning_chars=len(choice["message"].get("reasoning_content") or choice["message"].get("reasoning") or "") + inline_reasoning)
        if not text.strip():
            # HTTP 200 ma nessun testo (spesso il ragionamento ha consumato tutto max_tokens): non è un errore di rete né di quota
            raise ProviderError(f"risposta vuota (finish_reason={choice.get('finish_reason')}, "
                                f"reasoning_chars={self.last.get('reasoning_chars')})", retryable=True,
                                http_status=resp.status_code, error_class="invalid_output")
        return ChatResult(text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))


class GeminiChat(ChatProvider):
    """Gemini via Google AI Studio (generateContent diretto, non passa dal router). Supporta testo e immagini."""
    supports_vision = True

    def __init__(self, model: str, key: Callable[[], str | None], timeout: float = 240.0, json_ok: bool = True):
        self.model, self.key, self.timeout = model, key, timeout
        self.json_ok = json_ok             # False: il modello non riceve responseMimeType (non verificato); il prompt chiede solo JSON

    def chat(self, messages, *, json_mode=False, max_tokens=4000, temperature=0.2, images=None) -> ChatResult:
        assert_gemini_allowed()            # cancello di fatturazione: fail-closed, prima di qualsiasi altra cosa
        k = self.key()
        if not k:
            raise ProviderError("chiave mancante", retryable=False)
        system ="\n".join(m["content"] for m in messages if m["role"] == "system")
        text = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
        if system and self.model.startswith("gemma-"):
            # Gemma sull'API Gemini non accetta systemInstruction: le istruzioni vanno in testa al messaggio
            text, system = f"{system}\n\n{text}", ""
        parts = [{"text": text}]
        for img in images or []:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode()}})
        cfg: dict = {"maxOutputTokens": max_tokens, "temperature": temperature}
        if json_mode and self.json_ok:
            cfg["responseMimeType"] = "application/json"
        body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        t0, resp = _now(), None
        try:
            resp = _session().post(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                                   headers={"x-goog-api-key": k}, json=body, timeout=self.timeout)
        except requests.RequestException as exc:
            self.last = _diag(None, t0, error=type(exc).__name__)
            raise _net_error(exc) from exc
        self.last = _diag(resp, t0)
        check_response(resp)
        data = resp.json()
        cand = (data.get("candidates") or [{}])[0]
        self.last.update(usage=data.get("usageMetadata"), finish=cand.get("finishReason"))
        try:
            text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"risposta Gemini senza testo (finishReason={cand.get('finishReason')})", retryable=True,
                                http_status=resp.status_code, error_class="invalid_output") from exc
        u = data.get("usageMetadata") or {}
        tin = int(u.get("promptTokenCount", 0))
        # I token di ragionamento ("thoughtsTokenCount") sono fatturati e contano per TPM/consumo ma NON sono dentro candidatesTokenCount:
        # senza di loro l'uso sembrerebbe 5-10 volte più basso del reale (misura reale: 44 di risposta + 346 di ragionamento).
        tout = int(u.get("candidatesTokenCount", 0)) + int(u.get("thoughtsTokenCount", 0))
        return ChatResult(text, tin, tout)
