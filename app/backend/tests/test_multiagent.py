"""Architettura multi-agente: contratti, router, limiti per modello, orchestrazione (sequenziale e parallela),
revisione -> correzione, contesto delle lezioni lunghe, chiusura. Tutti con provider FINTI: test unitari e di
integrazione con mock, NON prove di provider reali."""
import copy
import json
import threading
import time

import pytest

from helpers import REFERENCE, Clock, add_session, make_app, mock_only_cfg, tone
from universityagent.contracts import NoteOp, NotesPatch, QualityFinding, VisualEvidence
from universityagent.gateway import Deferred
from universityagent.providers.base import ChatResult, ProviderError, SttResult, Segment
from universityagent.providers.mock import MockChat, MockStt, default_handler
from universityagent.recorder import FileSource
from universityagent.taskqueue import backoff


# ------------------------------------------------------------------ contratti
def test_contracts_validate_agent_outputs():
    with pytest.raises(ValueError):
        NotesPatch.model_validate({"ops": [{"op": "add", "markdown": "x"}]}).validated()        # add senza titolo
    with pytest.raises(ValueError):
        NotesPatch.model_validate({"ops": [{"op": "update", "markdown": "x"}]}).validated()     # update senza blocco
    with pytest.raises(Exception):
        NoteOp.model_validate({"op": "delete", "markdown": "x"})                                 # operazione non prevista
    ev = VisualEvidence.model_validate({"description": ["a", "b"], "latex": "x^2", "uncertain": None})
    assert ev.description == "a\nb" and ev.latex == ["x^2"] and ev.uncertain == []
    f = QualityFinding.model_validate({"block_id": "null", "detail": "missing proof", "severity": "CRITICAL"})
    assert f.block_id is None and f.severity == "medium"


def test_invalid_model_output_fails_the_task_explicitly_and_is_retried(tmp_path):
    bad = MockChat(lambda m: "this is not json")
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=bad)
    cid = app.lessons.create_course("C")
    sid = app.lessons.start_lesson(cid, "L", FileSource(str(tone(tmp_path / "a.wav", 50))))
    app.lessons.wait_recorder(sid)
    app.lessons.stop_lesson(sid)
    for _ in range(3):
        while app.orchestrator.run_once():
            pass
        clock.t += 60
    t = app.db.one("SELECT * FROM tasks WHERE kind='finalize'")
    assert t["error_code"] in ("invalid_output", "provider_error")
    assert "non valido" in t["last_error"] or "invalid output" in t["last_error"]      # la causa resta visibile anche a tetto raggiunto
    assert app.notes.blocks(sid) == []                                     # nessun dato a metà
    # un task non rimanda la stessa richiesta allo stesso modello all'infinito: al massimo 2 risposte non valide per task
    per_task = app.db.query("SELECT task_id,COUNT(*) n FROM provider_calls WHERE ok=0 AND error_class='invalid_output' GROUP BY task_id")
    assert per_task and max(r["n"] for r in per_task) <= 2
    assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE ok=1 AND stage!='stt'")["n"] == 0   # nessuna risposta non valida conta come riuscita


# ------------------------------------------------------------------ router
def _registry_cfg():
    cfg = mock_only_cfg()
    cfg["providers"]["fake"] = {"enabled": True, "kind": "real", "credential": None, "real_data_allowed": False, "quota": {},
                                "models": {
                                    "untested": {"stages": ["notes"], "adapter": "mock_chat", "free_tier": "yes", "tests": {}},
                                    "failed": {"stages": ["notes"], "adapter": "mock_chat", "free_tier": "yes",
                                               "tests": {"notes": "failed"}},
                                    "paid": {"stages": ["notes"], "adapter": "mock_chat", "free_tier": "no",
                                             "tests": {"notes": "passed"}},
                                    "textonly": {"stages": ["vision"], "adapter": "mock_chat", "free_tier": "yes",
                                                 "modalities": ["text"], "tests": {"vision": "passed"}},
                                    "good": {"stages": ["notes", "vision"], "adapter": "mock_chat", "free_tier": "yes",
                                             "modalities": ["text", "image"], "vision": True,
                                             "tests": {"notes": "passed", "vision": "passed"},
                                             "limits": {"rpm": 5, "rpd": 10}},
                                }}
    cfg["stage_chains"]["notes"] = ["fake:untested", "fake:failed", "fake:paid", "fake:good"]
    cfg["stage_chains"]["vision"] = ["fake:textonly", "fake:good"]
    return cfg


