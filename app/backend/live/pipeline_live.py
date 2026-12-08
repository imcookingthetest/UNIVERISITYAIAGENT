"""Catena COMPLETA dell'app con provider REALI e materiali SINTETICI, attraverso il Gateway vero.

Audio sintetico (letto in tempo reale come da microfono) -> blocchi 45 s -> trascrizione -> Context Manager ->
Writing Agent -> appunti; a metà lezione si aggiunge un'immagine sintetica (Vision Agent -> contesto).
Il primo blocco audio riceve un errore 500 SIMULATO in locale (prima di raggiungere il provider) per verificare che
la registrazione continui e che il blocco venga ritentato. Tutto il resto sono chiamate reali.

Uso:  .venv\\Scripts\\python.exe app\\backend\\live\\pipeline_live.py --provider cloudflare [--dry-run]
      opzioni: --stt / --notes / --vision / --quality  provider:modello (devono essere nell'allowlist)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "app" / "backend"))
sys.path.insert(0, str(ROOT / "app" / "backend" / "live"))

import _guard  # noqa: E402
_guard.require_opt_in("pipeline_live")   # chiama provider reali: serve UA_ALLOW_LIVE_AI=1

import soundfile as sf  # noqa: E402

from provider_bench import BENCH, bench_data, score_stt, score_writing  # noqa: E402
from universityagent.config import Settings, load_provider_config  # noqa: E402
from universityagent.providers.base import ProviderError, Segment  # noqa: E402
from universityagent.recorder import FileSource  # noqa: E402
from universityagent.runtime import build_app  # noqa: E402
from universityagent.secrets_store import KNOWN_NAMES, get_secret, redact  # noqa: E402

DEFAULTS = {
    "cloudflare": {"stt": "cloudflare:@cf/openai/whisper-large-v3-turbo", "notes": "cloudflare:@cf/openai/gpt-oss-120b",
                   "vision": "cloudflare:@cf/google/gemma-4-26b-a4b-it", "quality": None},
}


class FlakyOnce:
    """Avvolge l'adapter reale: la PRIMA chiamata fallisce in locale con un 500 simulato, le altre passano al provider."""

    def __init__(self, inner):
        self.inner, self.failed, self.is_mock = inner, False, False

    def transcribe(self, *a, **kw):
        if not self.failed:
            self.failed = True
            self.last = {"http": 500, "seconds": 0.0, "simulated": True}
            raise ProviderError("HTTP 500: errore SIMULATO in locale per il test di resilienza", retryable=True, retry_after=5.0)
        res = self.inner.transcribe(*a, **kw)
        self.last = getattr(self.inner, "last", {})
        return res


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--provider", default="cloudflare", choices=list(DEFAULTS))
    for stage in ("stt", "notes", "vision", "quality"):
        p.add_argument(f"--{stage}")
    p.add_argument("--notes-interval", type=float, default=40.0)
    p.add_argument("--timeout", type=float, default=900.0)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--use-config", action="store_true", help="usa le catene del profilo raccomandato (registro reale)")
    p.add_argument("--quality-every", type=int, default=2)
    a = p.parse_args()

    cfg = load_provider_config()
    if a.use_config:      # configurazione vera dell'app: profilo raccomandato con le sue riserve (senza mock)
        cfg["stage_chains"] = {k: [x for x in v if not x.startswith("mock:")] for k, v in cfg["stage_chains"].items()}
        chains = {k: (v[0] if v else None) for k, v in cfg["stage_chains"].items()}
    else:
        chains = {k: (getattr(a, k) or v) for k, v in DEFAULTS[a.provider].items()}
        cfg["stage_chains"] = {k: [v] if v else [] for k, v in chains.items()}     # nessun fallback durante la prova
    wav = BENCH / "incline_lecture.wav"
    duration = sf.info(str(wav)).duration
    print("Catene usate:", json.dumps(cfg["stage_chains"], indent=1))
    print(f"Audio sintetico: {wav.name} ({duration:.1f} s), immagine: incline_slide.png")
    if a.dry_run:
        return

    run_dir = ROOT / "results" / "live" / "pipeline" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    settings = Settings(notes_interval_s=a.notes_interval, data_mode="synthetic", allow_mock=False,
                        quality_every_rounds=a.quality_every, review_timeout_s=300)
    app = build_app(run_dir / "data", settings=settings, cfg=cfg)
    stt_p, stt_m = chains["stt"].split(":", 1)
    flaky = FlakyOnce(app.gateway._adapter(stt_p, stt_m))
    app.gateway.overrides[(stt_p, stt_m)] = flaky
    for stage, ch in chains.items():
        if ch:
            why = app.gateway.why_unusable(*ch.split(":", 1), stage)
            if why and (stage != "stt"):
                raise SystemExit(f"{stage}: {ch} non utilizzabile ({why})")

    data = bench_data()
    cid = app.lessons.create_course("Experimental Physics")
    t0 = time.time()
    sid = app.lessons.start_lesson(cid, "Inclined plane with friction", FileSource(str(wav), realtime=True))
    image_added = stopped = False
    state = "recording"
    while time.time() - t0 < a.timeout:
        app.orchestrator.tick()
        busy = app.orchestrator.run_once()
        el = time.time() - t0
        if not image_added and el >= 50:
            app.lessons.add_image(sid, src=str(BENCH / "incline_slide.png"))
            image_added = True
            print(f"[{el:5.1f}s] immagine aggiunta")
        if not stopped and image_added:
            rec = app.lessons.recorders.get(sid)
            if rec and rec._thread and not rec._thread.is_alive():
                app.lessons.stop_lesson(sid)
                stopped = True
                print(f"[{el:5.1f}s] STOP (registrazione terminata: {app.lessons.recorders.get(sid) is None or 'ok'})")
        state = app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"]
        if state == "completed":
            break
        if not busy:
            time.sleep(1.0)
    elapsed = time.time() - t0

    # ---------- verifiche ----------
    calls = [dict(r) for r in app.db.query("SELECT provider,model,stage,ok,seconds,cost_json,is_mock,error FROM provider_calls ORDER BY id")]
    chunks = [dict(r) for r in app.db.query("SELECT idx,start_s,end_s,status,provider,model,error FROM audio_chunks WHERE session_id=? ORDER BY idx", (sid,))]
    tr = app.db.query("SELECT start_s,end_s,text FROM transcript WHERE session_id=? ORDER BY id", (sid,))
    segs = [Segment(r["start_s"], r["end_s"], r["text"]) for r in tr]
    notes_file = app.root / "sessions" / sid / "notes.md"
    notes_md = notes_file.read_text(encoding="utf-8") if notes_file.exists() else ""
    blocks = app.notes.blocks(sid)
    headings = [b["heading"].strip().lower() for b in blocks]
    sentences = [s.strip().lower() for b in blocks for s in b["markdown"].split(".") if len(s.strip()) > 40]
    img = app.db.one("SELECT status,provider,model,description,latex_json,used_in_notes FROM images WHERE session_id=?", (sid,))
    full = app.root / "sessions" / sid / "audio" / "full.wav"
    raw = b"".join(f.read_bytes() for f in (run_dir / "data").rglob("*") if f.is_file())
    leaked = any(frag.encode() in raw for n in KNOWN_NAMES for v in [get_secret(n)] if v
                 for frag in [v, *v.split(":")] if len(frag) >= 8)
    w = score_writing(json.dumps({"ops": [{"op": "add", "heading": "", "markdown": notes_md}]}), data["lecture"])
    w.pop("markdown", None)
    summary = {
        "provider": a.provider, "chains": cfg["stage_chains"], "elapsed_s": round(elapsed, 1), "final_state": state,
        "recording": {"source_s": round(duration, 1), "full_wav_s": round(sf.info(str(full)).duration, 1) if full.exists() else None,
                      "chunks": chunks},
        "simulated_failure": {"injected": flaky.failed,
                              "stt_failures_logged": sum(1 for c in calls if c["stage"] == "stt" and not c["ok"]),
                              "all_chunks_done": all(c["status"] == "done" for c in chunks)},
        "transcript": score_stt(segs, data["lecture"], duration),
        "notes": {**w, "blocks": len(blocks), "duplicate_headings": len(headings) - len(set(headings)),
                  "repeated_sentences": len(sentences) - len(set(sentences)), "notes_rounds": sum(1 for c in calls if c["stage"] == "notes" and c["ok"])},
        "image": dict(img) if img else None,
        "calls": calls,
        "secrets_found_in_data_files": leaked,
        "trace": [{k: t[k] for k in ("id", "kind", "agent", "model", "parent_id", "source_refs", "state", "attempts",
                                     "usage", "error_code")} for t in reversed(app.queue.trace(sid))],
        "findings": [dict(r) for r in app.db.query("SELECT kind,severity,detail,suggestion,status,round FROM quality_findings"
                                                   " WHERE session_id=?", (sid,))],
        "events": [dict(r) for r in app.db.query("SELECT level,message FROM events WHERE session_id=? ORDER BY id", (sid,))],
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "notes.md").write_text(notes_md, encoding="utf-8")
    (run_dir / "summary.json").write_text(redact(json.dumps(summary, indent=1, ensure_ascii=False, default=str)), encoding="utf-8")
    print(redact(json.dumps({k: summary[k] for k in ("final_state", "elapsed_s", "simulated_failure", "secrets_found_in_data_files")},
                            default=str)))
    print("WER", summary["transcript"]["wer"], "| fatti", w.get("facts_covered"), "/", w.get("facts_total"),
          "| blocchi", len(blocks), "| immagine", (img["status"] if img else None))
    print("salvato in", run_dir)


if __name__ == "__main__":
    main()
