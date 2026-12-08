"""Prova REALE e minima: Qwen 3.8 27B (BlazeAPI, rotta gratuita) attraverso Gateway, Orchestratore e agenti veri.

Qwen passa SOLO da BlazeAPI (`blazeapi:free/qwen3.8-27b`): la rotta Cloudflare è stata rimossa su richiesta dell'utente.
Un profilo Custom fissa SOLO Qwen (nessuna riserva) su Writing, Quality, Correction e Assistant, così ogni richiesta che parte è di Qwen e un
fallimento resta visibile. Dati SINTETICI (lezione di fisica sul piano inclinato, errori inseriti apposta). Nessun altro provider viene
chiamato: lo script elenca ogni riga di provider_calls fuori da Qwen. Tetto di sicurezza: si ferma oltre MAX_TOKENS misurati.

Prima di ogni richiesta di generazione la guardia BlazeAPI rilegge l'elenco pubblico dei modelli e `usage` (letture, 0 token) e lo script
si ferma senza inviare nulla se la rotta non risulta gratuita (prezzo 0), disponibile e con margine sui token del giorno.

    # nessuna rete, nessuna chiave letta: mostra solo catene e stato della guardia
    .venv\\Scripts\\python.exe app\\backend\\live\\qwen_routing_live.py --dry-run

    # prova reale (serve la chiave salvata da Impostazioni > Providers AI > Chiavi API)
    $env:UA_ALLOW_LIVE_AI = "1"; .venv\\Scripts\\python.exe app\\backend\\live\\qwen_routing_live.py
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "app" / "backend"), str(ROOT / "app" / "backend" / "live"), str(ROOT / "tools" / "provider_tests")]

DRY = "--dry-run" in sys.argv[1:]
if not DRY:
    import _guard  # noqa: E402
    _guard.require_opt_in("qwen_routing_live")   # chiama un provider reale: serve UA_ALLOW_LIVE_AI=1

from universityagent import agentcfg  # noqa: E402
from universityagent.config import Settings, load_provider_config  # noqa: E402
from universityagent.runtime import build_app  # noqa: E402
from universityagent.secrets_store import get_secret, redact  # noqa: E402

PROVIDER, MODEL = "blazeapi", "free/qwen3.8-27b"
QWEN = f"{PROVIDER}:{MODEL}"
MAX_TOKENS = 30_000          # 15% del tetto giornaliero (200.000) condiviso da tutte le rotte gratuite e da tutte le chiavi
if DRY:   # il dry-run non lascia nulla in results/: usa una cartella temporanea
    import tempfile
    run = Path(tempfile.mkdtemp(prefix="qwen_dry_"))
else:
    run = ROOT / "results" / "live" / "qwen_routing" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")

cfg = load_provider_config()
cfg["stage_chains"] = {k: [x for x in v if not x.startswith("mock:")] for k, v in cfg["stage_chains"].items()}
app = build_app(run / "data", settings=Settings(data_mode="synthetic", allow_mock=False, notes_interval_s=1.0), cfg=cfg)
gw = app.gateway
guard = gw.guards[PROVIDER]

pin = {a: {"enabled": True, "chain": [QWEN]} for a in ("writing", "quality", "correction", "assistant")}
verdict = agentcfg.validate(gw, pin)
print("validazione Custom:", json.dumps(verdict, ensure_ascii=False))
if verdict["errors"]:
    raise SystemExit("configurazione Custom rifiutata: nessuna richiesta inviata")
agentcfg.apply_custom(gw, app.queue, pin, "best")
print("catene effettive:", {a: [f"{p}:{m}" for p, m in gw.chain(st, a)] for a, st in
                            (("writing", "notes"), ("quality", "quality"), ("correction", "notes"), ("assistant", "notes"))})

if DRY:
    s = guard.snapshot()
    print("DRY-RUN: nessuna connessione aperta, nessuna chiave letta dalla rete.")
    print("chiave BlazeAPI salvata:", bool(get_secret(PROVIDER)), "| guardia:", s["code"], "|", s["blocked_reason"])
    raise SystemExit(0)

from bench_v2 import PLANTED, lecture_set  # noqa: E402  (importato solo qui: bench_v2 pretende a sua volta l'opt-in e nel dry-run non serve)

# ---- letture a 0 token: l'elenco pubblico dei modelli (prezzo, disponibilità) e `usage`
guard.verify()
v = guard.verdict(MODEL)
snap = guard.snapshot()
print("guardia BlazeAPI:", {k: snap[k] for k in ("status", "plan", "allowance", "window", "models", "billing_error") if k in snap})
if not v["allowed"]:
    raise SystemExit(f"BlazeAPI non ammette la rotta ({v['code']}): {v['reason']}. Nessuna richiesta di generazione inviata.")


def spent() -> int:
    """Token BlazeAPI di questa prova, come li ha riportati il provider (database isolato: sono solo questi)."""
    r = app.db.one("SELECT COALESCE(SUM(COALESCE(in_tokens,0)+COALESCE(out_tokens,0)),0) s FROM provider_calls WHERE provider=?", (PROVIDER,))
    return int(r["s"])


def drain(limit: int = 60) -> None:
    for _ in range(limit):
        if spent() > MAX_TOKENS:
            raise SystemExit(f"tetto di sicurezza superato ({spent()} token): interrotto")
        if not app.orchestrator.run_once():
            break


lec = lecture_set()["incline"]["text"]
cid = app.lessons.create_course("Experimental Physics")

# ---- 1. Writing: la trascrizione diventa appunti
app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('w1',?,?,'recording')", (cid, "Inclined plane (writing)"))
app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('w1',0,0,100,?)", (lec[:1400],))
app.db.execute("UPDATE sessions SET merged_through=0, notes_cursor=-1 WHERE id='w1'")
app.orchestrator.request_notes("w1")
drain()
w_blocks = app.notes.blocks("w1")
print(f"WRITING: {len(w_blocks)} blocchi:", [b["heading"] for b in w_blocks])

# ---- 2. Quality -> Correction su appunti con errori inseriti, 1 blocco dell'utente intoccabile
app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('c1',?,?,'processing')", (cid, "Inclined plane (review)"))
app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('c1',0,0,100,?)", (lec,))
app.db.execute("UPDATE sessions SET merged_through=0, notes_cursor=0 WHERE id='c1'")
app.notes.apply_ops("c1", [{"op": "add", "heading": h, "markdown": m} for _, h, m in PLANTED], base_version=0, by="planted")
blocks = app.notes.blocks("c1")
user_block = blocks[2]["id"]
app.notes.user_edit("c1", user_block, blocks[2]["markdown"])
before = {b["id"]: (b["heading"], b["markdown"]) for b in app.notes.blocks("c1")}
app.queue.enqueue("quality", "c1", {"final": True}, dedupe_key="q")
drain()
after = {b["id"]: (b["heading"], b["markdown"], b["origin"]) for b in app.notes.blocks("c1")}
findings = [dict(r) for r in app.db.query("SELECT id,block_id,kind,severity,detail,suggestion,status FROM quality_findings")]
print("QUALITY findings:", [(f["kind"], f["severity"], f["status"], (f["detail"] or "")[:80]) for f in findings])
print("CORRECTION blocchi cambiati:", [(v[0], v[1], after[k][1][:120]) for k, v in before.items() if after.get(k, v)[:2] != v])
print("blocco dell'utente intatto:", after[user_block][1] == before[user_block][1])

# ---- 3. Chat (Assistant) con il contesto della lezione
app.orchestrator.chat.send("c1", "In one sentence: which formula gives the acceleration along the slope, according to these notes?", [])
drain()
chat = app.orchestrator.chat.history("c1")
print("CHAT:", [(m["role"], m["status"], m["text"][:240], m["model"]) for m in chat])

# ---- conti: solo token riportati dal provider, mai stimati
rows = [dict(r) for r in app.db.query("SELECT * FROM provider_calls ORDER BY id")]
keys = ("stage", "agent", "provider", "model", "ok", "seconds", "http_status", "in_tokens", "out_tokens", "error_class")
print("\nCHIAMATE (una riga per tentativo):")
for r in rows:
    print({k: r.get(k) for k in keys})
by_agent: dict = {}
for r in rows:
    a = by_agent.setdefault(r["agent"] or "none", {"requests": 0, "ok": 0, "in": 0, "out": 0, "seconds": 0.0})
    a["requests"] += 1; a["ok"] += int(bool(r["ok"]))
    a["in"] += r.get("in_tokens") or 0; a["out"] += r.get("out_tokens") or 0; a["seconds"] += r.get("seconds") or 0
print("PER AGENTE:", json.dumps(by_agent, indent=1))
print("fuori da Qwen:", [(r["provider"], r["model"]) for r in rows if f"{r['provider']}:{r['model']}" != QWEN])
print(f"token totali BlazeAPI: {spent()} (tetto della prova {MAX_TOKENS})")
guard.verify(models=False)
print("stato BlazeAPI dopo la prova:", json.dumps({k: guard.snapshot()[k] for k in ("allowance", "window", "status")}, default=str))
(run).mkdir(parents=True, exist_ok=True)
(run / "summary.json").write_text(redact(json.dumps({"rows": rows, "by_agent": by_agent, "findings": findings, "chat": chat,
                                                      "writing_headings": [b["heading"] for b in w_blocks]}, indent=1, ensure_ascii=False, default=str)), encoding="utf-8")
print("salvato in", run)