def test_router_never_selects_untested_failed_paid_or_wrong_modality(tmp_path):
    app, _ = make_app(tmp_path, cfg=_registry_cfg())
    gw = app.gateway
    assert gw.why_unusable("fake", "untested", "notes").startswith("real test")
    assert gw.why_unusable("fake", "failed", "notes") == "real test 'notes': failed"
    assert gw.why_unusable("fake", "paid", "notes") == "free tier not verified"
    assert "modality" in gw.why_unusable("fake", "textonly", "vision", "image")
    res, p, m, _ = gw.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    assert (p, m) == ("fake", "good")
    res, p, m, _ = gw.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"img"])
    assert (p, m) == ("fake", "good")                                       # il modello solo testo è stato saltato
    row = app.db.one("SELECT fallback_from FROM provider_calls ORDER BY id DESC")
    assert "textonly" in row["fallback_from"]                                # il cambio di modello è registrato


def test_fallback_is_visible_as_event(tmp_path):
    app, _ = make_app(tmp_path, cfg=_registry_cfg())
    cid = app.lessons.create_course("C")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('s1',?,'t','recording')", (cid,))
    app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id="s1")
    ev = app.db.one("SELECT message FROM events WHERE session_id='s1'")
    assert "used fake:good" in ev["message"] and "untested" in ev["message"]


def test_per_model_rpm_and_rpd_limits_are_enforced_at_80_percent(tmp_path):
    app, clock = make_app(tmp_path, cfg=_registry_cfg())
    msgs = [{"role": "user", "content": "x"}]
    for _ in range(4):                                                       # rpm 5 -> 4 al minuto
        app.gateway.chat("notes", msgs, session_id=None)
    with pytest.raises(Deferred) as e:                                       # la 5a nello stesso minuto: rimandata
        app.gateway.chat("notes", msgs, session_id=None)
    assert "limite del modello" in str(e.value) and e.value.retry_in <= 60
    clock.t += 61
    for _ in range(4):                                                       # rpd 10 -> 8 al giorno
        app.gateway.chat("notes", msgs, session_id=None)
    clock.t += 61
    with pytest.raises(Deferred) as e:
        app.gateway.chat("notes", msgs, session_id=None)
    assert e.value.retry_in > 3600                                           # fino alla mezzanotte UTC
    n = app.db.one("SELECT requests FROM model_usage WHERE model='good'")["requests"]
    assert n == 8


# ------------------------------------------------------------------ coda
def test_backoff_has_jitter_and_cap():
    vals = {round(backoff(3), 3) for _ in range(50)}
    assert len(vals) > 5 and all(10 <= v <= 30 for v in vals)                # 20 s * (0,5..1,5)
    assert backoff(20, cap=300) <= 450


def test_cancelled_tasks_never_run_and_trace_is_recorded(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    q = app.queue
    add_session(app.db)
    a = q.enqueue("quality", "s", {}, dedupe_key="qa")
    b = q.enqueue("notes", "s", {}, dedupe_key="nb", parent_id=a, source_refs=["t:00:10"])
    assert q.cancel(a)
    t = q.claim()
    assert t["id"] == b and q.claim() is None                               # quello annullato non viene preso
    q.complete(b)
    tr = {x["id"]: x for x in q.trace("s")}
    assert tr[a]["state"] == "cancelled" and tr[b]["parent_id"] == a and tr[b]["source_refs"] == ["t:00:10"]
    assert tr[b]["agent"] == "writing" and tr[b]["started_at"] and tr[b]["finished_at"]


# ------------------------------------------------------------------ orchestrazione
def _lesson(app, tmp_path, seconds=100, title="L"):
    cid = app.lessons.create_course("Physics")
    sid = app.lessons.start_lesson(cid, title, FileSource(str(tone(tmp_path / f"{title}.wav", seconds))))
    app.lessons.wait_recorder(sid)
    return sid


def test_sequential_handoffs_are_traceable_from_audio_to_notes(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    sid = _lesson(app, tmp_path)
    app.lessons.stop_lesson(sid)
    while app.orchestrator.run_once():
        pass
    s = app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))
    assert s["state"] == "completed"
    tr = app.queue.trace(sid)
    stt = [t for t in tr if t["kind"] == "stt"]
    assert stt and all(t["model"] == "mock:mock-stt" and t["source_refs"][0].startswith("audio:") for t in stt)
    fin = next(t for t in tr if t["kind"] == "finalize")
    children = {t["kind"] for t in tr if t["parent_id"] == fin["id"]}
    assert children == {"quality", "complete"}
    calls = app.db.query("SELECT task_id, agent FROM provider_calls WHERE session_id=?", (sid,))
    assert calls and all(c["task_id"] and c["agent"] for c in calls)       # ogni chiamata legata al suo task e agente


