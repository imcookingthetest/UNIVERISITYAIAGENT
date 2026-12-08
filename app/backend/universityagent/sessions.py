"""Controllo della lezione: START/STOP, registrazione, blocchi audio, recupero dopo interruzioni."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from .prefs import Prefs
from .recorder import AudioSource, FileSource, MicSource, Recorder, rechunk_from_full
from .taskqueue import STATUS_LABEL, TaskQueue


class LessonController:
    def __init__(self, db, queue: TaskQueue, settings, root: Path, clock=time.time):
        self.db, self.q, self.s, self.root, self.clock = db, queue, settings, Path(root), clock
        self.recorders: dict[str, Recorder] = {}
        self.prefs = Prefs(self.root)

    # ---------- corsi ----------
    def create_course(self, name: str) -> int:
        row = self.db.one("SELECT id FROM courses WHERE name=?", (name,))
        return row["id"] if row else self.db.execute("INSERT INTO courses(name) VALUES(?)", (name,))

    def courses(self):
        return [dict(r) for r in self.db.query("SELECT * FROM courses ORDER BY name")]

    # ---------- percorsi ----------
    def session_dir(self, session_id: str) -> Path:
        return self.root / "sessions" / session_id

    # ---------- START ----------
    def start_lesson(self, course_id: int, title: str = "", source: AudioSource | None = None) -> str:
        sid = uuid.uuid4().hex[:12]
        d = self.session_dir(sid)
        (d / "audio").mkdir(parents=True)
        self.db.execute("INSERT INTO sessions(id,course_id,title,state,language,data_mode,started_at)"
                        " VALUES(?,?,?,'recording',?,?,datetime('now'))",
                        (sid, course_id, title, self.s.note_language, self.s.data_mode))
        src = source or self._dev_source() or MicSource(self.s.sample_rate, self.prefs.get("input_device"))
        rec = Recorder(src, d / "audio" / "full.wav", d / "audio" / "chunks", lambda *a: self._on_chunk(sid, *a),
                       self.s.segment_s, self.s.overlap_s)
        self.recorders[sid] = rec
        rec.start()
        return sid

    def _dev_source(self) -> AudioSource | None:
        """Solo sviluppo, con provider finti abilitati: UA_AUDIO_FILE sostituisce il microfono con un file letto in tempo reale."""
        path = os.environ.get("UA_AUDIO_FILE")
        return FileSource(path, realtime=True) if self.s.allow_mock and path else None

    def _on_chunk(self, sid: str, idx: int, start_s: float, end_s: float, path: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO audio_chunks(session_id,idx,start_s,end_s,path) VALUES(?,?,?,?,?)",
                        (sid, idx, start_s, end_s, path))
        self.q.enqueue("stt", sid, {"idx": idx}, dedupe_key=f"stt:{sid}:{idx}", max_attempts=self.s.max_attempts,
                       source_refs=[f"audio:{sid}:{idx}"])
        self.db.execute("UPDATE sessions SET recorded_seconds=? WHERE id=?", (end_s, sid))

    # ---------- STOP ----------
    def stop_lesson(self, sid: str) -> None:
        rec = self.recorders.pop(sid, None)
        self.db.execute("UPDATE sessions SET state='stopping', stop_requested=1 WHERE id=?", (sid,))
        if rec:
            rec.stop()
            self.db.execute("UPDATE sessions SET recorded_seconds=? WHERE id=?", (rec.seconds, sid))
            if rec.error:
                self.db.event(sid, "error", f"registrazione terminata con errore: {rec.error}")
        self.db.execute("UPDATE sessions SET state='processing', ended_at=datetime('now') WHERE id=?", (sid,))
        from . import photos
        photos.release_due(self.db, self.q, self.s, self.clock(), sid, force=True)   # le foto ancora in attesa vanno all'analisi ora
        self.q.enqueue("finalize", sid, {}, dedupe_key=f"finalize:{sid}", max_attempts=50)

    def wait_recorder(self, sid: str, timeout: float = 60.0) -> None:
        """Per sorgenti da file: attende che il registratore abbia letto tutto."""
        rec = self.recorders.get(sid)
        if rec and rec._thread:
            rec._thread.join(timeout)

    # ---------- immagini e materiali ----------
    def _store_image(self, sid: str, src: str | None, data: bytes | None, ext: str) -> Path:
        """Copia e verifica il file di una foto; se non è un'immagine valida non resta nulla sul disco."""
        from .materials import IMAGE_EXT, UnsupportedFile
        if src:
            ext = Path(src).suffix.lower()
        if ext not in IMAGE_EXT:
            raise UnsupportedFile(f"Unsupported image type: {ext}")
        d = self.session_dir(sid) / "images"
        d.mkdir(parents=True, exist_ok=True)
        # the original file name survives after "__" so the interface can show it (pasted images have none)
        stem = re.sub(r"[^\w\- ]+", "", Path(src).stem).strip()[:60] if src else ""
        dest = d / f"img_{time.time_ns() // 1000}{'__' + stem if stem else ''}{ext}"
        if src:
            shutil.copy2(src, dest)
        else:
            dest.write_bytes(data or b"")
        try:
            from PIL import Image
            Image.open(dest).verify()
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        return dest

    def add_image(self, sid: str, src: str | None = None, data: bytes | None = None, ext: str = ".png", stage: bool = True) -> int:
        """Foto di lavagna/appunti: salvata con il momento della lezione; non tocca la registrazione.
        Con `stage` (default) resta modificabile per `photo_stage_s` secondi prima dell'analisi (vedi photos.py)."""
        from . import photos
        s = self.db.one("SELECT state,recorded_seconds FROM sessions WHERE id=?", (sid,))
        if not s:
            raise KeyError(sid)
        rec = self.recorders.get(sid)
        at = rec.seconds if rec else s["recorded_seconds"]
        dest = self._store_image(sid, src, data, ext)
        now = self.clock()
        wait = self.s.photo_stage_s if stage else 0.0
        iid = self.db.execute("INSERT INTO images(session_id,at_s,path,status,added_at,release_at) VALUES(?,?,?,?,?,?)",
                              (sid, at, str(dest), "staged", now, now + wait))
        if wait <= 0:
            photos.release(self.db, self.q, self.s, iid)
        return iid

    def replace_image(self, image_id: int, src: str | None = None, data: bytes | None = None, ext: str = ".png") -> None:
        """Sostituisce il file di una foto non ancora inviata (stesso id e stesso momento della lezione); il tempo riparte."""
        from . import photos
        row = self.db.one("SELECT session_id,path,status FROM images WHERE id=?", (image_id,))
        if row is None:
            raise KeyError(image_id)
        if row["status"] != "staged":
            raise photos.PhotoLocked("This photo was already sent for analysis and cannot be replaced")
        dest = self._store_image(row["session_id"], src, data, ext)
        now = self.clock()
        with self.db.tx() as conn:
            n = conn.execute("UPDATE images SET path=?, added_at=?, release_at=? WHERE id=? AND status='staged'",
                             (str(dest), now, now + self.s.photo_stage_s, image_id)).rowcount
        if n != 1:                                       # nel frattempo è stata inviata: il nuovo file non serve
            dest.unlink(missing_ok=True)
            raise photos.PhotoLocked("This photo was already sent for analysis and cannot be replaced")
        Path(row["path"]).unlink(missing_ok=True)

    def import_material(self, course_id: int, src: str, session_id: str | None = None) -> int:
        from .materials import import_material
        mid = import_material(self.db, self.root, course_id, src, session_id)
        self.db.execute("UPDATE materials SET added_at=? WHERE id=?", (self.clock(), mid))
        row = self.db.one("SELECT kind FROM materials WHERE id=?", (mid,))
        if row["kind"] == "image":     # Document Agent: le immagini passano dal modello di visione (task tracciato)
            off = self.q.accepts is not None and not self.q.accepts("document")    # Document Agent spento: il file resta salvato
            self.db.execute("UPDATE materials SET status=? WHERE id=?", ("skipped" if off else "pending", mid))
            if not off:
                self.q.enqueue("document", session_id, {"material_id": mid}, dedupe_key=f"document:{mid}",
                               max_attempts=self.s.max_attempts, source_refs=[f"doc:{mid}"])
        else:                          # PDF/PPTX: estrazione deterministica con riferimenti a pagina/slide, subito
            from .agents import split_parts
            parts = split_parts(self.db.one("SELECT text FROM materials WHERE id=?", (mid,))["text"])
            self.db.execute("UPDATE materials SET parts_json=?, status='done' WHERE id=?",
                            (json.dumps([p.model_dump() for p in parts]), mid))
        return mid

    # ---------- RECUPERO ----------
    def recover_interrupted(self) -> list[str]:
        """Avvio dell'app: sessioni rimaste 'recording/stopping' (crash, spegnimento) vengono chiuse con l'audio che c'è."""
        out = []
        for r in self.db.query("SELECT id FROM sessions WHERE state IN ('recording','stopping')"):
            sid = r["id"]
            if sid in self.recorders:
                continue
            d = self.session_dir(sid) / "audio"
            existing = {x["idx"] for x in self.db.query("SELECT idx FROM audio_chunks WHERE session_id=?", (sid,))}
            full = d / "full.wav"
            if full.exists() and full.stat().st_size > 44:
                try:
                    rechunk_from_full(full, d / "chunks", existing, lambda *a: self._on_chunk(sid, *a),
                                      self.s.segment_s, self.s.overlap_s)
                except Exception as exc:  # file danneggiato: si segnala, la lezione non si perde per questo
                    self.db.event(sid, "error", f"recupero audio parziale: {exc}")
            self.db.execute("UPDATE sessions SET state='processing', ended_at=datetime('now') WHERE id=?", (sid,))
            self.db.event(sid, "warn", "sessione interrotta: chiusa e riportata in elaborazione")
            self.q.enqueue("finalize", sid, {}, dedupe_key=f"finalize:{sid}", max_attempts=50)
            out.append(sid)
        return out

    # ---------- stato ----------
    @staticmethod
    def _phases(state: str, recording: bool, agents: dict, waiting: dict, required: int, gaps: int) -> list[dict]:
        """Indicatori di stato per l'utente, derivati dalla coda (nessun dato nuovo): più fasi possono essere attive insieme.
        Ordine = priorità (la prima è quella principale)."""
        def active(a: dict) -> bool:        # sta lavorando, o è in coda senza essere bloccato da quota/provider/retry
            return a["running"] > 0 or (a["queued"] > 0 and not a.get("wait"))
        out = []
        if waiting.get("quota"):
            out.append(("waiting_for_quota", "Waiting for provider quota"))
        if active(agents["writing"]):
            out.append(("writing", "Writing notes"))
        if active(agents["vision"]):
            out.append(("analyzing_visual", "Analyzing visual input"))
        if active(agents["transcription"]):
            out.append(("transcribing", "Transcribing"))
        if active(agents["quality"]) or state == "reviewing":
            out.append(("reviewing", "Reviewing"))
        if state in ("processing", "reviewing") and not recording and (required or gaps):
            out.append(("incomplete", "Processing incomplete sections"))
        if recording:
            out.append(("listening", "Listening"))
        return [{"id": i, "label": label} for i, label in out]

    def status(self, sid: str) -> dict:
        s = self.db.one("SELECT * FROM sessions WHERE id=?", (sid,))
        if not s:
            raise KeyError(sid)
        chunks = {r["status"]: r["n"] for r in self.db.query(
            "SELECT status,COUNT(*) n FROM audio_chunks WHERE session_id=? GROUP BY status", (sid,))}
        rec = self.recorders.get(sid)
        tasks = self.q.stats(sid)
        def agent(kinds):  # stato leggibile di un agente a partire dalla coda
            pend = sum(tasks.get(k, {}).get("pending", 0) for k in kinds)
            run = sum(tasks.get(k, {}).get("running", 0) for k in kinds)
            fail = sum(tasks.get(k, {}).get("failed", 0) for k in kinds)
            err = self.db.one("SELECT last_error FROM tasks WHERE session_id=? AND kind IN (%s) AND last_error IS NOT NULL"
                              " AND state IN ('pending','failed') ORDER BY updated_at DESC LIMIT 1" % ",".join("?" * len(kinds)),
                              (sid, *kinds))
            reasons = self.db.query("SELECT wait_reason, COUNT(*) n FROM tasks WHERE session_id=? AND state='pending' AND"
                                    " wait_reason IS NOT NULL AND kind IN (%s) GROUP BY wait_reason" % ",".join("?" * len(kinds)),
                                    (sid, *kinds))
            by = {r["wait_reason"]: r["n"] for r in reasons}
            wait = ("waiting_for_quota" if by.get("quota") else "waiting_for_provider" if by.get("provider")
                    else "retrying" if by.get("retry") else None)
            return {"state": "working" if run else "waiting" if pend else "failed" if fail else "idle",
                    "queued": pend, "running": run, "failed": fail, "last_error": err["last_error"] if err else None,
                    "wait": wait, "wait_label": STATUS_LABEL[wait] if wait else None}
        agents = {"recording": {"state": "recording" if rec else "stopped", "queued": 0, "running": 1 if rec else 0,
                                "failed": 0, "last_error": rec.error if rec else None},
                  "transcription": agent(["stt"]), "writing": agent(["notes", "correction"]),
                  "vision": agent(["vision", "document"]), "quality": agent(["quality"])}
        required = self.db.one("SELECT COUNT(*) n FROM tasks WHERE session_id=? AND state IN ('pending','running') AND kind IN"
                               " ('stt','notes','vision','document')", (sid,))["n"]
        review = self.db.one("SELECT COUNT(*) n FROM tasks WHERE session_id=? AND state IN ('pending','running') AND kind IN"
                             " ('quality','correction')", (sid,))["n"]
        gaps = self.db.one("SELECT COUNT(*) n FROM audio_chunks WHERE session_id=? AND status='failed'", (sid,))["n"]
        waiting = self.q.waiting(sid)
        wait_label = (STATUS_LABEL["waiting_for_quota"] if waiting.get("quota")
                      else STATUS_LABEL["waiting_for_provider"] if waiting.get("provider") else None)
        phases = self._phases(s["state"], rec is not None, agents, waiting, required, gaps)
        return {"id": sid, "agents": agents, "state": s["state"], "title": s["title"], "topic": s["topic"],
                "phases": phases, "phase": phases[0]["label"] if phases else None,
                "completeness": {"required_pending": required, "review_pending": review, "untranscribed_chunks": gaps,
                                 "fully_complete": s["state"] == "completed" and not required and not gaps},
                "waiting": waiting, "wait_label": wait_label,
                "recorded_seconds": rec.seconds if rec else s["recorded_seconds"],
                "recording_error": rec.error if rec else None, "chunks": chunks, "tasks": self.q.stats(sid),
                "notes_version": s["notes_version"], "language": s["language"], "data_mode": s["data_mode"],
                "mock_used": bool(self.db.one("SELECT 1 FROM provider_calls WHERE session_id=? AND is_mock=1", (sid,)))}
