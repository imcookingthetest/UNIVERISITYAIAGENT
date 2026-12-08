"""Fase 2, fase 3: contratti, contesto limitato con registro formule e dubbi, aggiornamento anticipato, indicatori di stato.
Provider FINTI, rete chiusa."""
import json

from helpers import Clock, add_session, make_app, mock_only_cfg
from universityagent.config import Settings
from universityagent.contracts import AGENT_CONTRACTS, ContextBundle
from universityagent.providers.mock import MockChat


def _app(tmp_path, chat=None, **kw):
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=chat, settings=Settings(allow_mock=True, **kw))
    cid = app.lessons.create_course("Physics")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('S',?,'t','recording')", (cid,))
    return app, clock


def _segment(app, idx, text, start=None):
    start = idx * 43.5 if start is None else start
    app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('S',?,?,?,?)", (idx, start, start + 45, text))
    app.db.execute("UPDATE sessions SET merged_through=? WHERE id='S'", (idx,))


# ---------------- contratti ----------------
def test_every_agent_has_an_explicit_contract_and_only_the_applier_writes_notes():
    assert {"audio", "vision", "document", "writing", "quality", "correction"} <= set(AGENT_CONTRACTS)
    writers = [k for k, v in AGENT_CONTRACTS.items() if "notes_blocks" in v["writes"]]
    assert writers == ["note_applier"]
    for k, v in AGENT_CONTRACTS.items():
        assert v["input"] and v["output"] and v["writes"], k


def test_context_bundle_is_validated_and_bounded():
    b = ContextBundle(last_chunk=0, version=1, formulas=[{"block_id": "a", "latex": "x"}] * 30)
    assert len(b.formulas) == 30
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        ContextBundle(last_chunk=0, version=1, formulas=[{"block_id": "a", "latex": "x"}] * 31)
    with pytest.raises(ValidationError):
        ContextBundle(last_chunk=0, version=1, formulas=[{"block_id": "a", "latex": "y" * 401}])


# ---------------- registro formule e dubbi ----------------
def test_formula_registry_and_uncertainties_come_from_notes_and_photos(tmp_path):
    app, _ = _app(tmp_path)
    n = app.notes
    n.apply_ops("S", [
        {"op": "add", "heading": "Rich", "uncertain": True, "elements": [
            {"type": "equation", "latex": "F=ma", "label": "Newton"},
            {"type": "derivation", "title": "Omega", "steps": [{"latex": "a=b"}, {"latex": "\\omega=\\sqrt{k/m}"}]},
            {"type": "uncertainty", "text": "the damping term was unclear"}]},
        {"op": "add", "heading": "Plain", "markdown": "Text $$E=mc^2$$ and again $$F = m a$$ and $$p=mv$$"},
        {"op": "add", "heading": "Flagged", "markdown": "partial", "uncertain": True}], base_version=0)
    app.db.execute("INSERT INTO images(session_id,path,at_s,status,description,latex_json,uncertain_json) VALUES('S','x.png',5,'done','board','[]',?)",
                   (json.dumps(["second line unreadable"]),))
    _segment(app, 0, "new words")
    c = app.orchestrator.ctx.build("S")
    ls = [f["latex"] for f in c["formulas"]]
    assert ls == ["\\omega=\\sqrt{k/m}", "E=mc^2", "F = m a", "p=mv"]                       # derivazione: solo l'ultimo passo; F=ma una volta
    assert len([x for x in ls if x.replace(" ", "") == "F=ma"]) == 1                     # niente doppioni (spazi ignorati)
    srcs = {u["source"].split(":")[0] for u in c["uncertainties"]}
    texts = " ".join(u["text"] for u in c["uncertainties"])
    assert srcs == {"block", "img"} and "damping term" in texts and "marked uncertain" in texts and "unreadable" in texts
    assert c["image_ids"] and c["version"] == 1


def test_user_blocks_are_not_listed_as_uncertain(tmp_path):
    app, _ = _app(tmp_path)
    app.notes.apply_ops("S", [{"op": "add", "heading": "Mine", "markdown": "x", "uncertain": True}], base_version=0)
    bid = app.notes.blocks("S")[0]["id"]
    app.notes.user_edit("S", bid, "my text")          # blocco di solo testo: nessuna conversione
    _segment(app, 0, "new")
    assert app.orchestrator.ctx.build("S")["uncertainties"] == []


def test_registry_and_uncertainty_stay_within_their_caps(tmp_path):
    app, _ = _app(tmp_path)
    app.notes.apply_ops("S", [{"op": "add", "heading": f"B{i}", "uncertain": True,
                               "elements": [{"type": "equation", "latex": f"x_{{{i}}} = " + "a+" * 60 + "b"},
                                            {"type": "uncertainty", "text": "unclear " * 30}]} for i in range(40)], base_version=0)
    _segment(app, 0, "new")
    c = app.orchestrator.ctx.build("S")
    assert sum(len(f["latex"]) + 30 for f in c["formulas"]) <= 1500 and len(c["formulas"]) <= 30
    assert sum(len(u["text"]) + 20 for u in c["uncertainties"]) <= 1000 and len(c["uncertainties"]) <= 15


