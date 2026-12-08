"""Importazione del consumo STORICO Cloudflare dei benchmark nel registro `usage_ledger`.

Solo lettura dei file in `results/live/` (nessuna rete, nessun provider). Regole:
- `measured`: il valore `usage.neurons` restituito da Cloudflare nella risposta;
- `estimated`: Whisper (la risposta non riporta Neurons: stima dal prezzo ufficiale), richieste fallite senza esito certo, tentativi
  precedenti non riportati (stimati uguali all'ultimo tentativo noto) e chiamate che non si riesce ad associare a un valore;
- chiamate simulate localmente (nessuna richiesta è uscita dal computer) NON vengono importate;
- ogni riga conserva il giorno UTC REALE della richiesta (mai spostato sul giorno corrente) e la sua origine
  (`origin='benchmark_import'`), così non si confonde con il consumo generato dall'app;
- idempotente: `call_key = hist:<file>#<n>`, importare due volte non raddoppia nulla;
- NON sostituisce la dashboard: il consumo che il registro non può ricostruire si copre con la baseline esterna
  (`NeuronQuota.set_baseline`), calcolata come `dashboard - registro`, quindi senza doppio conteggio.

Uso (dalla cartella app/backend):
    ..\\..\\.venv\\Scripts\\python.exe -m universityagent.usage_import            # prova a secco: stampa, non scrive
    ..\\..\\.venv\\Scripts\\python.exe -m universityagent.usage_import --apply    # scrive (backup automatico prima)
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROVIDER = "cloudflare"
ORIGIN = "benchmark_import"
_STAMP = re.compile(r"(\d{8})_(\d{6})")


def _epoch_from_local(text: str) -> float:
    """Data/ora SENZA fuso scritte dagli script = ora locale del computer."""
    return datetime.fromisoformat(text).astimezone().timestamp()


def _epoch_from_stamp(name: str) -> float | None:
    m = _STAMP.search(name)
    if not m:
        return None
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").astimezone().timestamp()


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def _row(rel: str, n: int, ts: float, model: str, agent: str | None, amount: float, source: str, basis: str, ok: bool,
         note: str) -> dict:
    return {"call_key": f"hist:{rel}#{n}", "ts": ts, "day": _day(ts), "model": model, "agent": agent, "amount": float(amount),
            "source": source, "basis": basis, "ok": ok, "origin": ORIGIN, "note": note}


def _agent(task: str) -> str | None:
    t = (task or "").split(":")[0]
    return {"stt": "audio", "writing": "writing", "writing_long": "writing", "notes": "writing", "vision": "vision",
            "quality": "quality", "correction": "correction"}.get(t, t or None)


def _from_bench_v1(path: Path, rel: str) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    ts = _epoch_from_local(d["created"])
    out = []
    for i, r in enumerate(d.get("results", [])):
        if r.get("provider") != PROVIDER:
            continue
        usage = (r.get("diag") or {}).get("usage") or {}
        if isinstance(usage.get("neurons"), (int, float)):
            out.append(_row(rel, i, ts, r["model"], _agent(r.get("task")), usage["neurons"], "measured", "usage.neurons",
                            bool(r.get("ok")), "benchmark v1: last attempt only"))
            attempts = int(r.get("attempts") or 1)
            if attempts > 1:         # v1 riporta usage dell'ULTIMO tentativo: il resto si ricava dalla stima del benchmark
                est = r.get("neurons_estimated_from_usage")
                rest = max(float(est) - float(usage["neurons"]), 0.0) if isinstance(est, (int, float)) else 0.0
                rest = rest or float(usage["neurons"]) * (attempts - 1)
                out.append(_row(rel, i * 100 + 1, ts, r["model"], _agent(r.get("task")), rest, "estimated",
                                "earlier_attempt_estimated", False, "benchmark v1: earlier attempt(s), not reported"))
        elif isinstance(r.get("neurons_estimated_from_usage"), (int, float)):
            out.append(_row(rel, i, ts, r["model"], _agent(r.get("task")), r["neurons_estimated_from_usage"], "estimated",
                            "audio_seconds" if r.get("task") == "stt" else "tokens_estimated", bool(r.get("ok")),
                            "benchmark v1: no usage.neurons in the response"))
    return out


def _extra_attempts(rel: str, n: int, ts: float, model: str, agent: str | None, amount: float, attempts: int, note: str) -> list[dict]:
    """Tentativi precedenti il cui consumo non è riportato: stimati uguali all'ultimo tentativo noto (direzione prudente)."""
    return [_row(rel, n * 100 + k, ts, model, agent, amount, "estimated", "earlier_attempt_assumed_equal", False, note)
            for k in range(1, max(0, attempts - 1) + 1)]


def _from_bench_v2(path: Path, rel: str) -> list[dict]:
    ts = _epoch_from_stamp(path.name) or path.stat().st_mtime
    out = []
    for i, line in enumerate(l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()):
        r = json.loads(line)
        if r.get("provider") != PROVIDER:
            continue
        n = (r.get("usage") or {}).get("neurons")
        if not isinstance(n, (int, float)):
            continue
        agent = _agent(r.get("task"))
        # v2 somma già i Neurons di TUTTI i tentativi (bench_v2.py, `usage.neurons = sum(...)`): nessun tentativo aggiuntivo
        out.append(_row(rel, i, ts, r["model"], agent, n, "measured", "usage.neurons", bool(r.get("ok")),
                        f"benchmark v2 ({int(r.get('attempts') or 1)} attempt(s), all included)"))
    return out


