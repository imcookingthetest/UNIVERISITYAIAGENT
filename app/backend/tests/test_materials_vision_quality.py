"""Materiali, immagini, Vision e Quality con provider FINTI (mock) e file sintetici creati qui."""
import json
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation

from helpers import REFERENCE, Clock, add_session, make_app, mock_only_cfg, tone
from universityagent.api import create_app
from universityagent.materials import UnsupportedFile, extract_pdf
from universityagent.providers.mock import MockChat, MockStt, default_notes_handler
from universityagent.recorder import FileSource

PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
       b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 100]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
       b"4 0 obj<</Length 54>>stream\nBT /F1 14 Tf 10 50 Td (Entropy never decreases) Tj ET\nendstream endobj\n"
       b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R/Size 6>>\n%%EOF\n")

captured: list[str] = []


def handler(messages):
    system = messages[0]["content"]
    if system.startswith("You analyse"):
        return json.dumps({"description": "Whiteboard with the heat equation", "text": "u_t = k u_xx",
                           "latex": ["u_t = k u_{xx}"], "diagram": "", "uncertain": ["bottom-right corner unreadable"]})
    if system.startswith("You review the completeness"):          # passo di completezza: il finding deve citare il passaggio
        m = re.search(r"\[\d\d:\d\d\] (.+)", messages[-1]["content"])
        quote = " ".join(m.group(1).split()[:6]) if m else ""
        return json.dumps({"findings": [{"block_id": None, "kind": "missing", "severity": "high",
                                         "detail": "The proof of the lemma is absent.", "evidence": quote}]})
    if system.startswith("You review"):
        return json.dumps({"findings": []})
    captured.append(messages[-1]["content"])
    return default_notes_handler(messages)


def png(path):
    Image.new("RGB", (320, 200), "white").save(path)
    return str(path)


def finish(app, clock):
    for _ in range(80):
        while app.orchestrator.run_once():
            pass
        clock.t += 500


def test_pptx_pdf_extraction_and_originals_kept(tmp_path):
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Second law"
    s.placeholders[1].text = "Entropy of an isolated system"
    s.notes_slide.notes_text_frame.text = "mention Carnot"
    prs.save(tmp_path / "slides.pptx")
    (tmp_path / "doc.pdf").write_bytes(PDF)
    (tmp_path / "x.docx").write_bytes(b"x")
    app, _ = make_app(tmp_path / "app", cfg=mock_only_cfg())
    cid = app.lessons.create_course("Thermo")
    m1 = app.lessons.import_material(cid, str(tmp_path / "slides.pptx"))
    m2 = app.lessons.import_material(cid, str(tmp_path / "doc.pdf"))
    t1 = app.db.one("SELECT * FROM materials WHERE id=?", (m1,))
    t2 = app.db.one("SELECT * FROM materials WHERE id=?", (m2,))
    assert "[slide 1]" in t1["text"] and "Entropy of an isolated system" in t1["text"] and "Carnot" in t1["text"]
    assert "Entropy never decreases" in t2["text"] and t2["pages"] == 1
    assert (tmp_path / "slides.pptx").exists() and __import__("pathlib").Path(t1["path"]).exists()   # originale conservato
    with pytest.raises(UnsupportedFile):
        app.lessons.import_material(cid, str(tmp_path / "x.docx"))
    with pytest.raises(FileNotFoundError):
        app.lessons.import_material(cid, str(tmp_path / "missing.pdf"))


def test_materials_reach_the_writer_context(tmp_path):
    captured.clear()
    (tmp_path / "doc.pdf").write_bytes(PDF)
    app, clock = make_app(tmp_path / "app", cfg=mock_only_cfg(), chat=MockChat(handler))
    cid = app.lessons.create_course("Thermo")
    app.lessons.import_material(cid, str(tmp_path / "doc.pdf"))
    wav = tone(tmp_path / "l.wav", 60)
    sid = app.lessons.start_lesson(cid, "L1", FileSource(str(wav)))
    app.lessons.wait_recorder(sid)
    app.lessons.stop_lesson(sid)
    finish(app, clock)
    assert any("Entropy never decreases" in c for c in captured)


def test_photo_during_lesson_is_timestamped_analysed_and_used_in_notes(tmp_path):
    captured.clear()
    app, clock = make_app(tmp_path / "app", cfg=mock_only_cfg(), chat=MockChat(handler))
    cid = app.lessons.create_course("PDE")
    wav = tone(tmp_path / "l.wav", 120)
    sid = app.lessons.start_lesson(cid, "Heat", FileSource(str(wav)))
    app.lessons.wait_recorder(sid)
    iid = app.lessons.add_image(sid, png(tmp_path / "board.png"))
    at = app.db.one("SELECT at_s FROM images WHERE id=?", (iid,))["at_s"]
    assert at > 100                                                       # momento della lezione, non 0
    app.lessons.stop_lesson(sid)
    finish(app, clock)
    img = app.db.one("SELECT * FROM images WHERE id=?", (iid,))
    assert img["status"] == "done" and "heat equation" in img["description"] and "u_{xx}" in img["latex_json"]
    assert "unreadable" in img["uncertain_json"] and img["is_mock"] == 1
    assert any("IMAGE #" in c and "u_{xx}" in c for c in captured)        # il Writing Agent ha ricevuto l'immagine
    assert app.db.one("SELECT used_in_notes FROM images WHERE id=?", (iid,))["used_in_notes"] == 1


