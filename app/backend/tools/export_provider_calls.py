"""Esportazione in SOLA LETTURA delle chiamate ai provider, aggregate (nessun contenuto di lezione, nessuna chiave).

Serve a misurare la base di partenza del Quality Agent sul database reale: token in ingresso per richiesta, richieste per task,
tasso di successo, frequenza dei 503, latenza e riserve usate. Il database si apre con `mode=ro`: nessuna scrittura, nessuna migrazione.

Uso (PowerShell, dalla cartella app\\backend):
    ..\\..\\.venv\\Scripts\\python.exe tools\\export_provider_calls.py [percorso\\universityagent.db] [cartella_uscita]

Senza argomenti cerca il database nella cartella dati standard e nelle cartelle virtualizzate di un'app MSIX.
Scrive provider_calls_export.json e provider_calls_export.md nella cartella di uscita (predefinita: reports\\ del progetto).
"""
from __future__ import annotations

import glob
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def find_db() -> Path | None:
    local = os.environ.get("LOCALAPPDATA", "")
    cands = [Path(local) / "UniversityAgent" / "data" / "universityagent.db"]
    cands += [Path(p) for p in glob.glob(str(Path(local) / "Packages" / "*" / "LocalCache" / "Local" / "UniversityAgent" / "data" / "universityagent.db"))]
    found = [c for c in cands if c.exists()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def main() -> int:
    db = Path(sys.argv[1]) if len(sys.argv) > 1 else find_db()
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "reports"
    if not db or not db.exists():
        print("Database non trovato: passa il percorso come primo argomento.")
        return 2
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    cols = columns(conn, "provider_calls")
    sel = ["id", "ts", "provider", "model", "stage", "ok", "seconds", "error"]
    for c in ("task_id", "agent", "in_tokens", "out_tokens", "total_tokens", "fallback_from", "http_status", "error_code",
              "error_class", "request_chars", "attempt", "cost_json"):
        if c in cols:
            sel.append(c)
    rows = [dict(r) for r in conn.execute(f"SELECT {','.join(sel)} FROM provider_calls ORDER BY id")]
    agg: dict[tuple, dict] = {}
    for r in rows:
        key = (r.get("agent") or r["stage"], r["provider"], r["model"])
        a = agg.setdefault(key, {"attempts": 0, "ok": 0, "failed": 0, "http_503": 0, "http_429": 0, "in_tokens": 0, "out_tokens": 0,
                                 "calls_with_tokens": 0, "seconds": 0.0, "timed_ok": 0, "fallback_rows": 0, "tasks": set(), "first": r["ts"], "last": r["ts"]})
        a["attempts"] += 1
        a["ok"] += int(bool(r["ok"]))
        a["failed"] += int(not r["ok"])
        err = (r.get("error") or "") + " " + (r.get("error_code") or "") + " " + str(r.get("http_status") or "")
        if not r["ok"] and ("503" in err or "UNAVAILABLE" in err):
            a["http_503"] += 1
        if not r["ok"] and ("429" in err or "RESOURCE_EXHAUSTED" in err):
            a["http_429"] += 1
        if r.get("in_tokens") is not None:
            a["in_tokens"] += r["in_tokens"] or 0
            a["out_tokens"] += r.get("out_tokens") or 0
            a["calls_with_tokens"] += 1
        if r["ok"] and r.get("seconds") is not None:
            a["seconds"] += r["seconds"]
            a["timed_ok"] += 1
        if r.get("fallback_from"):
            a["fallback_rows"] += 1
        if r.get("task_id"):
            a["tasks"].add(r["task_id"])
        a["first"], a["last"] = min(a["first"], r["ts"]), max(a["last"], r["ts"])
    table = []
    for (agent, provider, model), a in sorted(agg.items()):
        n_tasks = len(a["tasks"])
        table.append({
            "agent": agent, "provider": provider, "model": model, "attempts": a["attempts"], "ok": a["ok"], "failed": a["failed"],
            "success_rate": round(a["ok"] / a["attempts"], 3), "http_503": a["http_503"], "http_429": a["http_429"],
            "avg_in_tokens_per_measured_call": round(a["in_tokens"] / a["calls_with_tokens"], 1) if a["calls_with_tokens"] else None,
            "avg_out_tokens_per_measured_call": round(a["out_tokens"] / a["calls_with_tokens"], 1) if a["calls_with_tokens"] else None,
            "calls_without_tokens": a["attempts"] - a["calls_with_tokens"],
            "avg_latency_s_ok": round(a["seconds"] / a["timed_ok"], 2) if a["timed_ok"] else None,
            "tasks": n_tasks, "attempts_per_task": round(a["attempts"] / n_tasks, 2) if n_tasks else None,
            "calls_as_fallback": a["fallback_rows"]})
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "provider_calls_export.json").write_text(json.dumps({"database": str(db), "rows": len(rows), "by_agent_provider_model": table},
                                                                   indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [f"# Chiamate ai provider (sola lettura) — {db}", "", f"Righe in provider_calls: {len(rows)}. Nessun contenuto di lezione.", "",
             "| Agente | Provider | Modello | Tentativi | OK | Falliti | 503 | 429 | Token in medi | Latenza OK (s) | Tentativi/task |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in table:
        lines.append(f"| {t['agent']} | {t['provider']} | {t['model']} | {t['attempts']} | {t['ok']} | {t['failed']} | {t['http_503']} | {t['http_429']} | "
                     f"{t['avg_in_tokens_per_measured_call'] if t['avg_in_tokens_per_measured_call'] is not None else 'Not reported'} | "
                     f"{t['avg_latency_s_ok'] if t['avg_latency_s_ok'] is not None else '-'} | {t['attempts_per_task'] if t['attempts_per_task'] is not None else '-'} |")
    (out_dir / "provider_calls_export.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(rows)} righe aggregate in {out_dir}\\provider_calls_export.json / .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
