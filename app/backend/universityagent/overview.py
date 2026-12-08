"""Dati di sola lettura per la schermata Home, Attività e Note: tutto viene da righe già salvate (nessun evento inventato)."""
from __future__ import annotations

import re
from pathlib import Path

_EPOCH = "CAST(strftime('%s', {c}) AS REAL)"
KIND_TITLE = {"course_created": "Course created", "lesson_started": "Lesson started", "recording_completed": "Recording completed",
              "material_imported": "Document imported", "notes_updated": "Notes updated by the Writing Agent",
              "photo_processed": "Photograph processed", "review_completed": "Quality review completed",
              "notes_edited": "Notes edited by you", "assistant_answered": "Assistant answered a question"}


def activity(db, limit: int = 40) -> list[dict]:
    ev: list[dict] = []

    def add(ts, kind, title, detail="", course="", sid=None, cid=None):
        if ts:
            ev.append({"ts": float(ts), "kind": kind, "title": title, "detail": detail, "course": course or "", "session_id": sid, "course_id": cid})

    for r in db.query(f"SELECT id,name,{_EPOCH.format(c='created_at')} ts FROM courses ORDER BY id DESC LIMIT 20"):
        add(r["ts"], "course_created", KIND_TITLE["course_created"], r["name"], r["name"], None, r["id"])
    for r in db.query(f"SELECT s.id,s.title,s.state,s.course_id,c.name course,{_EPOCH.format(c='s.started_at')} st,{_EPOCH.format(c='s.ended_at')} en"
                      " FROM sessions s LEFT JOIN courses c ON c.id=s.course_id ORDER BY s.started_at DESC LIMIT 30"):
        add(r["st"], "lesson_started", KIND_TITLE["lesson_started"], r["title"] or "Untitled lesson", r["course"], r["id"], r["course_id"])
        if r["state"] != "recording":
            add(r["en"], "recording_completed", KIND_TITLE["recording_completed"], r["title"] or "Untitled lesson", r["course"], r["id"], r["course_id"])
    for r in db.query("SELECT m.id,m.name,m.kind,m.added_at,m.course_id,c.name course FROM materials m LEFT JOIN courses c ON c.id=m.course_id"
                      " WHERE m.added_at IS NOT NULL ORDER BY m.added_at DESC LIMIT 20"):
        add(r["added_at"], "material_imported", KIND_TITLE["material_imported"], r["name"], r["course"], None, r["course_id"])
    for r in db.query("SELECT t.kind,t.finished_at,t.session_id,s.title,s.course_id,c.name course FROM tasks t LEFT JOIN sessions s ON s.id=t.session_id"
                      " LEFT JOIN courses c ON c.id=s.course_id WHERE t.state='done' AND t.finished_at IS NOT NULL AND"
                      " t.kind IN ('notes','correction','vision','quality','chat') ORDER BY t.finished_at DESC LIMIT 40"):
        kind = {"notes": "notes_updated", "correction": "notes_updated", "vision": "photo_processed", "quality": "review_completed",
                "chat": "assistant_answered"}[r["kind"]]
        add(r["finished_at"], kind, KIND_TITLE[kind], r["title"] or "Untitled lesson", r["course"], r["session_id"], r["course_id"])
    for r in db.query(f"SELECT n.session_id,COUNT(*) n,{_EPOCH.format(c='MAX(n.at)')} ts,s.title,s.course_id,c.name course FROM notes_log n"
                      " JOIN sessions s ON s.id=n.session_id LEFT JOIN courses c ON c.id=s.course_id WHERE n.by='user' GROUP BY n.session_id"):
        add(r["ts"], "notes_edited", KIND_TITLE["notes_edited"], f"{r['title'] or 'Untitled lesson'} · {r['n']} {'edit' if r['n'] == 1 else 'edits'}",
            r["course"], r["session_id"], r["course_id"])
    ev.sort(key=lambda e: e["ts"], reverse=True)
    return ev[:limit]


def overview(db, recording_sid: str | None) -> dict:
    one = lambda sql, a=(): db.one(sql, a)
    counts = {
        "courses": one("SELECT COUNT(*) n FROM courses")["n"],
        "lessons": one("SELECT COUNT(*) n FROM sessions")["n"],
        "completed": one("SELECT COUNT(*) n FROM sessions WHERE state='completed'")["n"],
        "materials": one("SELECT COUNT(*) n FROM materials")["n"],
        "notes": one("SELECT COUNT(DISTINCT session_id) n FROM notes_blocks")["n"],
    }
    q = {r["state"]: r["n"] for r in db.query("SELECT state,COUNT(*) n FROM tasks WHERE state IN ('pending','running','failed') GROUP BY state")}
    waiting = one("SELECT COUNT(*) n FROM tasks WHERE state='pending' AND wait_reason IN ('quota','provider')")["n"]
    last = one("SELECT MAX(updated_at) t FROM notes_blocks")["t"]
    recent = [dict(r) for r in db.query(
        "SELECT s.id,s.title,s.state,s.started_at,s.recorded_seconds,s.course_id,c.name course,"
        "(SELECT COUNT(*) FROM notes_blocks b WHERE b.session_id=s.id) blocks,"
        "(SELECT MAX(b.updated_at) FROM notes_blocks b WHERE b.session_id=s.id) notes_updated"
        " FROM sessions s LEFT JOIN courses c ON c.id=s.course_id ORDER BY s.started_at DESC LIMIT 6")]
    return {"counts": counts, "queue": {"pending": q.get("pending", 0), "running": q.get("running", 0), "failed": q.get("failed", 0),
                                          "waiting": waiting},
            "last_notes_update": last, "recording_session": recording_sid, "recent_lessons": recent, "activity": activity(db, 30)}


def _plain(md: str, n: int = 220) -> str:
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)|\[[^\]]*\]\([^)]*\)|[#>*_`|]|\$+", " ", md or "")
    return re.sub(r"\s+", " ", s).strip()[:n]


def notes_library(db, lessons) -> list[dict]:
    out = []
    rows = db.query(
        "SELECT s.id,s.title,s.state,s.started_at,s.recorded_seconds,s.course_id,s.notes_version,c.name course,"
        "(SELECT COUNT(*) FROM notes_blocks b WHERE b.session_id=s.id) blocks,"
        "(SELECT COUNT(*) FROM notes_blocks b WHERE b.session_id=s.id AND b.elements_json IS NOT NULL) rich,"
        "(SELECT COUNT(*) FROM notes_blocks b WHERE b.session_id=s.id AND (b.locked=1 OR b.origin='user')) edited,"
        "(SELECT MAX(b.updated_at) FROM notes_blocks b WHERE b.session_id=s.id) updated_at"
        " FROM sessions s LEFT JOIN courses c ON c.id=s.course_id WHERE blocks>0 ORDER BY updated_at DESC")
    for r in rows:
        d = dict(r)
        bl = db.query("SELECT heading,markdown FROM notes_blocks WHERE session_id=? ORDER BY position, rowid", (r["id"],))
        d["headings"] = [b["heading"] for b in bl][:4]
        d["preview"] = _plain(bl[0]["markdown"]) if bl else ""
        f = Path(lessons.session_dir(r["id"])) / "notes.md"
        d["exported_at"] = f.stat().st_mtime if f.exists() else None
        out.append(d)
    return out
