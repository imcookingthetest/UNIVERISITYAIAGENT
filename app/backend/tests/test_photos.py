"""Fase 2, fase 4: foto durante la lezione (parcheggio, anteprima, rimozione/sostituzione prima dell'elaborazione,
stato per foto, attesa di quota). Provider FINTI, rete chiusa: nessuna analisi reale di immagini."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from helpers import make_app, mock_only_cfg, tone
from universityagent import photos
from universityagent.api import create_app
from universityagent.config import Settings
from universityagent.providers.mock import MockChat, default_notes_handler
from universityagent.recorder import FileSource


def png(path, color="white"):
    Image.new("RGB", (64, 40), color).save(path)
    return str(path)


VISION = json.dumps({"description": "Whiteboard", "text": "F=ma", "latex": ["F=ma"], "diagram": "", "uncertain": ["corner unreadable"]})


def _app(tmp_path, stage_s=10.0):
    app, clock = make_app(tmp_path / "app", cfg=mock_only_cfg(),
                          chat=MockChat(lambda m: VISION if m[0]["content"].startswith("You analyse") else default_notes_handler(m)),
                          settings=Settings(allow_mock=True, photo_stage_s=stage_s))
    cid = app.lessons.create_course("Physics")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state,recorded_seconds) VALUES('S',?,'t','recording',250)", (cid,))
    return app, clock


def _vision_tasks(app):
    return app.db.query("SELECT * FROM tasks WHERE kind='vision'")


def test_photo_is_staged_not_sent_and_keeps_the_lesson_time(tmp_path):
    app, clock = _app(tmp_path)
    iid = app.lessons.add_image("S", png(tmp_path / "a.png"))
    row = app.db.one("SELECT * FROM images WHERE id=?", (iid,))
    assert row["status"] == "staged" and row["at_s"] == 250 and Path(row["path"]).exists()
    assert row["release_at"] == pytest.approx(row["added_at"] + 10.0)
    assert _vision_tasks(app) == []                                                          # nessun invio ad un modello
    (p,) = photos.describe(app.db, "S", clock())
    assert p["phase"] == "staged" and p["phase_label"] == "Ready to analyze" and p["release_in_s"] == 10.0 and p["path"] is None


def test_remove_before_processing_deletes_row_and_file_but_not_after(tmp_path):
    app, _ = _app(tmp_path)
    a = app.lessons.add_image("S", png(tmp_path / "a.png"))
    b = app.lessons.add_image("S", png(tmp_path / "b.png", "black"))
    path_a = app.db.one("SELECT path FROM images WHERE id=?", (a,))["path"]
    photos.remove(app.db, a)
    assert app.db.one("SELECT 1 FROM images WHERE id=?", (a,)) is None and not Path(path_a).exists()
    assert photos.release(app.db, app.queue, app.settings, b)                                # b parte
    with pytest.raises(photos.PhotoLocked):
        photos.remove(app.db, b)
    assert app.db.one("SELECT 1 FROM images WHERE id=?", (b,)) is not None
    with pytest.raises(KeyError):
        photos.remove(app.db, 9999)


def test_replace_swaps_the_file_keeps_id_and_time_and_restarts_the_wait(tmp_path):
    app, clock = _app(tmp_path)
    iid = app.lessons.add_image("S", png(tmp_path / "a.png"))
    old = app.db.one("SELECT path,release_at FROM images WHERE id=?", (iid,))
    clock.t += 6
    app.lessons.replace_image(iid, png(tmp_path / "b.png", "black"))
    new = app.db.one("SELECT path,release_at,at_s,status FROM images WHERE id=?", (iid,))
    assert new["path"] != old["path"] and Path(new["path"]).exists() and not Path(old["path"]).exists()
    assert new["release_at"] == pytest.approx(old["release_at"] + 6) and new["at_s"] == 250 and new["status"] == "staged"
    assert Image.open(new["path"]).getpixel((0, 0)) == (0, 0, 0)
    with pytest.raises(Exception):                                                            # non è un'immagine: nulla cambia
        app.lessons.replace_image(iid, data=b"not an image", ext=".png")
    assert app.db.one("SELECT path FROM images WHERE id=?", (iid,))["path"] == new["path"]
    assert len(list(Path(new["path"]).parent.iterdir())) == 1                                # nessun file orfano
    photos.release(app.db, app.queue, app.settings, iid)
    with pytest.raises(photos.PhotoLocked):
        app.lessons.replace_image(iid, png(tmp_path / "c.png"))


def test_tick_sends_photos_after_the_wait_and_analyze_now_sends_at_once(tmp_path):
    app, clock = _app(tmp_path)
    a = app.lessons.add_image("S", png(tmp_path / "a.png"))
    b = app.lessons.add_image("S", png(tmp_path / "b.png"))
    app.orchestrator.tick()
    assert _vision_tasks(app) == []                                                          # troppo presto
    assert photos.release(app.db, app.queue, app.settings, a) and not photos.release(app.db, app.queue, app.settings, a)  # idempotente
    clock.t += 11
    app.orchestrator.tick()
    assert sorted(json.loads(t["payload"])["image_id"] for t in _vision_tasks(app)) == [a, b]
    assert {r["status"] for r in app.db.query("SELECT status FROM images")} == {"pending"}


def test_stop_sends_staged_photos_immediately_and_they_are_read_and_cited(tmp_path):
    app, clock = _app(tmp_path)
    app.db.execute("DELETE FROM sessions WHERE id='S'")
    wav = tone(tmp_path / "l.wav", 60)
    sid = app.lessons.start_lesson(app.lessons.create_course("Physics"), "L", FileSource(str(wav)))
    app.lessons.wait_recorder(sid)
    ids = [app.lessons.add_image(sid, png(tmp_path / f"{i}.png")) for i in range(3)]           # più foto
    app.lessons.stop_lesson(sid)
    assert len(_vision_tasks(app)) == 3
    for _ in range(40):
        while app.orchestrator.run_once():
            pass
        clock.t += 500
    rows = photos.describe(app.db, sid, clock())
    assert [r["phase"] for r in rows] == ["done"] * 3 and rows[0]["latex"] == ["F=ma"] and rows[0]["uncertain"] == ["corner unreadable"]
    assert "Whiteboard" in rows[0]["description"] and rows[0]["is_mock"] == 1 and ids == [r["id"] for r in rows]
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"


def test_a_closed_session_releases_its_staged_photos_on_the_next_tick(tmp_path):
    app, _ = _app(tmp_path)
    app.lessons.add_image("S", png(tmp_path / "a.png"))
    app.db.execute("UPDATE sessions SET state='processing' WHERE id='S'")                    # es. l'app si è chiusa a metà
    app.orchestrator.tick()
    assert len(_vision_tasks(app)) == 1


def test_photo_waiting_for_quota_stays_queued_with_its_status_and_is_read_later(tmp_path):
    app, clock = _app(tmp_path, stage_s=0.0)                                                 # 0: invio immediato
    iid = app.lessons.add_image("S", png(tmp_path / "a.png"))
    t = app.queue.claim()
    app.queue.defer(t["id"], 600, "Waiting for provider quota: Cloudflare ceiling reached", "quota", t["attempts"])
    (p,) = photos.describe(app.db, "S", clock())
    assert p["phase"] == "waiting_for_quota" and "quota" in p["error"]
    assert "Waiting for provider quota" in [x["label"] for x in app.lessons.status("S")["phases"]]
    app.orchestrator.tick()
    assert len(_vision_tasks(app)) == 1                                                      # nessun doppione, nessuna perdita
    clock.t += 700                                                                           # la quota torna
    while app.orchestrator.run_once():
        pass
    (p,) = photos.describe(app.db, "S", clock())
    assert p["phase"] == "done" and p["id"] == iid and p["error"] == ""


def test_failed_photo_shows_its_error_and_can_be_retried_through_the_api(tmp_path):
    app, clock = _app(tmp_path, stage_s=0.0)
    iid = app.lessons.add_image("S", png(tmp_path / "a.png"))
    t = app.queue.claim()
    app.db.execute("UPDATE tasks SET state='failed', last_error='Provider refused the image' WHERE id=?", (t["id"],))
    (p,) = photos.describe(app.db, "S", clock())
    assert p["phase"] == "failed" and p["error"] == "Provider refused the image"
    api = create_app(app, run_worker=False, source_factory=lambda: None, token="t")
    with TestClient(api) as c:
        h = {"x-ua-token": "t"}
        assert c.post(f"/images/{iid}/retry", headers=h).json() == {"retried": iid}
        assert c.post(f"/images/{iid}/retry", headers=h).status_code == 409                  # non c'è più nulla da riprovare
    assert photos.describe(app.db, "S", clock())[0]["phase"] == "queued"


def test_photo_endpoints_preview_replace_remove_analyze_and_locking(tmp_path):
    app, clock = _app(tmp_path)
    api = create_app(app, run_worker=False, source_factory=lambda: None, token="t")
    with TestClient(api) as c:
        h = {"x-ua-token": "t"}
        a = c.post("/sessions/S/images", json={"path": png(tmp_path / "a.png")}, headers=h).json()["id"]
        b = c.post("/sessions/S/images", json={"path": png(tmp_path / "b.png")}, headers=h).json()["id"]
        rows = c.get("/sessions/S/images", headers=h).json()
        assert [r["phase"] for r in rows] == ["staged", "staged"] and all(r["path"] is None for r in rows)
        assert c.get(f"/images/{a}/file", headers=h).status_code == 200                       # anteprima
        assert c.put(f"/images/{a}", json={"path": png(tmp_path / "a2.png", "black")}, headers=h).json() == {"id": a}
        assert c.put(f"/images/{a}", json={"path": str(tmp_path / "x.txt")}, headers=h).status_code in (404, 415)
        assert c.delete(f"/images/{b}", headers=h).json() == {"removed": b}
        assert c.get(f"/images/{b}/file", headers=h).status_code == 404
        assert c.post(f"/images/{a}/analyze", headers=h).json() == {"sent": True}
        assert c.post(f"/images/{a}/analyze", headers=h).json() == {"sent": False}            # già inviata
        assert c.delete(f"/images/{a}", headers=h).status_code == 409                         # troppo tardi
        assert c.put(f"/images/{a}", json={"path": png(tmp_path / "a3.png")}, headers=h).status_code == 409
        assert c.delete("/images/9999", headers=h).status_code == 404
        assert c.post("/images/9999/analyze", headers=h).status_code == 404
        assert c.get("/sessions/S/images", headers=h).json()[0]["phase"] == "queued"
        assert c.post("/sessions/S/images", json={}, headers=h).status_code == 400
