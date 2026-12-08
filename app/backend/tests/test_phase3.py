"""Fase 3: modifica strutturata degli appunti, esportazione con PNG/foto. Nessun provider, nessuna rete."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from helpers import add_session, make_app, mock_only_cfg
from universityagent.api import create_app
from universityagent.notes import ElementsInvalid, StructuredBlock

ALL_TYPES = [
    {"type": "paragraph", "text": "Intro with $x^2$."},
    {"type": "heading", "text": "Sub", "level": 3},
    {"type": "definition", "term": "Entropy", "text": "A measure of disorder.", "at": 30},
    {"type": "equation", "latex": "S=k\\ln W", "label": "Boltzmann", "explanation": "Counts microstates."},
    {"type": "derivation", "title": "Derive", "steps": [{"latex": "a=b", "comment": "given"}, {"latex": "a+1=b+1"}]},
    {"type": "worked_example", "title": "Ex", "problem": "Find x.", "steps": [{"text": "Divide", "latex": "x=4/2"}], "result": "x=2"},
    {"type": "graph", "title": "G", "x_label": "t", "y_label": "v", "x_min": 0, "x_max": 4,
     "series": [{"label": "sq", "kind": "expression", "expr": "x^2"},
                {"label": "pts", "kind": "points", "style": "scatter", "points": [[0, 0], [1, 1], [2, 4]]}],
     "basis": "lecture_data", "sources": ["t:00:30"], "caption": "cap"},
    {"type": "diagram", "title": "D", "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
     "edges": [{"from": "a", "to": "b", "label": "go"}], "direction": "LR"},
    {"type": "table", "caption": "T", "columns": ["x", "y"], "rows": [["1", "2"], ["3", "4"]]},
    {"type": "emphasis", "text": "Exam!", "kind": "exam", "attribution": "professor", "at": 10},
    {"type": "quotation", "text": "entropy never decreases", "speaker": "professor", "at": 12},
    {"type": "sources", "refs": ["t:00:30", "img:3"]},
    {"type": "summary", "points": ["one", "two"]},
    {"type": "uncertainty", "text": "unclear step", "reason": "noise", "at": 5},
]


def _app(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    add_session(app.db)
    app.notes.apply_ops("s", [{"op": "add", "heading": "H", "elements": ALL_TYPES}], base_version=0)
    return app


def _els(app):
    return json.loads(app.notes.blocks("s")[0]["elements_json"])


def test_saving_unchanged_elements_keeps_every_type_and_field(tmp_path):
    app = _app(tmp_path)
    before = _els(app)
    assert [e["type"] for e in before] == [e["type"] for e in ALL_TYPES]          # 14 tipi, nessuno scartato
    bid = app.notes.blocks("s")[0]["id"]
    app.notes.user_edit_elements("s", bid, copy.deepcopy(before))
    assert _els(app) == before                                                    # ciclo completo senza perdite
    b = app.notes.blocks("s")[0]
    assert b["origin"] == "user" and b["locked"] and "Boltzmann" in b["markdown"]


def test_editing_one_element_changes_only_that_element(tmp_path):
    app = _app(tmp_path)
    els = _els(app)
    bid = app.notes.blocks("s")[0]["id"]
    els[3]["latex"] = "S = k_B \\ln W"
    els[6]["series"][0]["expr"] = "x^3"
    els[7]["nodes"].append({"id": "c", "label": "C"})
    els[7]["edges"].append({"from": "b", "to": "c"})
    els[8]["rows"][0][1] = "9"
    app.notes.user_edit_elements("s", bid, els)
    new = _els(app)
    assert [e["type"] for e in new] == [e["type"] for e in ALL_TYPES]
    assert new[3]["latex"] == "S = k_B \\ln W" and new[3]["label"] == "Boltzmann"
    assert new[6]["series"][0]["points"][-1][1] == pytest.approx(64.0)             # ricampionato dal backend
    assert new[6]["series"][1]["points"] == [[0.0, 0.0], [1.0, 1.0], [2.0, 4.0]]
    assert len(new[7]["layout"]["nodes"]) == 3 and new[8]["rows"][0] == ["1", "9"]
    assert new[0] == _els(app)[0] and new[10]["at"] == 12.0                         # citazione: testo e istante intatti


def test_invalid_element_saves_nothing_and_reports_each_error(tmp_path):
    app = _app(tmp_path)
    before, bid = _els(app), app.notes.blocks("s")[0]["id"]
    v = app.notes.version("s")
    bad = copy.deepcopy(before)
    bad[3]["latex"] = "\\input{secret}"
    bad[9]["at"] = None
    del bad[9]["at"]
    with pytest.raises(ElementsInvalid) as e:
        app.notes.user_edit_elements("s", bid, bad)
    assert sorted(x["index"] for x in e.value.errors) == [3, 9]
    assert _els(app) == before and app.notes.version("s") == v and app.notes.blocks("s")[0]["origin"] == "ai"
    with pytest.raises(ElementsInvalid):
        app.notes.user_edit_elements("s", bid, [])                                  # vuoto non cancella la struttura


def test_text_edit_of_structured_block_needs_explicit_flatten(tmp_path):
    app = _app(tmp_path)
    bid = app.notes.blocks("s")[0]["id"]
    with pytest.raises(StructuredBlock):
        app.notes.user_edit("s", bid, "plain")
    assert _els(app)
    api = create_app(app, run_worker=False)
    with TestClient(api) as c:
        assert c.put(f"/sessions/s/blocks/{bid}", json={"markdown": "plain"}).status_code == 409
        assert _els(app)
        r = c.put(f"/sessions/s/blocks/{bid}/elements", json={"elements": [{"type": "equation", "latex": "$$a=\\href{x}{y}$$"}]})
        assert r.status_code == 422 and r.json()["detail"]["errors"][0]["index"] == 0
        assert _els(app)
        ok = c.put(f"/sessions/s/blocks/{bid}/elements", json={"elements": _els(app), "heading": "Renamed"})
        assert ok.status_code == 200 and len(ok.json()["elements"]) == 14
        n = [b for b in c.get("/sessions/s/notes").json()["blocks"]][0]
        assert n["heading"] == "Renamed" and n["elements"][7]["type"] == "diagram"
        assert c.put(f"/sessions/s/blocks/{bid}", json={"markdown": "plain", "flatten": True}).status_code == 200
        assert c.get("/sessions/s/notes").json()["blocks"][0]["elements"] is None


def test_ai_cannot_touch_edited_block_and_history_keeps_old_text(tmp_path):
    app = _app(tmp_path)
    bid = app.notes.blocks("s")[0]["id"]
    old_md = app.notes.blocks("s")[0]["markdown"]
    els = _els(app)
    els[0]["text"] = "My own words."
    app.notes.user_edit_elements("s", bid, els)
    out = app.notes.apply_ops("s", [{"op": "update", "block_id": bid, "elements": [{"type": "paragraph", "text": "AI"}]},
                                    {"op": "append", "block_id": bid, "markdown": "AI more"}], base_version=app.notes.version("s"))
    assert out["applied"] == 0 and len(out["rejected"]) == 2
    assert "My own words." in app.notes.blocks("s")[0]["markdown"] and len(_els(app)) == 14
    log = app.db.query("SELECT old_md,new_md,op,by FROM notes_log WHERE block_id=? AND op='user_edit_elements'", (bid,))
    assert len(log) == 1 and log[0]["old_md"] == old_md and "My own words." in log[0]["new_md"] and log[0]["by"] == "user"


def test_markdown_export_after_edit_keeps_latex_tables_sources_and_assets(tmp_path):
    app = _app(tmp_path)
    bid = app.notes.blocks("s")[0]["id"]
    els = _els(app)
    els[8]["rows"].append(["5", "6"])
    app.notes.user_edit_elements("s", bid, els)
    assets: dict[str, str | bytes] = {}
    md = app.notes.render_markdown("s", "T", assets=assets)
    assert "$$\nS=k\\ln W\n$$" in md and "| 5 | 6 |" in md and "img:3" in md
    assert sorted(k.rsplit(".", 1)[1] for k in assets) == ["png", "png", "svg", "svg"]   # grafico e diagramma: SVG + PNG
    assert all(k.startswith("notes_assets/") for k in assets) and all(f"]({k})" in md for k in assets)   # nessun link senza file


def test_export_is_self_contained_with_photos_relative_paths_and_no_broken_links(tmp_path):
    import re
    from PIL import Image
    app = _app(tmp_path)
    for i, ext in ((1, ".png"), (3, ".jpg")):
        p = tmp_path / f"p{i}{ext}"
        Image.new("RGB", (40, 30), "white").save(p)
        app.db.execute("INSERT INTO images(id,session_id,path,at_s,status,description,latex_json,uncertain_json) VALUES(?,?,?,?,?,?,?,?)",
                       (i, "s", str(p), 190 + i, "done", f"Board {i}: energy levels", json.dumps(["E=mc^2", "\\input{x}"]), json.dumps(["right label unreadable"])))
    app.db.execute("INSERT INTO images(id,session_id,path,at_s,status) VALUES(9,'s',?, 5,'pending')", (str(tmp_path / "missing.png"),))   # senza file: niente link rotto
    api = create_app(app, run_worker=False)
    with TestClient(api) as c:
        c.post("/sessions/s/export-file")
        out = app.lessons.session_dir("s")
        md = (out / "notes.md").read_text(encoding="utf-8")
        assert "[`img:3`](notes_assets/photo_3.jpg)" in md                           # la fonte img:3 apre la foto esportata
        assert "![Photo img:1, taken at 0:03:11](notes_assets/photo_1.png)" in md and "$$\nE=mc^2\n$$" in md
        assert "Unclear in the photograph" in md and "`\\input{x}`" in md           # LaTeX non valido: mai come formula
        assert "photo_9" not in md and (out / "notes_assets" / "photo_3.jpg").read_bytes()[:2] == b"\xff\xd8"
        for link in re.findall(r"\]\((notes_assets/[^)]+)\)", md):                   # ogni link relativo esiste davvero
            assert not link.startswith(("/", "..")) and (out / link).is_file(), link
        assert "http" not in md and ":\\" not in md                                  # nessun percorso assoluto o esterno
        b = c.get("/sessions/s/export-bundle").json()
        assert set(b["binary_assets"]) >= {"notes_assets/photo_1.png", "notes_assets/photo_3.jpg"}
        plain = c.get("/sessions/s/export").text                                     # copia negli appunti: nessun file, ma descrizioni e fonti
        assert "Board 1: energy levels" in plain and "![Photo" not in plain


def test_writing_prompt_matches_the_rich_note_contract():
    """Controllo statico (nessun modello): il prompt descrive tutti i tipi, i campi e i limiti che il Note Applier accetta."""
    from universityagent.agents import SYSTEM, extract_json
    from universityagent.contracts import NotesPatch
    from universityagent.richnotes import ELEMENT_TYPES
    p = SYSTEM.format(lang="English")
    for t in ELEMENT_TYPES:
        assert f'"type":"{t}"' in p, t
    for field in ('"expr"', '"points"', '"from"', '"to"', '"basis"', '"at"', '"sources"', '"block_id"'):
        assert field in p, field
    for rule in ("EITHER \"markdown\" OR \"elements\"", "Never invent or estimate one", "JSON escaping", "max 8 columns, 40 rows",
                 "Return an empty \"ops\" list", "never invent one"):
        assert rule in p, rule
    # una risposta nella forma descritta (LaTeX con barre raddoppiate o rimaste singole) arriva valida al Note Applier
    raw = ('{"topic":"t","summary":"s","ops":[{"op":"add","heading":"H","elements":['
           '{"type":"equation","latex":"\\\\frac{a}{b}+\\\\theta"},{"type":"equation","latex":"\\frac{c}{d}+\\theta"}],"sources":["t:00:10"]}],"terms":[]}')
    patch = NotesPatch.model_validate(extract_json(raw)).validated()
    els, bad = validate_elements_for_test(patch.ops[0].elements)
    assert not bad and [e["latex"] for e in els] == ["\\frac{a}{b}+\\theta", "\\frac{c}{d}+\\theta"]


def validate_elements_for_test(els):
    from universityagent.richnotes import validate_elements
    return validate_elements(els)


def test_photo_list_shows_original_name_upload_time_and_citing_sections(tmp_path):
    from PIL import Image
    from universityagent import photos
    app = _app(tmp_path)
    src = tmp_path / "Board photo (2).png"
    Image.new("RGB", (20, 20), "white").save(src)
    a = app.lessons.add_image("s", src=str(src), stage=False)
    b = app.lessons.add_image("s", data=(src.read_bytes()), ext=".png", stage=False)          # incollata: nessun nome
    app.db.execute("UPDATE notes_blocks SET sources_json=?", (json.dumps([f"img:{a}"]),))
    rows = {r["id"]: r for r in photos.describe(app.db, "s", 0.0)}
    assert rows[a]["name"] == "Board photo 2.png" and rows[b]["name"] == "Pasted image.png"
    assert rows[a]["notes"] == [{"id": app.notes.blocks("s")[0]["id"], "heading": "H"}] and rows[b]["notes"] == []
    assert rows[a]["added_at"] and rows[a]["path"] is None                                   # mai il percorso locale all'interfaccia
