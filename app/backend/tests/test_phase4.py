"""Fase 4 (interfaccia): chat di lezione, panoramica, attività, libreria appunti. Provider FINTI, rete chiusa."""
import json

from fastapi.testclient import TestClient
from PIL import Image

from helpers import make_app, mock_only_cfg
from universityagent.api import create_app
from universityagent.config import Settings
from universityagent.providers.mock import MockChat, default_handler

VISION = json.dumps({"description": "Whiteboard with F=ma", "text": "F=ma", "latex": ["F=ma"], "diagram": "", "uncertain": []})
SEEN: list[list[dict]] = []


def handler(messages):
    SEEN.append(messages)
    return VISION if messages[0]["content"].startswith("You analyse") else default_handler(messages)


def _app(tmp_path):
    SEEN.clear()
    app, clock = make_app(tmp_path / "app", cfg=mock_only_cfg(), chat=MockChat(handler), settings=Settings(allow_mock=True, photo_stage_s=10.0))
    cid = app.lessons.create_course("Physics")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state,recorded_seconds,started_at,topic,rolling_summary) VALUES('S',?,'Mechanics','recording',250,datetime('now'),"
                   "'Newton','Force and mass')", (cid,))
    app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('S',0,10,20,'Force equals mass times acceleration.')")
    api = create_app(app, run_worker=False, source_factory=lambda: None, token="t")
    app.clock_for_test = clock
    return app, api, {"x-ua-token": "t"}, cid


def test_chat_message_is_stored_queued_then_answered_by_the_orchestrator(tmp_path):
    app, api, h, _ = _app(tmp_path)
    with TestClient(api) as c:
        sent = c.post("/sessions/S/chat", json={"text": "What is F?"}, headers=h).json()
        (m,) = c.get("/sessions/S/chat", headers=h).json()["messages"]
        assert m["role"] == "user" and m["status"] == "queued" and m["task_id"] == sent["task_id"]
        app.orchestrator.drain()
        msgs = c.get("/sessions/S/chat", headers=h).json()["messages"]
        assert [x["role"] for x in msgs] == ["user", "assistant"]
        assert msgs[0]["status"] == "answered" and msgs[1]["is_mock"] == 1 and msgs[1]["text"].startswith("[MOCK]")
        ctx = [m for m in SEEN if m[0]["content"].startswith("You are the lesson assistant")][-1][0]["content"]
        assert "Force equals mass times acceleration" in ctx and "Force and mass" in ctx       # contesto della lezione, non inventato


def test_chat_waits_visibly_when_no_provider_and_never_loses_the_message(tmp_path):
    app, api, h, _ = _app(tmp_path)
    app.gateway.cfg["profiles"] = {}
    with TestClient(api) as c:
        c.post("/sessions/S/chat", json={"text": "Explain it"}, headers=h)
        app.db.execute("UPDATE tasks SET state='failed', last_error='HTTP 503 down' WHERE kind='chat'")
        (m,) = c.get("/sessions/S/chat", headers=h).json()["messages"]
        assert m["status"] == "failed" and "503" in m["error"]
        tid = app.db.one("SELECT id FROM tasks WHERE kind='chat'")["id"]
        assert c.post(f"/tasks/{tid}/retry", headers=h).json() == {"queued": True}              # recuperabile
        assert c.get("/sessions/S/chat", headers=h).json()["messages"][0]["status"] == "queued"