# ---------------- Writing Agent -> contratto -> Note Applier (mock) ----------------
def test_writing_agent_sends_registry_and_applies_rich_elements_from_a_mock_model(tmp_path):
    seen = []

    def handler(messages):
        seen.append(messages[-1]["content"])
        return json.dumps({"topic": "Springs", "summary": "Hooke.", "ops": [
            {"op": "add", "heading": "Hooke", "sources": ["t:00:05"], "elements": [
                {"type": "equation", "latex": "F=-kx"}, {"type": "paragraph", "text": "linear"},
                {"type": "equation", "latex": "\\input{x}"}]}], "terms": []})

    app, _ = _app(tmp_path, chat=MockChat(handler))
    _segment(app, 0, "the force is minus k x")
    out = app.orchestrator.writer.update_notes("S")
    assert out["applied"] == 1 and len(out["dropped_elements"]) == 1
    assert json.loads(app.notes.blocks("S")[0]["elements_json"])[0]["latex"] == "F=-kx"
    assert "FORMULA REGISTRY" in seen[0] and "OPEN UNCERTAINTIES" in seen[0] and "(none yet)" in seen[0]
    _segment(app, 1, "second part")
    app.orchestrator.writer.update_notes("S")
    assert "F=-kx" in seen[1] and "[block:" in seen[1]                                      # il registro ora contiene la formula


# ---------------- aggiornamento anticipato ----------------
def _notes_tasks(app):
    return app.db.query("SELECT id,source_refs FROM tasks WHERE session_id='S' AND kind='notes'")


def test_early_update_on_important_event_but_not_before_the_minimum_gap(tmp_path):
    app, clock = _app(tmp_path, notes_interval_s=420.0, notes_early_min_s=120.0)
    clock.t = 10_000.0
    app.db.execute("UPDATE sessions SET last_notes_enqueued=? WHERE id='S'", (clock.t - 60,))
    _segment(app, 0, "so remember that this will be on the exam")
    app.orchestrator.tick()
    assert _notes_tasks(app) == []                                                         # troppo presto (60 s < 120 s)
    clock.t += 90                                                                          # 150 s dopo l'ultimo giro
    app.orchestrator.tick()
    (t,) = _notes_tasks(app)
    assert "event:important" in t["source_refs"]
    assert app.db.one("SELECT COUNT(*) n FROM events WHERE session_id='S' AND message LIKE 'early notes update%'")["n"] == 1


def test_no_early_update_without_cue_and_regular_interval_still_applies(tmp_path):
    app, clock = _app(tmp_path, notes_interval_s=420.0, notes_early_min_s=120.0)
    clock.t = 10_000.0
    app.db.execute("UPDATE sessions SET last_notes_enqueued=? WHERE id='S'", (clock.t - 200,))
    _segment(app, 0, "and then the particle moves along the line")
    app.orchestrator.tick()
    assert _notes_tasks(app) == []
    clock.t += 230                                                                         # 430 s: scatta l'intervallo normale
    app.orchestrator.tick()
    assert len(_notes_tasks(app)) == 1


# ---------------- indicatori di stato ----------------
def test_phase_indicators(tmp_path):
    app, _ = _app(tmp_path)
    st = lambda: app.lessons.status("S")
    app.db.execute("UPDATE sessions SET state='processing' WHERE id='S'")
    assert st()["phases"] == [] and st()["phase"] is None
    for kind, label in (("stt", "Transcribing"), ("notes", "Writing notes"), ("vision", "Analyzing visual input")):
        app.queue.enqueue(kind, "S", {"idx": 0, "image_id": 1})
        labels = [p["label"] for p in st()["phases"]]
        assert label in labels and "Processing incomplete sections" in labels
    app.db.execute("UPDATE tasks SET state='cancelled' WHERE session_id='S'")
    app.db.execute("UPDATE sessions SET state='reviewing' WHERE id='S'")
    assert [p["label"] for p in st()["phases"]] == ["Reviewing"]


def test_phase_waiting_for_quota_is_first(tmp_path):
    app, _ = _app(tmp_path)
    tid = app.queue.enqueue("notes", "S", {})
    app.db.execute("UPDATE tasks SET wait_reason='quota', last_error='Waiting for provider quota: x' WHERE id=?", (tid,))
    labels = [p["label"] for p in app.lessons.status("S")["phases"]]
    assert labels[0] == "Waiting for provider quota"
    app.db.execute("UPDATE sessions SET state='processing' WHERE id='S'")
    assert "Processing incomplete sections" in [p["label"] for p in app.lessons.status("S")["phases"]]
