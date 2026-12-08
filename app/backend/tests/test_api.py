"""API con TestClient e provider FINTI."""
import time

from fastapi.testclient import TestClient

from helpers import make_app, mock_only_cfg, tone
from universityagent.api import create_app
from universityagent.recorder import FileSource


def test_api_lesson_flow_with_mocks(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    wav = tone(tmp_path / "l.wav", 100)
    api = create_app(app, run_worker=False, source_factory=lambda: FileSource(str(wav)))
    with TestClient(api) as c:
        assert c.get("/health").json()["data_mode"] == "synthetic"
        pv = c.get("/providers").json()["providers"]
        assert any(p["provider"] == "mock" and p["usable"] for p in pv)
        cid = c.post("/courses", json={"name": "Logic"}).json()["id"]
        sid = c.post("/sessions", json={"course_id": cid, "title": "Lecture 1"}).json()["id"]
        app.lessons.wait_recorder(sid)
        assert c.post(f"/sessions/{sid}/stop").json()["state"] == "processing"
        while app.orchestrator.run_once():
            pass
        st = c.get(f"/sessions/{sid}").json()
        assert st["state"] == "completed" and st["mock_used"] is True
        blocks = c.get(f"/sessions/{sid}/notes").json()["blocks"]
        assert blocks
        assert c.put(f"/sessions/{sid}/blocks/{blocks[0]['id']}", json={"markdown": "mine"}).json() == {"ok": True}
        assert "mine" in c.get(f"/sessions/{sid}/export").text
        assert c.get("/sessions/nope").status_code == 404
