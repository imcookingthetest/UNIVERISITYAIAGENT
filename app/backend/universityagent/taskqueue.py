"""Coda persistente di task su SQLite: priorità, retry con backoff, lease, nessun duplicato."""
from __future__ import annotations

import json
import random
import time
from typing import Callable

from .secrets_store import redact

# Ordine inderogabile: la registrazione non è un task (non dipende da nessuna coda).
PRIORITY = {"stt": 1, "chat": 2, "notes": 2, "document": 3, "vision": 3, "correction": 4, "quality": 5, "finalize": 6, "complete": 7}
AGENT_OF = {"stt": "audio", "notes": "writing", "document": "document", "vision": "vision", "correction": "correction",
            "quality": "quality", "finalize": "finalizer", "complete": "completer", "chat": "assistant"}


def backoff(attempt: int, base: float = 5.0, cap: float = 300.0, rng: random.Random | None = None) -> float:
    """Backoff esponenziale con jitter (0,5-1,5 volte), limitato."""
    r = (rng or random).uniform(0.5, 1.5)
    return min(cap, base * 2 ** max(0, attempt - 1)) * r


# Stati visibili all'utente. Nel database `state` resta pending|running|done|failed|cancelled; l'attesa è in `wait_reason`.
STATUS_LABEL = {"pending": "Pending", "running": "Running", "retrying": "Retrying", "completed": "Completed",
                "failed": "Failed", "waiting_for_quota": "Waiting for provider quota",
                "waiting_for_provider": "Waiting for provider", "cancelled": "Cancelled"}


def display_status(state: str, wait_reason: str | None) -> str:
    if state == "done":
        return "completed"
    if state in ("running", "failed", "cancelled"):
        return state
    return {"quota": "waiting_for_quota", "provider": "waiting_for_provider", "retry": "retrying"}.get(wait_reason or "", "pending")


