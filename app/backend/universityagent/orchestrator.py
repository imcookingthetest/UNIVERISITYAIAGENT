"""Session Orchestrator: unico coordinatore. Il controllo resta qui; gli agenti sono capacità limitate chiamate con
task tracciati (id, sessione, agente, modello, task padre, fonti, tempi, uso, errore).

Schemi usati (deterministici, nessun coordinatore basato su LLM):
- pipeline sequenziale: blocco audio -> trascrizione -> unione in ordine -> Context Manager -> Writing Agent -> Note Applier;
- esecuzione parallela: worker con limiti di concorrenza per agente (es. trascrizione mentre si analizza una foto);
- dispatcher: il tipo di task decide lo specialista; il router del Gateway sceglie il modello testato per la modalità;
- evaluator-optimizer: Quality Agent -> proposta -> Writing Agent (correzione mirata) -> Note Applier, con un tetto.
La registrazione non dipende da nessuna coda né da nessun provider.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

from . import photos, profiles
from .agents import (CONTINUATION_LIMIT, AudioAgent, ContextManager, DocumentAgent, QualityAgent, VisionAgent,
                     WritingAgent)
from .contracts import ValidationError
from .gateway import CURRENT_TASK, Deferred, Gateway, error_code
from .notes import NoteStore, StaleVersion
from .providers.base import ProviderError
from .registry import AGENT_BY_KIND
from .taskqueue import TaskQueue

log = logging.getLogger("universityagent.orchestrator")
MAX_WORKERS = max(k["max"] for k in profiles.ORCH_KNOBS if k["id"] == "workers")      # thread avviati; il profilo ne attiva da 1 a questo numero

# Segnali verbali (inglese: il prodotto è solo in inglese) che il docente sta dicendo qualcosa che conta.
IMPORTANT_CUES = re.compile(
    r"\b(remember (that|this)|this (is|will be) (important|on the exam|in the exam)|on the exam|exam question|"
    r"key (point|idea|result)|the (main|key) (result|theorem|idea)|pay attention|write this down|definition of|"
    r"let me (define|prove|derive)|we (define|prove|derive)|theorem|common mistake|don'?t forget)\b", re.I)


class Orchestrator:
    def __init__(self, db, queue: TaskQueue, gateway: Gateway, settings, notes: NoteStore, session_root,
                 clock=time.time):
        self.db, self.q, self.gw, self.s, self.notes, self.clock = db, queue, gateway, settings, notes, clock
        self.root = session_root
        self.audio = AudioAgent(db, gateway, settings)
        self.ctx = ContextManager(db, notes, settings.context_chars)
        self.writer = WritingAgent(db, gateway, notes, self.ctx, settings)
        self.vision = VisionAgent(db, gateway, settings)
        self.documents = DocumentAgent(db, self.vision)
        self.quality = QualityAgent(db, gateway, notes)
        from .chat import ChatAgent
        self.chat = ChatAgent(db, queue, gateway, notes, settings, clock)
        self.handlers = {"chat": lambda task, payload: self.chat.answer(task["session_id"], payload["message_id"]),
"stt": self._stt, "notes": self._notes, "finalize": self._finalize, "vision": self._vision,
                         "document": self._document, "quality": self._quality, "correction": self._correction,
                         "complete": self._complete}
        self._stop = threading.Event()
        self._running: dict[str, int] = {}
        self._slots = threading.Lock()

    # ---------- impostazioni del profilo attivo ----------
    def opts(self) -> dict:
        """Impostazioni scelte dall'utente per il profilo attivo (vedi profiles.ORCH_KNOBS), lette a ogni uso: un cambio di profilo vale
        subito. Senza profilo dell'utente valgono i predefiniti di Settings."""
        fn = getattr(self.gw, "orchestrator_options", None)
        try:
            return fn() if fn else profiles.effective(self.s, None)
        except Exception:
            log.exception("impostazioni dell'orchestratore non leggibili: valgono i predefiniti")
            return profiles.effective(self.s, None)

    # ---------- ciclo ----------
    def run_once(self, kinds: tuple[str, ...] | None = None) -> bool:
        """Esegue un task pronto (rispettando la concorrenza per agente). False se non c'è nulla da fare."""
        with self._slots:   # scelta + presa + prenotazione dello slot in modo atomico tra i worker
            allowed = tuple(k for k in (kinds if kinds is not None else AGENT_BY_KIND)
                            if self._running.get(k, 0) < (AGENT_BY_KIND[k].concurrency if k in AGENT_BY_KIND else 1)
                            and self.gw.kind_enabled(k))           # agente spento dall'utente: i suoi task non si eseguono
            task = self.q.claim(allowed) if allowed else None
            if task is not None:
                self._running[task["kind"]] = self._running.get(task["kind"], 0) + 1
        for dead in self.q.pop_exhausted():
            if dead["kind"] == "stt":
                self.audio.give_up(dead["session_id"], json.loads(dead["payload"])["idx"], "attempts exhausted")
        if task is None:
            return False
        try:
            self._execute(task)
        finally:
            with self._slots:
                self._running[task["kind"]] -= 1
        return True

    def _execute(self, task) -> None:
        payload = json.loads(task["payload"])
        spec = AGENT_BY_KIND.get(task["kind"])
        handler = self.handlers.get(task["kind"])
        self.ctx.budget = self.opts()["context_chars"]          # budget di contesto del profilo attivo (vale per questo task)
        attempt = task["attempts"]       # esito valido solo per questo tentativo (vedi TaskQueue.complete)
        token = CURRENT_TASK.set({"task_id": task["id"], "agent": spec.id if spec else task["kind"],
                                  "attempt": attempt, "seq": 0})
        try:
            if handler is None:
                raise ProviderError(f"task '{task['kind']}' non implementato", retryable=False)
            handler(task, payload)
            self.q.complete(task["id"], attempt)
        except Deferred as d:
            self.q.defer(task["id"], d.retry_in, d.reason, d.code, attempt)
        except StaleVersion as exc:
            self.q.defer(task["id"], 1.0, str(exc), "retry", attempt)
        except Exception as exc:
            retryable = getattr(exc, "retryable", True)
            wait = getattr(exc, "retry_after", None)
            code = "invalid_output" if isinstance(exc, ValidationError) else error_code(exc)
            msg = f"{type(exc).__name__}: {exc}"
            base, cap = (spec.backoff_base_s, spec.backoff_max_s) if spec else (5.0, 300.0)
            state = (self.q.fail(task["id"], msg, retry_in=wait, code=code, base=base, cap=cap, attempt=attempt) if retryable
                     else self.q.fail_permanently(task["id"], msg, code=code, attempt=attempt))
            if state == "failed" and task["kind"] == "stt":
                self.audio.give_up(task["session_id"], payload["idx"], str(exc))
            self.db.event(task["session_id"], "warn", f"{task['kind']} #{task['id']} {state}: {exc}")
        finally:
            CURRENT_TASK.reset(token)

    def run_forever(self, idle_s: float = 1.0) -> None:
        """Avvia i worker (esecuzione parallela con limiti per agente) e il pianificatore; ritorna allo stop."""
        # Si avviano sempre MAX_WORKERS thread; quanti lavorano davvero lo decide il profilo attivo a ogni giro (gli altri restano fermi).
        workers = [threading.Thread(target=self._worker, args=(idle_s, i), name=f"worker-{i}", daemon=True)
                   for i in range(max(MAX_WORKERS, int(getattr(self.s, "workers", 3))))]
        for w in workers:
            w.start()
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("errore nel pianificatore")
            self._stop.wait(idle_s)
        for w in workers:
            w.join(timeout=5)

    def _worker(self, idle_s: float, index: int = 0) -> None:
        while not self._stop.is_set():
            try:
                if index >= self.opts()["workers"]:        # oltre il numero di worker scelto dal profilo: fermo, senza prendere task
                    self._stop.wait(idle_s)
                    continue
                if not self.run_once():
                    self._stop.wait(idle_s)
            except Exception:
                log.exception("errore nel worker")
                self._stop.wait(2.0)

    def stop(self) -> None:
        self._stop.set()

    def drain(self, max_steps: int = 10000, advance_time: float = 0.0) -> int:
        """Per i test: esegue finché la coda è vuota (i task rimandati non contano)."""
        n = 0
        while n < max_steps:
            self.tick()
            if not self.run_once():
                break
            n += 1
        return n

    # ---------- pianificazione ----------
    def tick(self) -> None:
        """Appunti ogni notes_interval_s (~7 min) durante la registrazione, se c'è trascrizione nuova; prima, ma non prima di
        notes_early_min_s dall'ultimo giro, se nel testo nuovo compare un evento importante (vedi IMPORTANT_CUES)."""
        now = self.clock()
        photos.release_due(self.db, self.q, self.s, now)          # foto con tempo scaduto (o sessione chiusa) -> analisi
        opts = self.opts()
        for s in self.db.query("SELECT id,last_notes_enqueued,notes_cursor,merged_through FROM sessions WHERE state='recording'"):
            if s["merged_through"] <= s["notes_cursor"]:
                continue
            since = now - s["last_notes_enqueued"]
            if since >= opts["notes_interval_s"]:
                self.request_notes(s["id"])
            elif since >= opts["notes_early_min_s"]:
                cue = self.important_event(s["id"], s["notes_cursor"], s["merged_through"])
                if cue:
                    self.db.event(s["id"], "info", f"early notes update: {cue}")
                    self.request_notes(s["id"], refs=["event:important"])

    def important_event(self, session_id: str, cursor: int, merged: int) -> str | None:
        """Evento che giustifica un aggiornamento anticipato: segnali verbali del docente su ciò che conta (deterministico,
        nessun modello). Gli eventi visivi (foto elaborata) anticipano già l'aggiornamento in `_vision`."""
        text = " ".join(r["text"] for r in self.db.query(
            "SELECT text FROM transcript WHERE session_id=? AND chunk_idx>? AND chunk_idx<=? ORDER BY id", (session_id, cursor, merged)))
        m = IMPORTANT_CUES.search(text)
        return f"the lecturer said \"{m.group(0).lower()}\"" if m else None

    def _audio_ref(self, session_id: str) -> list[str]:
        """Riferimento all'uscita dell'Audio Agent che questo giro di appunti consuma: blocchi trascritti dopo l'ultimo giro."""
        s = self.db.one("SELECT notes_cursor,merged_through FROM sessions WHERE id=?", (session_id,))
        if not s or s["merged_through"] <= s["notes_cursor"]:
            return []
        return [f"audio:{session_id}:{s['notes_cursor'] + 1}-{s['merged_through']}"]

    def request_notes(self, session_id: str, parent_id: int | None = None, refs: list[str] | None = None) -> None:
        if refs is None and parent_id is None:
            refs = self._audio_ref(session_id)
        self.q.enqueue("notes", session_id, {}, dedupe_key=f"notes:{session_id}", once=False,
                       max_attempts=self.s.max_attempts, parent_id=parent_id, source_refs=refs)
        self.db.execute("UPDATE sessions SET last_notes_enqueued=? WHERE id=?", (self.clock(), session_id))

    # ---------- gestori ----------
    def _stt(self, task, payload) -> None:
        self.audio.run_chunk(task["session_id"], payload["idx"])

    def _notes(self, task, payload) -> None:
        sid = task["session_id"]
        out = self.writer.update_notes(sid)
        if out.get("more"):
            self.request_notes(sid, parent_id=task["id"])
        s = self.db.one("SELECT state,notes_rounds FROM sessions WHERE id=?", (sid,))
        every = self.opts()["quality_every_rounds"]
        if (not out.get("noop") and s["state"] == "recording" and every and s["notes_rounds"] % every == 0):
            # revisione durante la lezione: bassa priorità, solo sui blocchi recenti
            self.q.enqueue("quality", sid, {"final": False}, dedupe_key=f"quality:{sid}:r{s['notes_rounds']}",
                           max_attempts=AGENT_BY_KIND["quality"].max_attempts, parent_id=task["id"])

    def _vision(self, task, payload) -> None:
        if "material_id" in payload:                    # compatibilità con task creati da versioni precedenti
            self.documents.run(payload["material_id"])
            return
        sid = self.vision.run_image(payload["image_id"])
        if sid and self.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "recording":
            self.request_notes(sid, parent_id=task["id"], refs=[f"img:{payload['image_id']}"])

    def _document(self, task, payload) -> None:
        self.documents.run(payload["material_id"])

    def _quality(self, task, payload) -> None:
        sid = task["session_id"]
        final = payload.get("final", True)
        new, remaining = self.quality.review_pass(sid, final=final)
        for fid in self.quality.correctable(sid, new, self.opts()["max_corrections"]):
            self.q.enqueue("correction", sid, {"finding_id": fid}, dedupe_key=f"correction:{fid}",
                           max_attempts=AGENT_BY_KIND["correction"].max_attempts, parent_id=task["id"],
                           source_refs=[f"finding:{fid}"])
        step = int(payload.get("continued", 0))
        if remaining and step < CONTINUATION_LIMIT:      # tetto di richieste per task raggiunto: i blocchi rimasti passano a un nuovo task
            self.q.enqueue("quality", sid, {"final": final, "continued": step + 1}, dedupe_key=f"quality:{sid}:{'final' if final else 'live'}:c{step + 1}",
                           max_attempts=AGENT_BY_KIND["quality"].max_attempts, parent_id=task["id"])

    def _correction(self, task, payload) -> None:
        sid = task["session_id"]
        self.writer.correct(sid, payload["finding_id"])
        s = self.db.one("SELECT state,title FROM sessions WHERE id=?", (sid,))
        if s["state"] == "completed":                   # correzione arrivata dopo la chiusura: riesporta
            self._export(sid, s["title"])

    def _export(self, sid: str, title: str) -> None:
        out = self.root / sid / "notes.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.notes.render_markdown(sid, title), encoding="utf-8")

    def _finalize(self, task, payload) -> None:
        sid = task["session_id"]
        # Una lezione non è "finita" finché restano task richiesti (trascrizione, appunti, foto, materiali): se aspettano
        # quota o provider la lezione resta in elaborazione e lo stato "Waiting for provider quota" è visibile.
        busy = self.db.query("SELECT kind,state,wait_reason FROM tasks WHERE session_id=? AND state IN ('pending','running')"
                             " AND kind IN ('stt','notes','vision','document')", (sid,))
        last = self.db.one("SELECT MAX(idx) m FROM audio_chunks WHERE session_id=?", (sid,))["m"]
        merged = self.db.one("SELECT merged_through FROM sessions WHERE id=?", (sid,))["merged_through"]
        if busy or (last is not None and merged < last):
            raise self._still_waiting(busy, "elaborazione audio ancora in corso")
        for _ in range(30):  # consolidamento finale degli appunti
            if self.writer.update_notes(sid).get("noop"):
                break
        s = self.db.one("SELECT title FROM sessions WHERE id=?", (sid,))
        self._export(sid, s["title"])
        self.db.execute("UPDATE sessions SET state='reviewing', review_started=? WHERE id=?", (self.clock(), sid))
        # la revisione in corso durante la lezione non serve più: si fa quella finale su tutti gli appunti
        self.q.cancel_session(sid, ("quality",))
        self.q.enqueue("quality", sid, {"final": True}, dedupe_key=f"quality:{sid}:final",
                       max_attempts=AGENT_BY_KIND["quality"].max_attempts, parent_id=task["id"])
        self.q.enqueue("complete", sid, {}, dedupe_key=f"complete:{sid}", max_attempts=200, parent_id=task["id"])

    @staticmethod
    def _still_waiting(busy, reason: str) -> Deferred:
        """Deferred per finalize/complete: se tutto ciò che manca aspetta quota o provider, si ricontrolla con calma."""
        waits = [b["wait_reason"] for b in busy if b["state"] == "pending" and b["wait_reason"] in ("quota", "provider")]
        if busy and len(waits) == len(busy):
            code = "quota" if "quota" in waits else "provider"
            return Deferred(30.0, f"{reason} (waiting for {'provider quota' if code == 'quota' else 'a provider'})", code)
        return Deferred(2.0, reason, "retry")

    def _complete(self, task, payload) -> None:
        sid = task["session_id"]
        required = self.db.query("SELECT kind,state,wait_reason FROM tasks WHERE session_id=? AND state IN ('pending','running')"
                                 " AND kind IN ('stt','notes','vision','document')", (sid,))
        if required:     # mai "completed" con lavoro richiesto ancora da fare
            raise self._still_waiting(required, "lavoro richiesto ancora in coda")
        s = self.db.one("SELECT title,review_started FROM sessions WHERE id=?", (sid,))
        pending = self.db.query("SELECT kind,state,last_error FROM tasks WHERE session_id=? AND kind IN ('quality',"
                                "'correction') AND state IN ('pending','running')", (sid,))
        timeout = getattr(self.s, "review_timeout_s", 900.0)
        if pending and self.clock() - s["review_started"] < timeout:
            raise Deferred(5.0, "revisione finale in corso")
        if pending:   # revisione non disponibile (quota o provider): la lezione si chiude comunque, la revisione resta in coda
            self.db.event(sid, "warn", "final review not completed yet; it stays queued: "
                                       + "; ".join(f"{p['kind']}: {p['last_error'] or p['state']}" for p in pending)[:300])
        self._export(sid, s["title"])
        self.db.execute("UPDATE sessions SET state='completed' WHERE id=?", (sid,))
