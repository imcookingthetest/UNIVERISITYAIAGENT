"""Audit del database in SOLA LETTURA (apertura `mode=ro`): integrità, chiavi esterne, riferimenti orfani, duplicati,
stati incoerenti, coerenza delle migrazioni. Non scrive nulla, non usa la rete, non tocca provider.

Uso da riga di comando (dalla cartella app/backend):
    ..\\..\\.venv\\Scripts\\python.exe -m universityagent.dbaudit [percorso.db]
Senza percorso usa il database dell'utente (%LOCALAPPDATA%\\UniversityAgent\\data\\universityagent.db).
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

from .db import ADDITIVE_COLUMNS, SCHEMA_MIGRATIONS

SESSION_STATES = ("created", "recording", "stopping", "processing", "reviewing", "completed", "interrupted")
TASK_STATES = ("pending", "running", "done", "failed", "cancelled")


def _open_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect("file:" + str(path).replace("\\", "/") + "?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def audit(path: str | Path) -> dict:
    path = Path(path)
    conn = _open_ro(path)
    q = lambda sql, a=(): conn.execute(sql, a).fetchall()
    problems: list[dict] = []
    out: dict = {"path": str(path), "size_bytes": path.stat().st_size, "at": time.strftime("%Y-%m-%d %H:%M:%S")}

    def problem(sev: str, code: str, detail) -> None:
        problems.append({"severity": sev, "code": code, "detail": detail})

    try:
        out["journal_mode"] = q("PRAGMA journal_mode")[0][0]
        out["integrity_check"] = [r[0] for r in q("PRAGMA integrity_check")]
        out["foreign_key_check"] = [tuple(r) for r in q("PRAGMA foreign_key_check")]
        if out["integrity_check"] != ["ok"]:
            problem("error", "integrity_check", out["integrity_check"][:5])
        if out["foreign_key_check"]:
            problem("error", "foreign_key_check", out["foreign_key_check"][:5])
        if out["journal_mode"] != "wal":
            problem("warn", "journal_mode", f"expected wal, found {out['journal_mode']}")

        tables = {r["name"] for r in q("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        out["tables"] = {t: q(f"SELECT COUNT(*) FROM [{t}]")[0][0] for t in sorted(tables)}
        cols = {t: {r["name"] for r in q(f"PRAGMA table_info([{t}])")} for t in tables}

        # --- migrazioni
        applied = {r["version"] for r in q("SELECT version FROM schema_migrations")} if "schema_migrations" in tables else set()
        expected = {v for v, _, _ in SCHEMA_MIGRATIONS}
        out["migrations"] = {"applied": sorted(applied), "expected": sorted(expected)}
        if expected - applied:
            problem("info", "migrations_pending", f"not applied yet: {sorted(expected - applied)} (they run, with a backup, "
                                                  "the next time the application starts)")
        missing = {t: sorted(c for c in cs if c not in cols.get(t, set())) for t, cs in ADDITIVE_COLUMNS.items()
                   if t in tables and any(c not in cols[t] for c in cs)}
        if missing and applied >= {2}:
            problem("error", "migration_inconsistent", missing)
        elif missing:
            out["columns_to_add"] = missing

        def count(sql: str, code: str, sev: str = "error", need: dict | None = None, detail: str = "") -> int | None:
            if any(c not in cols.get(t, set()) for t, cs in (need or {}).items() for c in cs):
                return None                  # colonna non ancora migrata: controllo non applicabile
            n = q(sql)[0][0]
            if n:
                problem(sev, code, f"{n} {detail}".strip())
            return n

        # --- riferimenti
        count("SELECT COUNT(*) FROM tasks WHERE session_id IS NOT NULL AND session_id NOT IN (SELECT id FROM sessions)",
              "orphan_tasks", detail="tasks refer to a missing session")
        count("SELECT COUNT(*) FROM tasks WHERE parent_id IS NOT NULL AND parent_id NOT IN (SELECT id FROM tasks)",
              "bad_parent", need={"tasks": ["parent_id"]}, detail="tasks have a missing parent")
        count("SELECT COUNT(*) FROM tasks t JOIN tasks p ON p.id=t.parent_id WHERE p.session_id IS NOT t.session_id",
              "parent_other_session", need={"tasks": ["parent_id"]}, detail="tasks have a parent from another session")
        count("SELECT COUNT(*) FROM tasks WHERE parent_id=id", "self_parent", need={"tasks": ["parent_id"]})
        count("SELECT COUNT(*) FROM provider_calls WHERE task_id IS NOT NULL AND task_id NOT IN (SELECT id FROM tasks)",
              "calls_missing_task", "warn", {"provider_calls": ["task_id"]}, "provider calls refer to a missing task")
        count("SELECT COUNT(*) FROM notes_log WHERE session_id NOT IN (SELECT id FROM sessions)", "orphan_notes_log", "warn")
        count("SELECT COUNT(*) FROM quality_findings WHERE session_id NOT IN (SELECT id FROM sessions)", "orphan_findings", "warn")
        count("SELECT COUNT(*) FROM session_terms WHERE session_id NOT IN (SELECT id FROM sessions)", "orphan_terms", "warn") \
            if "session_terms" in tables else None
        if "usage_ledger" in tables:
            count("SELECT COUNT(*) FROM usage_ledger WHERE task_id IS NOT NULL AND task_id NOT IN (SELECT id FROM tasks)",
                  "ledger_missing_task", "warn")
            count("SELECT COUNT(*) FROM usage_ledger WHERE source NOT IN ('measured','estimated','unknown')", "ledger_bad_source")
            count("SELECT COUNT(*) FROM usage_ledger WHERE source='unknown' AND amount<>0", "ledger_unknown_nonzero", "warn")
            count("SELECT COUNT(*) FROM usage_reservations WHERE expires_at<?".replace("?", str(time.time())),
                  "stale_reservations", "info", detail="expired reservations (released at next start)")

        # --- duplicati
        count("SELECT COUNT(*) FROM (SELECT 1 FROM audio_chunks GROUP BY session_id, idx HAVING COUNT(*)>1)", "duplicate_chunks")
        count("SELECT COUNT(*) FROM (SELECT 1 FROM tasks WHERE state IN ('pending','running') AND dedupe_key IS NOT NULL"
              " GROUP BY dedupe_key HAVING COUNT(*)>1)", "duplicate_active_tasks", detail="dedupe keys active more than once")
        count("SELECT COUNT(*) FROM (SELECT 1 FROM tasks WHERE state='done' AND once=1 AND dedupe_key IS NOT NULL"
              " GROUP BY dedupe_key HAVING COUNT(*)>1)", "duplicate_completions", detail="'once' tasks completed more than once")
        count("SELECT COUNT(*) FROM (SELECT 1 FROM transcript GROUP BY session_id, start_s, end_s, text HAVING COUNT(*)>1)",
              "duplicate_transcript", "warn", detail="transcript segments repeated verbatim")

        # --- stati
        bad_s = q("SELECT state, COUNT(*) n FROM sessions WHERE state NOT IN (%s) GROUP BY state" % ",".join("?" * len(SESSION_STATES)),
                  SESSION_STATES)
        if bad_s:
            problem("error", "invalid_session_state", [tuple(r) for r in bad_s])
        bad_t = q("SELECT state, COUNT(*) n FROM tasks WHERE state NOT IN (%s) GROUP BY state" % ",".join("?" * len(TASK_STATES)),
                  TASK_STATES)
        if bad_t:
            problem("error", "invalid_task_state", [tuple(r) for r in bad_t])
        count("SELECT COUNT(*) FROM tasks WHERE state='done' AND finished_at IS NULL", "done_without_finish_time", "warn",
              {"tasks": ["finished_at"]})
        count("SELECT COUNT(*) FROM tasks WHERE state='running' AND lease_until<%f" % time.time(), "expired_leases", "info",
              detail="running tasks with an expired lease (reclaimed at next start)")
        count("SELECT COUNT(*) FROM tasks WHERE attempts>max_attempts", "attempts_over_limit", "warn")
        count("SELECT COUNT(*) FROM sessions s WHERE s.state='completed' AND EXISTS(SELECT 1 FROM tasks t WHERE"
              " t.session_id=s.id AND t.state IN ('pending','running') AND t.kind IN ('stt','notes','vision','document'))",
              "completed_with_required_tasks_pending", detail="completed sessions still have required tasks pending")
        count("SELECT COUNT(*) FROM sessions s WHERE s.state='completed' AND EXISTS(SELECT 1 FROM audio_chunks a WHERE"
              " a.session_id=s.id AND a.status='pending')", "completed_with_pending_chunks",
              detail="completed sessions with untranscribed pending chunks")
        count("SELECT COUNT(*) FROM audio_chunks a WHERE a.status='done' AND NOT EXISTS(SELECT 1 FROM transcript t WHERE"
              " t.session_id=a.session_id AND t.chunk_idx=a.idx) AND a.idx<=(SELECT merged_through FROM sessions s WHERE"
              " s.id=a.session_id) AND a.result_json<>'[]'", "chunk_done_not_in_transcript", "warn",
              detail="chunks marked done are missing from the merged transcript")
        count("SELECT COUNT(*) FROM audio_chunks WHERE status='failed'", "failed_chunks", "info",
              detail="audio chunks not transcribed (declared as gaps in the notes; the audio stays on disk)")
        # appunti: ogni sessione con blocchi deve avere una versione e un registro coerenti
        count("SELECT COUNT(*) FROM sessions s WHERE EXISTS(SELECT 1 FROM notes_blocks b WHERE b.session_id=s.id)"
              " AND s.notes_version<1", "blocks_without_version")
        count("SELECT COUNT(*) FROM notes_blocks b WHERE b.origin='user' AND b.locked=0", "user_block_unlocked", "warn",
              detail="user-edited blocks are not locked")
        # file audio: i blocchi in attesa devono avere il file su disco
        miss = [r["path"] for r in q("SELECT path FROM audio_chunks WHERE status IN ('pending','failed')") if not Path(r["path"]).exists()]
        if miss:
            problem("warn", "chunk_file_missing", f"{len(miss)} pending/failed chunks have no audio file on disk")

        out["states"] = {"sessions": [tuple(r) for r in q("SELECT state, COUNT(*) FROM sessions GROUP BY 1")],
                         "tasks": [tuple(r) for r in q("SELECT kind, state, COUNT(*) FROM tasks GROUP BY 1,2")]}
    finally:
        conn.close()
    out["problems"] = problems
    out["ok"] = not any(p["severity"] == "error" for p in problems)
    return out


def main(argv: list[str]) -> int:
    from .config import data_dir
    path = Path(argv[1]) if len(argv) > 1 else data_dir() / "universityagent.db"
    if not path.exists():
        print(f"No database at {path}")
        return 2
    res = audit(path)
    print(json.dumps(res, indent=1, default=str))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