class SlowStt(MockStt):
    def __init__(self, *a, log=None, **k):
        super().__init__(*a, **k)
        self.log = log

    def transcribe(self, *a, **k):
        self.log.append(("stt", "start", time.time()))
        time.sleep(0.4)
        self.log.append(("stt", "end", time.time()))
        return super().transcribe(*a, **k)


class SlowChat(MockChat):
    def __init__(self, log):
        super().__init__()
        self.log = log

    def chat(self, messages, **k):
        kind = "vision" if k.get("images") else "chat"
        self.log.append((kind, "start", time.time()))
        time.sleep(0.4)
        self.log.append((kind, "end", time.time()))
        return super().chat(messages, **k)


def _max_parallel(log, kind):
    cur = best = 0
    for k, ev, _ in sorted(log, key=lambda x: x[2]):
        if k == kind:
            cur += 1 if ev == "start" else -1
            best = max(best, cur)
    return best


def test_parallel_workers_overlap_audio_and_vision_within_concurrency_limits(tmp_path):
    from helpers import Clock  # noqa: F401
    from universityagent.config import Settings
    log: list = []
    settings = Settings(allow_mock=True, workers=4)
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), stt=SlowStt(REFERENCE, log=log), chat=SlowChat(log), settings=settings)
    app.orchestrator.clock = time.time
    app.queue.clock = time.time
    app.gateway.clock = time.time
    app.gateway.sleep = time.sleep
    cid = app.lessons.create_course("P")
    sid = app.lessons.start_lesson(cid, "L", FileSource(str(tone(tmp_path / "p.wav", 180))))
    app.lessons.wait_recorder(sid)
    from PIL import Image
    for i in range(2):
        Image.new("RGB", (64, 64), "white").save(tmp_path / f"i{i}.png")
        app.lessons.add_image(sid, str(tmp_path / f"i{i}.png"), stage=False)
    th = threading.Thread(target=app.orchestrator.run_forever, kwargs={"idle_s": 0.05}, daemon=True)
    th.start()
    deadline = time.time() + 20
    while time.time() < deadline and app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind IN ('stt','vision') AND state<>'done'")["n"]:
        time.sleep(0.05)
    app.orchestrator.stop()
    th.join(5)
    assert _max_parallel(log, "stt") == 2                                    # limite dell'Audio Agent
    assert _max_parallel(log, "vision") == 1                                 # limite del Vision Agent
    s_starts = [t for k, e, t in log if k == "stt" and e == "start"]
    v = [(t) for k, e, t in log if k == "vision" and e == "start"]
    assert any(min(s_starts) < x < max(s_starts) for x in v)                 # foto analizzata mentre si trascrive


def test_quota_exhaustion_keeps_recording_and_tasks_wait(tmp_path):
    cfg = mock_only_cfg()
    cfg["providers"]["mock"]["quota"] = {"requests": 1}
    app, clock = make_app(tmp_path, cfg=cfg)
    sid = _lesson(app, tmp_path, seconds=140)
    assert (app.root / "sessions" / sid / "audio" / "full.wav").stat().st_size > 1_000_000   # registrazione intera
    while app.orchestrator.run_once():
        pass
    st = app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind='stt' AND state='pending' AND wait_reason='quota'"
                    " AND last_error LIKE 'Waiting for provider quota%'")
    assert st["n"] >= 2                                                      # in coda con lo stato "Waiting for provider quota"
    assert app.db.one("SELECT MAX(attempts) m FROM tasks WHERE kind='stt' AND state='pending'")["m"] == 0
    tr = app.queue.trace(sid)
    assert {t["status"] for t in tr if t["kind"] == "stt" and t["state"] == "pending"} == {"waiting_for_quota"}


