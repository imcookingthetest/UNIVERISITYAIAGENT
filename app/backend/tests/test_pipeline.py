"""Pipeline completa con provider FINTI (mock): registrazione, blocchi, trascrizione, appunti, errori, recupero.
Questi test NON dimostrano nulla sui provider reali."""
import json
import shutil

import soundfile as sf

from helpers import REFERENCE, Clock, make_app, mock_only_cfg, tone
from universityagent.providers.mock import MockChat, MockStt
from universityagent.recorder import FileSource, Recorder, rechunk_from_full

SR = 16000


def _run_lesson(app, tmp_path, seconds=130):
    wav = tone(tmp_path / "lesson.wav", seconds)
    cid = app.lessons.create_course("Calculus")
    sid = app.lessons.start_lesson(cid, "Limits", FileSource(str(wav)))
    app.lessons.wait_recorder(sid)
    app.lessons.stop_lesson(sid)
    return sid


def test_full_lesson_with_mocks_produces_deduplicated_transcript_and_notes(tmp_path):
    app, clock = make_app(tmp_path, cfg=mock_only_cfg())
    sid = _run_lesson(app, tmp_path)
    assert [r["idx"] for r in app.db.query("SELECT idx FROM audio_chunks WHERE session_id=? ORDER BY idx", (sid,))] == [0, 1, 2]
    while app.orchestrator.run_once() or app.orchestrator.tick():
        pass
    s = app.db.one("SELECT * FROM sessions WHERE id=?", (sid,))
    assert s["state"] == "completed" and s["merged_through"] == 2
    words = " ".join(r["text"] for r in app.db.query("SELECT text FROM transcript WHERE session_id=? ORDER BY id", (sid,))).split()
    assert words == REFERENCE.split()[:len(words)] and len(words) >= 320          # nessuna parola duplicata o persa
    md = (app.root / "sessions" / sid / "notes.md").read_text(encoding="utf-8")
    assert "[MOCK]" in md and md.startswith("# Limits")
    assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE is_mock=0")["n"] == 0
    assert (app.root / "sessions" / sid / "audio" / "full.wav").stat().st_size > 1_000_000   # registrazione originale conservata


def test_out_of_order_chunk_completion_still_merges_in_order(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    sid = _run_lesson(app, tmp_path)
    # eseguo prima il blocco 1 e 2, poi lo 0 (come dopo un errore ritentato)
    for idx in (1, 2):
        app.orchestrator.audio.run_chunk(sid, idx)
    assert app.db.one("SELECT merged_through FROM sessions WHERE id=?", (sid,))["merged_through"] == -1
    app.orchestrator.audio.run_chunk(sid, 0)
    words = " ".join(r["text"] for r in app.db.query("SELECT text FROM transcript WHERE session_id=? ORDER BY id", (sid,))).split()
    assert words == REFERENCE.split()[:len(words)]


def test_provider_errors_do_not_stop_recording_and_are_retried(tmp_path):
    clock = Clock()
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), stt=MockStt(REFERENCE, fail_times=3), clock=clock)
    sid = _run_lesson(app, tmp_path)
    assert (app.root / "sessions" / sid / "audio" / "full.wav").exists()            # la registrazione è finita comunque
    for _ in range(40):
        while app.orchestrator.run_once():
            pass
        clock.t += 400                                                                # scade il backoff
        if app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed":
            break
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
    assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE ok=0")["n"] == 3


def test_permanent_stt_failure_marks_gap_and_lesson_still_completes(tmp_path):
    clock = Clock()
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), stt=MockStt(REFERENCE, fail_times=10_000),
                      clock=clock, settings=None)
    app.settings.max_attempts = 2
    sid = _run_lesson(app, tmp_path)
    app.db.execute("UPDATE tasks SET max_attempts=2")
    for _ in range(60):
        while app.orchestrator.run_once():
            pass
        clock.t += 1000
        if app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed":
            break
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
    assert {r["status"] for r in app.db.query("SELECT status FROM audio_chunks WHERE session_id=?", (sid,))} == {"failed"}
    assert "[untranscribed gap]" in app.db.one("SELECT text FROM transcript WHERE session_id=? LIMIT 1", (sid,))["text"]


def test_no_usable_provider_defers_without_losing_work(tmp_path):
    cfg = mock_only_cfg()
    app, clock = make_app(tmp_path, cfg=cfg, settings=None)
    app.settings.allow_mock = False                                                  # nessun provider utilizzabile
    sid = _run_lesson(app, tmp_path)
    while app.orchestrator.run_once():
        pass
    t = app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind='stt' AND state='pending'")
    assert t["n"] == 3 and app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "processing"
    assert app.db.one("SELECT MAX(attempts) m FROM tasks WHERE kind='stt'")["m"] == 0   # i rinvii non consumano tentativi
    app.settings.allow_mock = True                                                   # il provider "torna": si riprende
    clock.t += 1000
    while app.orchestrator.run_once():
        clock.t += 400
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"


