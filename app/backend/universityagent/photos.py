"""Foto durante la lezione: parcheggio (staging) prima dell'elaborazione, stato per foto, rimozione e sostituzione.

Una foto aggiunta resta 'staged' per `photo_stage_s` secondi (default 10): in quel tempo l'utente può vederne l'anteprima,
toglierla o sostituirla, oppure premere "Analyze now". Poi passa a 'pending' (task `vision` in coda) e non è più modificabile.
Alla fine della lezione tutte le foto ancora 'staged' vengono inviate subito. Nessuna chiamata a provider qui: questo
modulo muove solo righe del database e accoda task; l'elaborazione la fa il Vision Agent tramite l'orchestratore.

Stato per foto (campo `phase`, derivato da `images.status` e dal task `vision:img:<id>`):
staged · queued · reading · waiting_for_quota · waiting_for_provider · retrying · done · failed
Un task in attesa di quota resta in coda (non si perde): riparte da solo quando la quota torna disponibile.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .taskqueue import display_status

PHASE_LABEL = {"staged": "Ready to analyze", "skipped": "Not read (Vision agent is off)", "queued": "Queued", "reading": "Reading", "waiting_for_quota": "Waiting for provider quota",
               "waiting_for_provider": "Waiting for provider", "retrying": "Retrying", "done": "Read", "failed": "Failed"}


class PhotoLocked(Exception):
    """La foto è già stata inviata all'analisi: non si può più togliere o sostituire."""


def release(db, queue, settings, image_id: int) -> bool:
    """staged -> pending + task di visione. Idempotente: False se la foto non era più 'staged'."""
    off = queue.accepts is not None and not queue.accepts("vision")      # Vision Agent spento: la foto resta salvata, non analizzata
    with db.tx() as conn:
        n = conn.execute("UPDATE images SET status=?, release_at=NULL WHERE id=? AND status='staged'",
                         ("skipped" if off else "pending", image_id)).rowcount
        row = conn.execute("SELECT session_id FROM images WHERE id=?", (image_id,)).fetchone()
    if n != 1 or row is None:
        return False
    if off:
        return True
    queue.enqueue("vision", row["session_id"], {"image_id": image_id}, dedupe_key=f"vision:img:{image_id}",
                  max_attempts=settings.max_attempts, source_refs=[f"img:{image_id}"])
    return True


def release_due(db, queue, settings, now: float, session_id: str | None = None, force: bool = False) -> int:
    """Invia le foto il cui tempo è scaduto; `force` (stop lezione) o una sessione non più in registrazione le invia tutte."""
    sql = ("SELECT i.id FROM images i JOIN sessions s ON s.id=i.session_id WHERE i.status='staged'"
           " AND (? OR s.state!='recording' OR i.release_at IS NULL OR i.release_at<=?)")
    args: list = [int(force), now]
    if session_id:
        sql, args = sql + " AND i.session_id=?", args + [session_id]
    return sum(release(db, queue, settings, r["id"]) for r in db.query(sql + " ORDER BY i.id", tuple(args)))


def remove(db, image_id: int) -> None:
    """Toglie una foto non ancora inviata (riga e file). Dopo l'invio: PhotoLocked."""
    row = db.one("SELECT path FROM images WHERE id=?", (image_id,))
    if row is None:
        raise KeyError(image_id)
    with db.tx() as conn:
        if conn.execute("DELETE FROM images WHERE id=? AND status IN ('staged','skipped')", (image_id,)).rowcount != 1:
            raise PhotoLocked("This photo was already sent for analysis and cannot be removed")
    Path(row["path"]).unlink(missing_ok=True)


def phase_of(img: dict, task: dict | None) -> tuple[str, str]:
    """(phase, errore leggibile) di una foto."""
    if img["status"] == "staged":
        return "staged", ""
    if img["status"] == "done":
        return "done", ""
    if img["status"] == "skipped":
        return "skipped", "The Vision agent is turned off, so this photo is stored but not read."
    if task is None:
        return "queued", ""
    shown = display_status(task["state"], task["wait_reason"])
    err = task["last_error"] or ""
    return {"completed": "done", "failed": "failed", "running": "reading", "waiting_for_quota": "waiting_for_quota",
            "waiting_for_provider": "waiting_for_provider", "retrying": "retrying", "cancelled": "failed"}.get(shown, "queued"), err


def describe(db, session_id: str, now: float) -> list[dict]:
    """Elenco foto per l'interfaccia: nessun percorso, stato per foto, formule e dubbi già letti."""
    tasks = {r["dedupe_key"]: dict(r) for r in db.query(
        "SELECT dedupe_key,state,wait_reason,last_error FROM tasks WHERE session_id=? AND kind='vision' AND dedupe_key LIKE 'vision:img:%'"
        " ORDER BY id", (session_id,))}
    blocks = [dict(b) for b in db.query("SELECT id,heading,markdown,sources_json FROM notes_blocks WHERE session_id=? ORDER BY position", (session_id,))]
    out = []
    for r in db.query("SELECT * FROM images WHERE session_id=? ORDER BY at_s,id", (session_id,)):
        d = dict(r)
        ref = re.compile(rf"(?<![\w:])img:{d['id']}(?!\d)")
        d["notes"] = [{"id": b["id"], "heading": b["heading"]} for b in blocks if ref.search(b["sources_json"] or "") or ref.search(b["markdown"])]
        stem = Path(d["path"]).stem
        d["name"] = (stem.split("__", 1)[1] if "__" in stem else "Pasted image") + Path(d["path"]).suffix.lower()
        phase, err = phase_of(d, tasks.get(f"vision:img:{d['id']}"))
        d["phase"], d["phase_label"], d["error"] = phase, PHASE_LABEL[phase], err[:300]
        d["latex"] = json.loads(d.pop("latex_json") or "[]")
        d["uncertain"] = json.loads(d["uncertain_json"] or "[]")
        d["release_in_s"] = max(0.0, round(d["release_at"] - now, 1)) if d["status"] == "staged" and d.get("release_at") else None
        d["path"] = None
        out.append(d)
    return out