# ------------------------------------------------------------------ appunti: concorrenza, lezioni lunghe
def test_user_edit_during_writing_wins_and_writer_retries_on_new_version(tmp_path):
    flag = {"edit": False, "calls": 0}

    def handler(messages):
        out = default_handler(messages)
        flag["calls"] += 1
        if flag["edit"]:                                                     # l'utente scrive mentre il modello lavora
            flag["edit"] = False
            b = app.notes.blocks("S")[0]
            app.notes.user_edit("S", b["id"], "my own text")
        return out

    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=MockChat(handler))
    cid = app.lessons.create_course("C")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('S',?,'t','recording')", (cid,))
    app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('S',0,0,45,'first part')")
    app.db.execute("UPDATE sessions SET merged_through=0 WHERE id='S'")
    app.orchestrator.writer.update_notes("S")
    app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('S',1,43.5,88,'second part')")
    app.db.execute("UPDATE sessions SET merged_through=1 WHERE id='S'")
    flag["edit"] = True
    tid = app.queue.enqueue("notes", "S", {}, dedupe_key="n")
    app.orchestrator.run_once()                                              # versione cambiata: patch rifiutata e rimandata
    assert app.db.one("SELECT state,last_error FROM tasks WHERE id=?", (tid,))["last_error"].startswith("versione")
    clock.t += 2
    app.orchestrator.run_once()                                              # rifatto sul testo aggiornato
    b = app.notes.blocks("S")[0]
    assert b["markdown"] == "my own text" and b["origin"] == "user"         # mai sovrascritto
    assert app.db.one("SELECT state FROM tasks WHERE id=?", (tid,))["state"] == "done"
    assert app.db.one("SELECT COUNT(*) n FROM notes_log WHERE session_id='S' AND result LIKE 'rejected%'")["n"] >= 1


def test_long_lesson_context_stays_bounded_and_everything_is_consumed(tmp_path):
    from universityagent.config import Settings
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), settings=Settings(allow_mock=True, context_chars=12000))
    cid = app.lessons.create_course("Long")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('L',?,'long','recording')", (cid,))
    w = [f"w{i}" for i in range(240 * 110)]
    for i in range(240):                                                     # 3 ore di blocchi da 45 s
        app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('L',?,?,?,?)",
                       (i, i * 43.5, i * 43.5 + 45, " ".join(w[i * 110:(i + 1) * 110])))
    app.db.execute("UPDATE sessions SET merged_through=239 WHERE id='L'")
    sizes, rounds = [], 0
    while True:
        c = app.orchestrator.ctx.build("L")
        if c is None:
            break
        sizes.append(sum(len(str(v)) for v in c.values()))
        app.orchestrator.writer.update_notes("L")
        rounds += 1
        assert rounds < 100
    assert max(sizes) <= 12000 + 3000                                        # contesto limitato a ogni giro
    assert app.db.one("SELECT notes_cursor FROM sessions WHERE id='L'")["notes_cursor"] == 239   # nulla perso
    assert rounds >= 10


# ------------------------------------------------------------------ revisione -> correzione
def _review_handler(findings):
    def h(messages):
        system = messages[0]["content"]
        if system.startswith("You review the completeness"):               # la completezza ha un passo suo: qui nessun finding
            return json.dumps({"findings": []})
        if system.startswith("You review"):
            blocks = __import__("re").findall(r"\[block:(\w+)\]", messages[-1]["content"])
            line = __import__("re").search(r"\[\d\d:\d\d\] (.+)", messages[-1]["content"])
            quote = " ".join(line.group(1).split()[:6]) if line else ""      # citazione verificabile negli estratti inviati
            return json.dumps({"findings": [dict({"evidence": quote}, **dict(f, block_id=blocks[0] if f.get("block_id") == "FIRST"
                                                                              else f.get("block_id")))
                                             for f in findings]})
        if system.startswith("You fix"):
            bid = __import__("re").search(r"\[block:(\w+)\]", messages[-1]["content"])
            return json.dumps({"block_id": bid.group(1) if bid else "new", "heading": "Fixed",
                               "markdown": "$a = g(\\sin\\theta - \\mu\\cos\\theta)$", "resolved": True})
        return default_handler(messages)
    return h


def test_quality_finding_becomes_targeted_correction_applied_by_note_applier(tmp_path):
    h = _review_handler([{"block_id": "FIRST", "kind": "formula", "severity": "high", "detail": "sign error",
                          "suggestion": "minus"}, {"block_id": None, "kind": "grammar", "severity": "low", "detail": "style"}])
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=MockChat(h))
    sid = _lesson(app, tmp_path, seconds=60)
    app.lessons.stop_lesson(sid)
    while app.orchestrator.run_once():
        pass
    f = {r["kind"]: r for r in app.db.query("SELECT * FROM quality_findings WHERE session_id=?", (sid,))}
    assert f["formula"]["status"] == "applied" and f["grammar"]["status"] == "open"   # solo i gravi/correggibili
    b = app.notes.blocks(sid)[0]
    assert "\\sin\\theta - \\mu" in b["markdown"]
    log = app.db.query("SELECT by FROM notes_log WHERE session_id=? AND by LIKE 'correction:%'", (sid,))
    assert len(log) == 1                                                      # passata dal Note Applier, tracciata
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
    assert "\\sin\\theta - \\mu" in (app.root / "sessions" / sid / "notes.md").read_text(encoding="utf-8")