class EndlessMic:
    """Come un microfono vero: produce audio senza fine finché non si chiama stop_input(); poi restituisce solo vuoto."""
    sample_rate = SR

    def __init__(self):
        self.running, self.closed = True, False

    def read(self):
        import time
        import numpy as np
        time.sleep(0.01)
        return np.zeros(int(0.2 * SR), dtype=np.int16) if self.running else np.empty(0, dtype=np.int16)

    def stop_input(self):
        self.running = False

    def close(self):
        self.closed = True


def test_stop_terminates_a_source_that_never_ends(tmp_path):
    import time
    rec = Recorder(EndlessMic(), tmp_path / "o" / "full.wav", tmp_path / "o" / "chunks", lambda *a: None)
    rec.start()
    time.sleep(1.0)
    t0 = time.time()
    rec.stop(timeout=10)
    assert time.time() - t0 < 5 and not rec._thread.is_alive()                 # regressione: lo STOP si bloccava con il microfono vero
    assert sf.info(str(tmp_path / "o" / "full.wav")).duration > 0.5


def test_failing_callback_never_interrupts_recording(tmp_path):
    wav = tone(tmp_path / "x.wav", 100)

    def boom(*a):
        raise RuntimeError("database giù")
    rec = Recorder(FileSource(str(wav)), tmp_path / "out" / "full.wav", tmp_path / "out" / "chunks", boom)
    rec.start()
    rec._thread.join(30)
    assert rec.error is None and sf.info(str(tmp_path / "out" / "full.wav")).duration > 99.9


def test_writer_invalid_json_is_retried_then_succeeds(tmp_path):
    answers = iter(["not json at all", json.dumps({"topic": "t", "summary": "s",
                                                   "ops": [{"op": "add", "heading": "H", "markdown": "ok"}]})])
    chat = MockChat(handler=lambda m: next(answers))
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), chat=chat)
    sid = _run_lesson(app, tmp_path, 50)
    while app.orchestrator.run_once():
        pass
    assert chat.calls >= 2 and app.notes.blocks(sid)[0]["markdown"] == "ok"


def test_crash_recovery_rebuilds_missing_chunks_and_completes(tmp_path):
    app, clock = make_app(tmp_path, cfg=mock_only_cfg())
    cid = app.lessons.create_course("Physics")
    wav = tone(tmp_path / "full_src.wav", 100)
    # sessione "caduta": registrazione intera su disco, ma nel database solo il primo blocco
    sid = "crashed01"
    d = app.lessons.session_dir(sid) / "audio"
    d.mkdir(parents=True)
    shutil.copy(wav, d / "full.wav")
    app.db.execute("INSERT INTO sessions(id,course_id,state,title) VALUES(?,?,'recording','Crash test')", (sid, cid))
    rechunk_from_full(d / "full.wav", d / "chunks", {1, 2}, lambda *a: app.lessons._on_chunk(sid, *a))   # crea solo idx 0
    assert [r["idx"] for r in app.db.query("SELECT idx FROM audio_chunks WHERE session_id=?", (sid,))] == [0]
    # "riavvio" dell'app: stessa cartella dati
    app2, _ = make_app(tmp_path, cfg=mock_only_cfg(), clock=clock)
    assert app2.lessons.recover_interrupted() == [sid]
    while app2.orchestrator.run_once():
        clock.t += 400
    assert [r["idx"] for r in app2.db.query("SELECT idx FROM audio_chunks WHERE session_id=? ORDER BY idx", (sid,))] == [0, 1, 2]
    assert app2.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
    assert (app2.lessons.session_dir(sid) / "audio" / "full.wav").exists() is True


def test_user_edit_survives_later_ai_updates(tmp_path):
    chat = MockChat()
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), chat=chat)
    sid = _run_lesson(app, tmp_path, 50)
    while app.orchestrator.run_once():
        pass
    bid = app.notes.blocks(sid)[0]["id"]
    app.notes.user_edit(sid, bid, "HAND WRITTEN")
    assert app.notes.blocks(sid)[0]["markdown"] == "HAND WRITTEN"
    out = app.notes.apply_ops(sid, [{"op": "update", "block_id": bid, "markdown": "overwrite"}], base_version=app.notes.version(sid))
    assert out["rejected"] and app.notes.blocks(sid)[0]["markdown"] == "HAND WRITTEN"