def test_vision_failure_does_not_block_lesson_completion(tmp_path):
    app, clock = make_app(tmp_path / "app", cfg=mock_only_cfg(), chat=MockChat(handler, fail_times=0))
    cid = app.lessons.create_course("PDE")
    sid = app.lessons.start_lesson(cid, "x", FileSource(str(tone(tmp_path / "l.wav", 60))))
    app.lessons.wait_recorder(sid)
    app.lessons.add_image(sid, png(tmp_path / "b.png"))
    app.settings.allow_mock = True
    for _ in range(3):                                    # nessun provider vision disponibile: il task viene rimandato
        app.gateway.cfg["providers"]["mock"]["models"]["mock-chat"]["vision"] = False
    app.lessons.stop_lesson(sid)
    finish(app, clock)
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"


def test_quality_agent_reports_findings_without_touching_notes(tmp_path):
    app, clock = make_app(tmp_path / "app", cfg=mock_only_cfg(), chat=MockChat(handler))
    cid = app.lessons.create_course("Logic")
    sid = app.lessons.start_lesson(cid, "L", FileSource(str(tone(tmp_path / "l.wav", 60))))
    app.lessons.wait_recorder(sid)
    app.lessons.stop_lesson(sid)
    while app.orchestrator.run_once():
        pass
    before = [(b["id"], b["markdown"]) for b in app.notes.blocks(sid)]
    clock.t += 500
    while app.orchestrator.run_once():
        pass
    assert [(b["id"], b["markdown"]) for b in app.notes.blocks(sid)] == before            # nessuna riscrittura
    f = app.db.query("SELECT * FROM quality_findings WHERE session_id=?", (sid,))
    assert len(f) == 1 and f[0]["kind"] == "missing"


def test_quality_has_lowest_priority_and_never_delays_notes(tmp_path):
    app, _ = make_app(tmp_path / "app", cfg=mock_only_cfg())
    add_session(app.db)
    app.queue.enqueue("quality", "s", {}, dedupe_key="q")
    app.queue.enqueue("vision", "s", {"image_id": 1}, dedupe_key="v")
    app.queue.enqueue("notes", "s", {}, dedupe_key="n")
    app.queue.enqueue("stt", "s", {"idx": 0}, dedupe_key="t")
    order = []
    while (t := app.queue.claim()):
        order.append(t["kind"])
        app.queue.complete(t["id"])
    assert order == ["stt", "notes", "vision", "quality"]


def test_gaps_are_listed_in_the_markdown(tmp_path):
    clock = Clock()
    app, _ = make_app(tmp_path / "app", cfg=mock_only_cfg(), stt=MockStt(REFERENCE, fail_times=10_000), clock=clock)
    app.settings.max_attempts = 2
    cid = app.lessons.create_course("Gaps")
    sid = app.lessons.start_lesson(cid, "G", FileSource(str(tone(tmp_path / "l.wav", 50))))
    app.lessons.wait_recorder(sid)
    app.db.execute("UPDATE tasks SET max_attempts=2")
    app.lessons.stop_lesson(sid)
    finish(app, clock)
    assert "Untranscribed intervals" in app.notes.render_markdown(sid, "G")
    assert app.notes.gaps(sid)


def test_api_images_secrets_token_and_courses(tmp_path, monkeypatch):
    stored = {}
    monkeypatch.setattr("universityagent.api.set_secret", lambda n, v: stored.__setitem__(n, v))
    app, _ = make_app(tmp_path / "app", cfg=mock_only_cfg(), chat=MockChat(handler))
    wav = tone(tmp_path / "l.wav", 60)
    api = create_app(app, run_worker=False, source_factory=lambda: FileSource(str(wav)), token="t0k")
    with TestClient(api) as c:
        assert c.get("/health").status_code == 401                                    # senza token
        h = {"x-ua-token": "t0k"}
        assert c.get("/health", headers=h).json()["language"] == "en"
        cid = c.post("/courses", json={"name": "Algebra"}, headers=h).json()["id"]
        assert c.patch(f"/courses/{cid}", json={"name": "Linear Algebra"}, headers=h).status_code == 200
        assert c.get("/courses", headers=h).json()[0]["name"] == "Linear Algebra"
        fake = "FAKE-TEST-KEY-1234567890"
        assert c.put("/secrets/gemini", json={"value": fake}, headers=h).json() == {"stored": True}
        assert stored == {"gemini": fake}
        assert fake not in c.get("/providers", headers=h).text                        # mai restituita
        bad = c.put("/secrets/cloudflare", json={"value": "cfut_token_without_account_id_xx"}, headers=h)
        assert bad.status_code == 400 and "cfut_" not in bad.text and "cloudflare" not in stored
        assert c.put("/secrets/unknown", json={"value": "x"}, headers=h).status_code == 404
        sid = c.post("/sessions", json={"course_id": cid, "title": "T"}, headers=h).json()["id"]
        assert c.post("/sessions", json={"course_id": cid}, headers=h).status_code == 409   # una sola registrazione alla volta
        app.lessons.wait_recorder(sid)
        r = c.post(f"/sessions/{sid}/images", json={"path": png(tmp_path / "p.png")}, headers=h)
        assert r.status_code == 200
        assert c.post(f"/sessions/{sid}/images", json={"path": str(tmp_path / "a.txt")}, headers=h).status_code in (404, 415)
        assert len(c.get(f"/sessions/{sid}/images", headers=h).json()) == 1
        assert c.get(f"/images/{r.json()['id']}/file", headers=h).status_code == 200
        c.post(f"/sessions/{sid}/stop", headers=h)
        assert c.delete(f"/courses/{cid}", headers=h).status_code == 409                  # ha lezioni
        assert "agents" in c.get(f"/sessions/{sid}", headers=h).json()