class TaskQueue:
    def __init__(self, db, clock: Callable[[], float] = time.time, lease_s: float = 600.0):
        self.db, self.clock, self.lease_s = db, clock, lease_s
        self.exhausted: list = []
        self.accepts: Callable[[str], bool] | None = None     # impostato dall'app: False = l'agente è spento, nessun task

    def enqueue(self, kind: str, session_id: str | None, payload: dict | None = None, *,
                dedupe_key: str | None = None, once: bool = True, max_attempts: int = 5,
                not_before: float = 0.0, parent_id: int | None = None, source_refs: list[str] | None = None) -> int | None:
        """once=True: mai ripetuto se esiste già (anche concluso). once=False: evita solo duplicati attivi.
        Un agente opzionale spento dall'utente (Settings) non riceve task: None, come per un duplicato."""
        if self.accepts is not None and not self.accepts(kind):
            return None
        now = self.clock()
        with self.db.tx() as conn:
            if dedupe_key:
                states = ("pending", "running", "done") if once else ("pending", "running")
                marks = ",".join("?" * len(states))
                if conn.execute(f"SELECT 1 FROM tasks WHERE dedupe_key=? AND state IN ({marks})",
                                (dedupe_key, *states)).fetchone():
                    return None
            return conn.execute(
                "INSERT INTO tasks(session_id,kind,priority,payload,dedupe_key,once,max_attempts,not_before,created_at,"
                "updated_at,agent,parent_id,source_refs) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (session_id, kind, PRIORITY[kind], json.dumps(payload or {}), dedupe_key, int(once),
                 max_attempts, not_before, now, now, AGENT_OF.get(kind), parent_id,
                 json.dumps(source_refs or []))).lastrowid

    def cancel(self, task_id: int, reason: str = "cancelled") -> bool:
        """Annulla un task non ancora concluso (quello in esecuzione finisce, ma il risultato non viene ripreso)."""
        with self.db.tx() as conn:
            return conn.execute("UPDATE tasks SET state='cancelled', last_error=?, finished_at=?, updated_at=? WHERE id=?"
                                " AND state IN ('pending','running')",
                                (reason, self.clock(), self.clock(), task_id)).rowcount == 1

    def cancel_session(self, session_id: str, kinds: tuple[str, ...]) -> int:
        with self.db.tx() as conn:
            return conn.execute(f"UPDATE tasks SET state='cancelled', finished_at=?, updated_at=? WHERE session_id=? AND"
                                f" state='pending' AND kind IN ({','.join('?' * len(kinds))})",
                                (self.clock(), self.clock(), session_id, *kinds)).rowcount

    def is_cancelled(self, task_id: int) -> bool:
        r = self.db.one("SELECT state FROM tasks WHERE id=?", (task_id,))
        return bool(r and r["state"] == "cancelled")

    def claim(self, kinds: tuple[str, ...] | None = None):
        """Prende il task pronto con priorità più alta; riprende anche quelli con lease scaduto."""
        now = self.clock()
        with self.db.tx() as conn:
            where = "((state='pending' AND not_before<=?) OR (state='running' AND lease_until<?))"
            args: list = [now, now]
            if kinds:
                where += f" AND kind IN ({','.join('?' * len(kinds))})"
                args += list(kinds)
            while True:
                row = conn.execute(f"SELECT * FROM tasks WHERE {where} ORDER BY priority, id LIMIT 1", args).fetchone()
                if not row:
                    return None
                if row["attempts"] >= row["max_attempts"]:  # tentativi esauriti (es. lease scaduto più volte)
                    conn.execute("UPDATE tasks SET state='failed', updated_at=?, last_error=COALESCE(last_error,'tentativi esauriti')"
                                 " WHERE id=?", (now, row["id"]))
                    self.exhausted.append(row)
                    continue
                conn.execute("UPDATE tasks SET state='running', attempts=attempts+1, lease_until=?, updated_at=?,"
                             " started_at=COALESCE(started_at, ?), wait_reason=NULL WHERE id=?",
                             (now + self.lease_s, now, now, row["id"]))
                return conn.execute("SELECT * FROM tasks WHERE id=?", (row["id"],)).fetchone()

    def pop_exhausted(self) -> list:
        """Task chiusi come 'failed' dentro claim(): chi li gestisce deve poter reagire (es. dichiarare la lacuna audio)."""
        out, self.exhausted = self.exhausted, []
        return out

    # Le scritture di esito valgono solo per il tentativo che ha preso il task (`attempt` = valore di `attempts` al claim):
    # se la lease è scaduta e un altro worker lo ha ripreso, l'esito tardivo del primo viene ignorato. Così un task
    # concluso non torna mai in coda e non si applica due volte.
    def complete(self, task_id: int, attempt: int | None = None) -> bool:
        now = self.clock()
        sql = "UPDATE tasks SET state='done', updated_at=?, finished_at=?, wait_reason=NULL WHERE id=? AND state='running'"
        args: tuple = (now, now, task_id)
        if attempt is not None:
            sql, args = sql + " AND attempts=?", args + (attempt,)
        with self.db.tx() as conn:
            return conn.execute(sql, args).rowcount == 1

    def fail(self, task_id: int, error: str, *, retry_in: float | None = None, code: str | None = None,
             base: float = 5.0, cap: float = 300.0, attempt: int | None = None) -> str:
        """Errore: ritenta con backoff esponenziale + jitter finché restano tentativi, poi 'failed'."""
        now = self.clock()
        with self.db.tx() as conn:
            row = conn.execute("SELECT attempts,max_attempts,state FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row["state"] != "running" or (attempt is not None and row["attempts"] != attempt):
                return row["state"]            # concluso, annullato o già ripreso da un altro tentativo: nessun effetto
            if row["attempts"] >= row["max_attempts"]:
                state, nb, wr = "failed", 0.0, None
            else:
                state, wr = "pending", "retry"
                nb = now + (retry_in if retry_in is not None else backoff(row["attempts"], base, cap))
            conn.execute("UPDATE tasks SET state=?, not_before=?, last_error=?, error_code=?, updated_at=?, wait_reason=?,"
                         " finished_at=CASE WHEN ?='failed' THEN ? ELSE finished_at END WHERE id=?",
                         (state, nb, (redact(error) or "")[:1000], code, now, wr, state, now, task_id))
            return state

    def fail_permanently(self, task_id: int, error: str, code: str | None = None, attempt: int | None = None) -> str:
        now = self.clock()
        sql = ("UPDATE tasks SET state='failed', last_error=?, error_code=?, updated_at=?, finished_at=?, wait_reason=NULL"
               " WHERE id=? AND state='running'")
        args: tuple = ((redact(error) or "")[:1000], code, now, now, task_id)
        if attempt is not None:
            sql, args = sql + " AND attempts=?", args + (attempt,)
        self.db.execute(sql, args)
        return "failed"

    def retry_failed(self, task_id: int) -> bool:
        """Un task fallito resta recuperabile: l'utente (o un comando) lo rimette in coda con i tentativi azzerati."""
        now = self.clock()
        with self.db.tx() as conn:
            return conn.execute("UPDATE tasks SET state='pending', attempts=0, not_before=0, lease_until=0, wait_reason=NULL,"
                                " finished_at=NULL, updated_at=? WHERE id=? AND state='failed'", (now, task_id)).rowcount == 1

    # Che cosa passa da un agente al successivo. Ogni voce descrive un legame che il codice crea davvero (task figlio con
    # parent_id, oppure riferimento a un'uscita: audio:<sessione>:<da>-<a>); nessun contenuto di messaggio viene inventato.
    HANDOFF_PAYLOAD = {("stt", "notes"): "Transcript segments", ("vision", "notes"): "Photo reading", ("document", "notes"): "Document text",
                       ("notes", "quality"): "Updated notes for review", ("quality", "correction"): "Quality finding",
                       ("finalize", "quality"): "Final review request", ("finalize", "complete"): "Session close request"}

    def handoffs(self, session_id: str, limit: int = 200) -> list[dict]:
        rows = {r["id"]: r for r in self.db.query("SELECT id,kind,agent,parent_id,source_refs,state,wait_reason,created_at,finished_at,"
                                                   "dedupe_key FROM tasks WHERE session_id=? ORDER BY id DESC LIMIT 800", (session_id,))}
        by_key = {r["dedupe_key"]: r for r in rows.values() if r["dedupe_key"]}
        out = []
        for r in sorted(rows.values(), key=lambda x: x["id"]):
            srcs: list[tuple[dict, str]] = []
            parent = rows.get(r["parent_id"]) if r["parent_id"] else None
            if parent and parent["kind"] != r["kind"]:                 # notes -> notes (altro giro) non è un passaggio tra agenti
                detail = ", ".join(x for x in json.loads(r["source_refs"] or "[]") if x.startswith(("img:", "finding:", "doc:")))
                srcs.append((parent, detail))
            for ref in json.loads(r["source_refs"] or "[]"):
                if ref.startswith("audio:"):
                    try:
                        _, sid, span = ref.split(":", 2)
                        lo, hi = (int(x) for x in span.split("-"))
                    except ValueError:
                        continue
                    stt = by_key.get(f"stt:{sid}:{hi}")
                    if stt:
                        srcs.append((stt, f"audio blocks {lo}–{hi}"))
            for src, detail in srcs:
                shown = display_status(r["state"], r["wait_reason"])
                out.append({"id": f"{src['id']}>{r['id']}", "from_task": src["id"], "to_task": r["id"], "from_kind": src["kind"],
                            "to_kind": r["kind"], "from_agent": src["agent"], "to_agent": r["agent"],
                            "payload": self.HANDOFF_PAYLOAD.get((src["kind"], r["kind"]), f"{src['kind']} output"), "detail": detail,
                            "at": r["created_at"], "status": shown, "status_label": STATUS_LABEL[shown],
                            "from_state": src["state"], "to_state": r["state"]})
        return out[-limit:]

    def cancel_kinds(self, kinds: tuple[str, ...], reason: str) -> int:
        """L'utente ha spento un agente: i suoi task ancora in coda vengono tolti dalla pipeline (quello in corso finisce)."""
        if not kinds:
            return 0
        now = self.clock()
        with self.db.tx() as conn:
            return conn.execute(f"UPDATE tasks SET state='cancelled', last_error=?, finished_at=?, updated_at=? WHERE state='pending'"
                                f" AND kind IN ({','.join('?' * len(kinds))})", (reason, now, now, *kinds)).rowcount

    def trace(self, session_id: str, limit: int = 500) -> list[dict]:
        rows = self.db.query("SELECT id,session_id,kind,agent,model,parent_id,source_refs,state,wait_reason,attempts,"
                             "started_at,finished_at,usage_json,error_code,last_error,not_before,created_at FROM tasks WHERE session_id=?"
                             " ORDER BY id DESC LIMIT ?", (session_id, limit))
        out = []
        for r in rows:
            d = dict(r)
            d["source_refs"] = json.loads(d["source_refs"] or "[]")
            d["usage"] = json.loads(d.pop("usage_json") or "{}")
            d["status"] = display_status(d["state"], d.get("wait_reason"))
            d["status_label"] = STATUS_LABEL[d["status"]]
            out.append(d)
        return out

    def defer(self, task_id: int, seconds: float, reason: str = "", code: str = "provider",
              attempt: int | None = None) -> None:
        """Nessun provider utilizzabile adesso: rimanda senza consumare un tentativo.
        code: 'quota' (Waiting for provider quota) | 'provider' (Waiting for provider)."""
        now = self.clock()
        sql = ("UPDATE tasks SET state='pending', attempts=MAX(attempts-1,0), not_before=?, last_error=?, updated_at=?,"
               " wait_reason=? WHERE id=? AND state='running'")
        args: tuple = (now + seconds, (redact(reason) or "")[:1000], now,
                       code if code in ("quota", "provider", "retry") else "provider", task_id)
        if attempt is not None:
            sql, args = sql + " AND attempts=?", args + (attempt,)
        self.db.execute(sql, args)

    def recover(self) -> int:
        """All'avvio: i task rimasti 'running' (arresto brusco) tornano in coda."""
        with self.db.tx() as conn:
            return conn.execute("UPDATE tasks SET state='pending', lease_until=0, wait_reason='retry' WHERE state='running'").rowcount

    def stats(self, session_id: str | None = None) -> dict:
        sql, args = "SELECT kind,state,COUNT(*) n FROM tasks", ()
        if session_id:
            sql, args = sql + " WHERE session_id=?", (session_id,)
        out: dict = {}
        for r in self.db.query(sql + " GROUP BY kind,state", args):
            out.setdefault(r["kind"], {})[r["state"]] = r["n"]
        return out

    def waiting(self, session_id: str | None = None) -> dict:
        """Task in attesa per motivo: {'quota': n, 'provider': n, 'retry': n}."""
        sql, args = "SELECT wait_reason, COUNT(*) n FROM tasks WHERE state='pending' AND wait_reason IS NOT NULL", ()
        if session_id:
            sql, args = sql + " AND session_id=?", (session_id,)
        return {r["wait_reason"]: r["n"] for r in self.db.query(sql + " GROUP BY wait_reason", args)}

    def active(self, session_id: str) -> int:
        return self.db.one("SELECT COUNT(*) n FROM tasks WHERE session_id=? AND state IN ('pending','running')",
                           (session_id,))["n"]