def test_chat_attachment_uses_the_photo_pipeline_and_the_answer_waits_for_it(tmp_path):
    app, api, h, _ = _app(tmp_path)
    p = tmp_path / "w.png"
    Image.new("RGB", (40, 30), "white").save(p)
    with TestClient(api) as c:
        iid = c.post("/sessions/S/images", json={"path": str(p)}, headers=h).json()["id"]       # stesso endpoint del pannello Foto
        assert app.db.one("SELECT status FROM images WHERE id=?", (iid,))["status"] == "staged"
        c.post("/sessions/S/chat", json={"text": "What does the board say?", "image_ids": [iid]}, headers=h)
        assert app.db.one("SELECT status FROM images WHERE id=?", (iid,))["status"] == "pending"   # inviato = parte la lettura
        app.orchestrator.drain()                                                                  # la chat aspetta la lettura della foto
        assert c.get("/sessions/S/chat", headers=h).json()["messages"][-1]["status"] == "waiting"
        app.clock_for_test.t += 5
        app.orchestrator.drain()
        msgs = c.get("/sessions/S/chat", headers=h).json()["messages"]
        assert msgs[-1]["role"] == "assistant"
        ctx = [m for m in SEEN if m[0]["content"].startswith("You are the lesson assistant")][-1][0]["content"]
        assert f"[img:{iid}]" in ctx and "Whiteboard with F=ma" in ctx
        assert c.post("/sessions/S/chat", json={"text": "x", "image_ids": [999]}, headers=h).status_code == 400   # foto di un'altra lezione


def test_chat_validation_and_clear(tmp_path):
    app, api, h, _ = _app(tmp_path)
    with TestClient(api) as c:
        assert c.post("/sessions/S/chat", json={"text": "   "}, headers=h).status_code == 400
        assert c.post("/sessions/S/chat", json={"text": "x" * 5000}, headers=h).status_code == 400
        assert c.post("/sessions/nope/chat", json={"text": "hi"}, headers=h).status_code == 404
        c.post("/sessions/S/chat", json={"text": "hello"}, headers=h)
        assert c.delete("/sessions/S/chat", headers=h).json() == {"cleared": 1}
        app.orchestrator.drain()
        assert c.get("/sessions/S/chat", headers=h).json()["messages"] == []                      # nessuna risposta orfana


def test_overview_activity_and_notes_library_report_only_real_rows(tmp_path):
    app, api, h, cid = _app(tmp_path)
    with TestClient(api) as c:
        empty = TestClient(create_app(make_app(tmp_path / "e", cfg=mock_only_cfg())[0], run_worker=False, token="t"))
        o0 = empty.get("/overview", headers=h).json()
        assert o0["counts"]["courses"] == 0 and o0["activity"] == [] and o0["recent_lessons"] == []
        app.notes.apply_ops("S", [{"op": "add", "heading": "Newton", "markdown": "Force **F** equals ma."}], base_version=0)
        o = c.get("/overview", headers=h).json()
        assert o["counts"]["courses"] == 1 and o["counts"]["lessons"] == 1 and o["recording_session"] is None     # l'avvio chiude la sessione senza registratore
        assert o["recent_lessons"][0]["blocks"] == 1 and o["last_notes_update"]
        assert any(a["kind"] == "lesson_started" for a in o["activity"]) and any(a["kind"] == "course_created" for a in o["activity"])
        (n,) = c.get("/notes-library", headers=h).json()
        assert n["id"] == "S" and n["blocks"] == 1 and n["headings"] == ["Newton"] and "Force" in n["preview"] and n["exported_at"] is None
        c.post("/sessions/S/export-file", headers=h)
        assert c.get("/notes-library", headers=h).json()[0]["exported_at"]
        course = [x for x in c.get("/courses", headers=h).json() if x["id"] == cid][0]
        assert course["last_notes"] and "last_lesson" in course


def test_material_import_is_timestamped_for_the_activity_feed(tmp_path):
    app, api, h, cid = _app(tmp_path)
    f = tmp_path / "n.txt"
    f.write_text("x")
    with TestClient(api) as c:
        c.post(f"/courses/{cid}/materials", json={"path": str(Image.new('RGB', (4, 4)).save(tmp_path / 'm.png') or tmp_path / 'm.png')}, headers=h)
        kinds = [a["kind"] for a in c.get("/activity", headers=h).json()]
        assert "material_imported" in kinds


