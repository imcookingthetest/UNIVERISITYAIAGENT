"""PROVA REALE (non mock) di OVH Speech-to-Text, accesso anonimo, SOLO con audio sintetico del manifest.

Passa dal vero registratore (blocchi 45 s / overlap 1,5 s) e dal vero adapter; rispetta 2 richieste/min (31 s tra le chiamate).
Risultati in results/live/ovh_stt_<data>.json. Nessun dato reale, nessun pagamento, nessuna chiave.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO / "app" / "backend"), str(REPO / "tools" / "provider_tests")]

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guard  # noqa: E402
_guard.require_opt_in("ovh_stt_live")   # chiama un provider reale (OVH resta disabilitato nell'app): serve UA_ALLOW_LIVE_AI=1

from universityagent.config import load_provider_config                      # noqa: E402
from universityagent.providers.base import ProviderError                      # noqa: E402
from universityagent.providers.http import OpenAICompatStt                    # noqa: E402
from universityagent.recorder import FileSource, Recorder                     # noqa: E402
from universityagent.transcript import overlap_skip, trim_segments            # noqa: E402
from universityagent.providers.base import Segment                            # noqa: E402
from uatest import metrics                                                    # noqa: E402

SYNTH = "testdata/audio/synthetic/calculus_clean.wav"


def main(max_chunks: int = 2) -> int:
    manifest = json.loads((REPO / "testdata" / "manifest.json").read_text(encoding="utf-8"))["files"]
    entry = next(f for f in manifest if f["path"] == SYNTH)
    assert entry["origin"] == "synthetic", "solo audio sintetico"
    lectures = json.loads((REPO / "testdata" / "lectures.json").read_text(encoding="utf-8"))
    reference = lectures["calculus"]["text"]

    cfg = load_provider_config()["providers"]["ovh"]
    mcfg = cfg["models"]["whisper-large-v3"]
    assert cfg["credential"] is None and mcfg["synthetic_only"] is True
    stt = OpenAICompatStt(mcfg["base_url"], "whisper-large-v3")

    work = REPO / "results" / "live" / "work"
    chunks: list[tuple[int, float, float, str]] = []
    rec = Recorder(FileSource(str(REPO / SYNTH)), work / "full.wav", work / "chunks",
                   lambda i, a, b, p: chunks.append((i, a, b, p)))
    rec.start()
    rec._thread.join(60)
    chunks = chunks[:max_chunks]

    calls, merged_text = [], ""
    prev_words: list[str] = []
    t_start = time.time()
    for n, (idx, a, b, path) in enumerate(chunks):
        if n:
            time.sleep(31)                                  # limite anonimo: 2 richieste/minuto
        t0 = time.time()
        try:
            res = stt.transcribe(path, language="en", start_s=a, duration_s=b - a)
            err = None
        except ProviderError as exc:
            res, err = None, f"{type(exc).__name__}: {exc} (retryable={exc.retryable})"
        dt = time.time() - t0
        entry_call = {"chunk": idx, "start_s": a, "end_s": b, "seconds": round(dt, 2), "error": err}
        if res:
            segs = [Segment(s.start + a, s.end + a, s.text) for s in res.segments]
            skip = overlap_skip(prev_words, " ".join(s.text for s in segs).split())
            kept = trim_segments(segs, skip)
            prev_words = (prev_words + " ".join(s.text for s in kept).split())[-60:]
            merged_text = (merged_text + " " + " ".join(s.text for s in kept)).strip()
            entry_call.update({"segments": len(res.segments), "words": sum(len(s.text.split()) for s in res.segments),
                               "overlap_words_removed": skip, "language": res.language,
                               "first_segment": res.segments[0].text[:80] if res.segments else ""})
        calls.append(entry_call)
        print(entry_call, flush=True)
        if err and "429" in err:
            break

    out = {"date": time.strftime("%Y-%m-%d %H:%M:%S"), "provider": "ovh", "model": "whisper-large-v3",
           "access": "anonymous", "audio": SYNTH, "origin": entry["origin"], "calls": calls, "is_mock": False}
    covered = chunks[-1][2] if chunks else 0
    if merged_text:
        ref_words = metrics.normalize(reference)
        rate = len(ref_words) / (metrics_total_seconds(REPO / SYNTH))
        ref_part = ref_words[:int(covered * rate)]
        al = metrics.align(ref_part, metrics.normalize(merged_text))
        out["wer_vs_reference_prefix"] = al
        out["note"] = ("riferimento = prefisso del testo letto, tagliato in proporzione al tempo: stima approssimata del WER, "
                       "non una misura esatta")
        out["merged_text_preview"] = merged_text[:300]
    dest = REPO / "results" / "live" / f"ovh_stt_{time.strftime('%Y%m%d_%H%M%S')}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print("salvato", dest)
    return 0 if all(c["error"] is None for c in calls) else 1


def metrics_total_seconds(p: Path) -> float:
    import soundfile as sf
    return sf.info(str(p)).duration


if __name__ == "__main__":
    sys.exit(main())