def _from_pipeline(path: Path, rel: str) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    ts = _epoch_from_stamp(path.parent.name) or path.stat().st_mtime
    out = []
    for i, c in enumerate(d.get("calls", [])):
        if c.get("provider") != PROVIDER:
            continue
        if "SIMULATO" in (c.get("error") or ""):
            continue                       # errore iniettato in locale: nessuna richiesta è uscita dal computer
        cost = json.loads(c["cost_json"]) if c.get("cost_json") else {}
        usage = (cost.get("diag") or {}).get("usage") or {}
        agent = _agent(c.get("stage"))
        if isinstance(usage.get("neurons"), (int, float)):
            out.append(_row(rel, i, ts, c["model"], agent, usage["neurons"], "measured", "usage.neurons", bool(c.get("ok")),
                            "pipeline run"))
        elif isinstance(cost.get("neurons"), (int, float)):
            basis = "audio_seconds" if c.get("stage") == "stt" else ("unconfirmed_failure" if not c.get("ok") else "tokens_estimated")
            out.append(_row(rel, i, ts, c["model"], agent, cost["neurons"], "estimated", basis, bool(c.get("ok")),
                            "pipeline run: no usage.neurons in the response"))
    return out


def _from_correction(path: Path, rel: str) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    out, known_calls, i = [], 0, 0
    amounts = []
    for t in d.get("trace", []):
        if not str(t.get("model", "")).startswith(PROVIDER + ":"):
            continue
        model = t["model"].split(":", 1)[1]
        ts = t.get("started_at") or _epoch_from_stamp(path.parent.name) or path.stat().st_mtime
        n = (t.get("usage") or {}).get("neurons")
        attempts = int(t.get("attempts") or 1)
        known_calls += attempts
        if isinstance(n, (int, float)):
            amounts.append(float(n))
            out.append(_row(rel, i, ts, model, _agent(t.get("kind")), n, "measured", "usage.neurons", t.get("state") == "done",
                            "correction run"))
            out += _extra_attempts(rel, i, ts, model, _agent(t.get("kind")), n, attempts, "correction run")
        i += 1
    cf_calls = sum(1 for c in d.get("calls", []) if c.get("provider") == PROVIDER)
    if cf_calls > known_calls and amounts:        # chiamate nel registro senza valore: stima = media di quelle note
        avg = sum(amounts) / len(amounts)
        ts = _epoch_from_stamp(path.parent.name) or path.stat().st_mtime
        for k in range(cf_calls - known_calls):
            out.append(_row(rel, 1000 + k, ts, "unattributed", "correction", avg, "estimated", "unmatched_call_average", True,
                            "correction run: call without a recorded usage value"))
    return out


def reconstruct(results_dir: Path) -> list[dict]:
    live = Path(results_dir) / "live"
    rows: list[dict] = []
    for p in sorted((live / "bench").glob("cloudflare_*.json")):
        rows += _from_bench_v1(p, str(p.relative_to(results_dir)).replace("\\", "/"))
    for p in sorted((live / "bench_v2").glob("cloudflare_*.jsonl")):
        rows += _from_bench_v2(p, str(p.relative_to(results_dir)).replace("\\", "/"))
    for p in sorted((live / "pipeline").glob("*/summary.json")):
        rows += _from_pipeline(p, str(p.relative_to(results_dir)).replace("\\", "/"))
    for p in sorted((live / "correction").glob("*/summary.json")):
        rows += _from_correction(p, str(p.relative_to(results_dir)).replace("\\", "/"))
    return rows


def summarize(rows: list[dict]) -> dict:
    by: dict = {}
    for r in rows:
        d = by.setdefault(r["day"], {"measured": 0.0, "estimated": 0.0, "unknown": 0.0, "rows": 0})
        d[r["source"]] += r["amount"]
        d["rows"] += 1
    return {day: {k: round(v, 1) if isinstance(v, float) else v for k, v in d.items()} for day, d in sorted(by.items())}


def apply(rows: list[dict], db, account: str, provider: str = PROVIDER) -> dict:
    """Scrive nel registro (idempotente). Ritorna quante righe sono nuove."""
    new = 0
    with db.tx() as conn:
        for r in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO usage_ledger(provider,account,day,ts,model,agent,session_id,task_id,attempt,unit,amount,"
                "source,basis,ok,call_key,origin,note) VALUES(?,?,?,?,?,?,NULL,NULL,NULL,'neurons',?,?,?,?,?,?,?)",
                (provider, account, r["day"], r["ts"], r["model"], r["agent"], r["amount"], r["source"], r["basis"],
                 int(r["ok"]), r["call_key"], r["origin"], r["note"]))
            new += cur.rowcount
    return {"new": new, "already_present": len(rows) - new}


def main(argv: list[str]) -> int:
    from .config import data_dir
    from .db import Database
    from .neurons import account_fingerprint
    from .secrets_store import cloudflare_account_id
    here = Path(__file__).resolve().parents[3]
    results = Path(next((a.split("=", 1)[1] for a in argv if a.startswith("--results=")), here / "results"))
    rows = reconstruct(results)
    print(json.dumps({"rows": len(rows), "by_day": summarize(rows)}, indent=1))
    if "--apply" not in argv:
        print("Dry run: nothing written. Add --apply to import into the ledger.")
        return 0
    acct = cloudflare_account_id()
    if not acct:
        print("No Cloudflare Account ID in the Credential Manager: store it in Settings first (the ledger is per account).")
        return 2
    db = Database(next((a.split("=", 1)[1] for a in argv if a.startswith("--db=")), data_dir() / "universityagent.db"))
    print("backup:", db.last_backup)
    print(json.dumps(apply(rows, db, account_fingerprint(acct))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
