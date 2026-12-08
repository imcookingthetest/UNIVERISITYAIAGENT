"""Prova di disconnessione dello streaming (Gemini 3.5 Transcribe Live): la sessione si chiude a metà lezione e se ne
apre una nuova (come dopo una caduta di rete). Misura le parole perse o duplicate al punto di ripresa. Audio sintetico."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "app" / "backend"), str(ROOT / "app" / "backend" / "live"), str(ROOT / "tools" / "provider_tests")]

import _guard  # noqa: E402
_guard.require_opt_in("live_disconnect")   # chiama provider reali: serve UA_ALLOW_LIVE_AI=1

from bench_v2 import BENCH, OUT, lecture_set, record, score_stt_text  # noqa: E402
from live_stt import transcribe_live  # noqa: E402

wav = str(BENCH / "incline_lecture.wav")
cut = 50.0
a = transcribe_live("gemini-3.5-transcribe-live", wav, transcription={"languageCodes": ["en-US"]}, end_s=cut, settle_s=6)
b = transcribe_live("gemini-3.5-transcribe-live", wav, transcription={"languageCodes": ["en-US"]}, start_s=cut, settle_s=6)
joined = (a["transcript"] + " " + b["transcript"]).strip()
lec = lecture_set()["incline"]
entry = {"provider": "gemini", "model": "gemini-3.5-transcribe-live", "task": "stt_live_disconnect",
         "ok": bool(a["transcript"] and b["transcript"]), "seconds": a["seconds"] + b["seconds"],
         "first_session": {k: a.get(k) for k in ("seconds", "error", "close")},
         "second_session": {k: b.get(k) for k in ("seconds", "error", "close")},
         "score": score_stt_text(joined, lec, None, 100.3), "tail_first": a["transcript"][-160:],
         "head_second": b["transcript"][:160]}
record(OUT / "gemini_live_disconnect.jsonl", entry)
print(json.dumps({k: entry[k] for k in ("ok", "tail_first", "head_second")}, indent=1))
print({k: entry["score"][k] for k in ("wer", "cer", "errors")})
