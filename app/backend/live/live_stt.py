"""Client minimo della Gemini Live API (WebSocket) per VALUTARE i modelli in streaming sulla trascrizione.

Invia audio PCM 16 kHz mono a pacchetti da 100 ms in tempo reale e raccoglie le trascrizioni dell'input
(`serverContent.inputTranscription` finali e `interimInputTranscription` parziali). La chiave va nel parametro `key`
dell'URL (documentazione Live transcription): l'URL non viene mai stampato né salvato e ogni errore passa da redact().
"""
from __future__ import annotations

import asyncio
import base64
import json
import time

import numpy as np
import soundfile as sf
import websockets

from universityagent.providers.gate import assert_gemini_allowed
from universityagent.secrets_store import get_secret, redact

URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
SILENT = ("You are connected to a university lecture only to transcribe it. Do not answer, comment or ask questions. "
          "If you must reply, reply with a single dot.")


def pcm_chunks(wav: str, start_s: float = 0.0, end_s: float | None = None, chunk_ms: int = 100):
    data, sr = sf.read(wav, dtype="int16", always_2d=True)
    mono = data[:, 0]
    if sr != 16000:
        raise ValueError("serve audio a 16 kHz")
    a, b = int(start_s * sr), int((end_s if end_s is not None else len(mono) / sr) * sr)
    step = sr * chunk_ms // 1000
    for i in range(a, b, step):
        yield mono[i:min(i + step, b)].astype("<i2").tobytes()


async def _session(model: str, wav: str, *, modality: str, transcription: dict, start_s: float, end_s: float | None,
                   speed: float, settle_s: float, system: str | None) -> dict:
    assert_gemini_allowed()       # cancello di fatturazione Gemini (fail-closed): nessuna connessione a Google se chiuso
    key = get_secret("gemini")
    if not key:
        raise RuntimeError("chiave Gemini assente")
    setup: dict = {"model": f"models/{model}", "generationConfig": {"responseModalities": [modality]},
                   "inputAudioTranscription": transcription}
    if system:
        setup["systemInstruction"] = {"parts": [{"text": system}]}
    out = {"model": model, "modality": modality, "finals": [], "interims": 0, "model_text": [], "model_audio_bytes": 0,
           "usage": None, "go_away": None, "setup_complete": False, "error": None, "close": None}
    t0 = time.perf_counter()
    try:
        async with websockets.connect(f"{URL}?key={key}", max_size=None, open_timeout=30) as ws:
            await ws.send(json.dumps({"setup": setup}))

            async def receiver():
                last = time.perf_counter()
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        if out.get("_sent_all") and time.perf_counter() - last > settle_s:
                            return
                        continue
                    last = time.perf_counter()
                    msg = json.loads(raw)
                    if "setupComplete" in msg:
                        out["setup_complete"] = True
                    sc = msg.get("serverContent") or {}
                    if "inputTranscription" in sc:
                        it = sc["inputTranscription"]
                        out["finals"].append({"t": round(time.perf_counter() - t0, 2), "text": it.get("text", ""),
                                              **{k: it[k] for k in ("startOffset", "endOffset") if k in it}})
                    if "interimInputTranscription" in sc:
                        out["interims"] += 1
                    for p in ((sc.get("modelTurn") or {}).get("parts") or []):
                        if p.get("text"):
                            out["model_text"].append(p["text"])
                        if (p.get("inlineData") or {}).get("data"):
                            out["model_audio_bytes"] += len(p["inlineData"]["data"]) * 3 // 4
                    if msg.get("usageMetadata"):
                        out["usage"] = msg["usageMetadata"]
                    if msg.get("goAway"):
                        out["go_away"] = msg["goAway"]

            rx = asyncio.create_task(receiver())
            for _ in range(100):                                  # attende la conferma della configurazione
                if out["setup_complete"] or rx.done():
                    break
                await asyncio.sleep(0.1)
            if not out["setup_complete"]:
                rx.cancel()
                raise RuntimeError("setupComplete non ricevuto")
            sent_at = time.perf_counter()
            n = 0
            for chunk in pcm_chunks(wav, start_s, end_s):
                await ws.send(json.dumps({"realtimeInput": {"audio": {"data": base64.b64encode(chunk).decode(),
                                                                      "mimeType": "audio/pcm;rate=16000"}}}))
                n += 1
                target = sent_at + n * 0.1 / speed
                await asyncio.sleep(max(0.0, target - time.perf_counter()))
            await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
            out["_sent_all"] = True
            out["stream_seconds"] = round(time.perf_counter() - sent_at, 1)
            await rx
    except websockets.ConnectionClosed as exc:
        out["close"] = {"code": getattr(exc.rcvd, "code", None), "reason": redact(getattr(exc.rcvd, "reason", "") or "")[:300]}
    except Exception as exc:   # noqa: BLE001 - si registra tutto, senza chiave
        out["error"] = redact(f"{type(exc).__name__}: {exc}")[:300]
    out.pop("_sent_all", None)
    out["seconds"] = round(time.perf_counter() - t0, 1)
    out["transcript"] = " ".join(f["text"].strip() for f in out["finals"] if f["text"].strip())
    out["model_text"] = redact(" ".join(out["model_text"]))[:500]
    return out


def transcribe_live(model: str, wav: str, *, modality: str = "TEXT", transcription: dict | None = None,
                    start_s: float = 0.0, end_s: float | None = None, speed: float = 1.0, settle_s: float = 8.0,
                    system: str | None = None) -> dict:
    return asyncio.run(_session(model, wav, modality=modality, transcription=transcription or {}, start_s=start_s,
                                end_s=end_s, speed=speed, settle_s=settle_s, system=system))