def test_unsupported_ai_block_can_be_removed_only_by_correction_and_is_logged(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    cid = app.lessons.create_course("C")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('R',?,'t','processing')", (cid,))
    app.notes.apply_ops("R", [{"op": "add", "heading": "History", "markdown": "Galileo, 1638."},
                              {"op": "add", "heading": "Mine", "markdown": "x"}], base_version=0)
    hist, mine = [b["id"] for b in app.notes.blocks("R")]
    app.notes.user_edit("R", mine, "my text")
    out = app.notes.apply_ops("R", [{"op": "remove", "block_id": hist, "markdown": "-"}], base_version=2, by="writer")
    assert out["applied"] == 0                                               # il Writing Agent normale non può rimuovere
    out = app.notes.apply_ops("R", [{"op": "remove", "block_id": mine, "markdown": "-"},
                                    {"op": "remove", "block_id": hist, "markdown": "-"}], base_version=3, by="correction:x")
    assert out["applied"] == 1 and [b["id"] for b in app.notes.blocks("R")] == [mine]
    log = app.db.one("SELECT old_md FROM notes_log WHERE op='remove' AND result='applied'")
    assert log["old_md"] == "Galileo, 1638."                                 # il testo resta nel registro


def test_corrections_never_touch_user_blocks(tmp_path):
    h = _review_handler([{"block_id": "FIRST", "kind": "formula", "severity": "high", "detail": "sign error"}])
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=MockChat(h))
    sid = _lesson(app, tmp_path, seconds=60)
    app.lessons.stop_lesson(sid)
    app.orchestrator.run_once(("stt",))
    while app.orchestrator.run_once(("stt", "notes")):
        pass
    t = app.queue.claim(("finalize",))                                       # finalize eseguito a mano per inserire la modifica
    app.orchestrator._execute(t)
    b = app.notes.blocks(sid)[0]
    app.notes.user_edit(sid, b["id"], "mine")
    while app.orchestrator.run_once():
        pass
    assert app.notes.blocks(sid)[0]["markdown"] == "mine"
    assert app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind='correction'")["n"] == 0


def test_final_review_unavailable_still_completes_after_timeout(tmp_path):
    from universityagent.config import Settings
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), settings=Settings(allow_mock=True, review_timeout_s=600))
    app.gateway.cfg["stage_chains"]["quality"] = []                         # nessun modello per la revisione
    sid = _lesson(app, tmp_path, seconds=60)
    app.lessons.stop_lesson(sid)
    while app.orchestrator.run_once():
        pass
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "reviewing"
    for _ in range(20):
        clock.t += 60
        while app.orchestrator.run_once():
            pass
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
    ev = app.db.one("SELECT message FROM events WHERE session_id=? AND message LIKE 'final review%'", (sid,))
    assert ev is not None                                                    # visibile, non silenzioso
    assert app.db.one("SELECT state FROM tasks WHERE kind='quality'")["state"] == "pending"   # resta in coda


# ------------------------------------------------------------------ Document Agent
def test_document_agent_refs_reach_writer_and_images_use_vision(tmp_path):
    from pptx import Presentation
    from PIL import Image
    seen = []

    def h(messages):
        seen.append(messages[-1]["content"])
        if messages[0]["content"].startswith("You analyse"):
            return json.dumps({"description": "diagram of forces", "text": "N, mg", "latex": ["N=mg\\cos\\theta"]})
        return default_handler(messages)

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Friction"
    s.placeholders[1].text = "steel on ice 0.02"
    prs.save(tmp_path / "s.pptx")
    Image.new("RGB", (80, 80), "white").save(tmp_path / "board.png")
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=MockChat(h))
    cid = app.lessons.create_course("Physics")
    m1 = app.lessons.import_material(cid, str(tmp_path / "s.pptx"))
    m2 = app.lessons.import_material(cid, str(tmp_path / "board.png"))
    parts = json.loads(app.db.one("SELECT parts_json FROM materials WHERE id=?", (m1,))["parts_json"])
    assert parts[0]["ref"] == "slide 1" and "0.02" in parts[0]["text"]
    while app.orchestrator.run_once():
        pass
    img = app.db.one("SELECT text,parts_json,status FROM materials WHERE id=?", (m2,))
    assert img["status"] == "done" and "N=mg" in img["text"]
    sid = app.lessons.start_lesson(cid, "L", FileSource(str(tone(tmp_path / "l.wav", 50))))
    app.lessons.wait_recorder(sid)
    app.lessons.stop_lesson(sid)
    while app.orchestrator.run_once():
        pass
    assert any(f"[doc:{m1}/slide 1]" in c and "0.02" in c for c in seen)
