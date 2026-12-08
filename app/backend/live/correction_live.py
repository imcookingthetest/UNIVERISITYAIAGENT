"""Ciclo evaluator-optimizer con modelli REALI: appunti SINTETICI con errori inseriti apposta + trascrizione sintetica.
Quality Agent (modello reale del profilo) -> finding -> task 'correction' -> Writing Agent (modello reale) -> Note Applier.
Un blocco è dell'utente: non deve essere toccato. Tutto passa dall'orchestratore e dal gateway veri."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "app" / "backend"), str(ROOT / "app" / "backend" / "live"), str(ROOT / "tools" / "provider_tests")]

import _guard  # noqa: E402
_guard.require_opt_in("correction_live")   # chiama provider reali: serve UA_ALLOW_LIVE_AI=1

from bench_v2 import ERRORS, PLANTED, lecture_set  # noqa: E402
from universityagent.config import Settings, load_provider_config  # noqa: E402
from universityagent.runtime import build_app  # noqa: E402
from universityagent.secrets_store import redact  # noqa: E402

run = ROOT / "results" / "live" / "correction" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
cfg = load_provider_config()
cfg["stage_chains"] = {k: [x for x in v if not x.startswith("mock:")] for k, v in cfg["stage_chains"].items()}
app = build_app(run / "data", settings=Settings(data_mode="synthetic", allow_mock=False), cfg=cfg)
cid = app.lessons.create_course("Experimental Physics")
sid = "corr1"
app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES(?,?,?,'processing')", (sid, cid, "Inclined plane"))
lec = lecture_set()["incline"]["text"]
app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES(?,0,0,100,?)", (sid, lec))
app.db.execute("UPDATE sessions SET merged_through=0, notes_cursor=0 WHERE id=?", (sid,))
app.notes.apply_ops(sid, [{"op": "add", "heading": h, "markdown": m} for _, h, m in PLANTED], base_version=0, by="planted")
blocks = app.notes.blocks(sid)
user_block = blocks[2]["id"]                                   # "Dependence on mass": blocco dell'utente, intoccabile
app.notes.user_edit(sid, user_block, blocks[2]["markdown"])
before = {b["id"]: (b["heading"], b["markdown"]) for b in app.notes.blocks(sid)}
app.queue.enqueue("quality", sid, {"final": True}, dedupe_key="q")
for _ in range(40):
    if not app.orchestrator.run_once():
        break
after = {b["id"]: (b["heading"], b["markdown"], b["origin"]) for b in app.notes.blocks(sid)}
findings = [dict(r) for r in app.db.query("SELECT id,block_id,kind,severity,detail,suggestion,status FROM quality_findings")]
calls = [dict(r) for r in app.db.query("SELECT stage,provider,model,agent,ok,seconds,error_code FROM provider_calls")]
summary = {"findings": findings, "calls": calls, "trace": list(reversed(app.queue.trace(sid))),
           "user_block_untouched": after[user_block][1] == before[user_block][1],
           "changed_blocks": {k: {"before": before[k], "after": after[k][:2]} for k in after if k in before and after[k][:2] != before[k]},
           "added_blocks": {k: after[k][:2] for k in after if k not in before}}
run.mkdir(parents=True, exist_ok=True)
(run / "summary.json").write_text(redact(json.dumps(summary, indent=1, ensure_ascii=False, default=str)), encoding="utf-8")
print("findings:", [(f["kind"], f["severity"], f["status"], (f["detail"] or "")[:70]) for f in findings])
print("user block untouched:", summary["user_block_untouched"])
for k, v in summary["changed_blocks"].items():
    print("CHANGED", v["before"][0], "\n  -", v["before"][1], "\n  +", v["after"][1])
for k, v in summary["added_blocks"].items():
    print("ADDED", v[0], "\n  +", v[1][:300])
print("calls:", [(c["stage"], c["model"], c["agent"], c["ok"]) for c in calls])
print("salvato in", run)
