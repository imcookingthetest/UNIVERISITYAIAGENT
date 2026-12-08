"""Coda, quote, allowlist, appunti, trascrizione: componenti senza provider."""
import threading

import pytest

from helpers import REFERENCE, Clock, add_session, make_app, mock_only_cfg, tone
from universityagent.gateway import Deferred
from universityagent.notes import StaleVersion
from universityagent.providers.base import Segment
from universityagent.recorder import chunk_plan
from universityagent.transcript import overlap_skip, trim_segments

SR = 16000


# ---------------- segmentazione ----------------
def test_chunk_plan_45s_overlap_1_5s():
    plan = chunk_plan(130 * SR, 45 * SR, int(1.5 * SR), SR // 2)
    assert [(i, a / SR, b / SR) for i, a, b in plan] == [(0, 0.0, 45.0), (1, 43.5, 88.5), (2, 87.0, 130.0)]


def test_chunk_plan_short_audio_and_no_tiny_tail():
    assert chunk_plan(10 * SR, 45 * SR, int(1.5 * SR), SR // 2) == [(0, 0, 10 * SR)]
    assert chunk_plan(45 * SR + 100, 45 * SR, int(1.5 * SR), SR // 2) == [(0, 0, 45 * SR)]   # coda < 0,5 s: nessun blocco extra
    assert chunk_plan(0, 45 * SR, int(1.5 * SR), SR // 2) == []


# ---------------- sovrapposizione ----------------
def test_overlap_skip_exact_and_partial_word():
    prev = "the energy is conserved in an isolated system".split()
    assert overlap_skip(prev, "isolated system and therefore".split()) == 2
    assert overlap_skip(prev, "olated system and therefore".split()) == 2          # parola iniziale spezzata
    assert overlap_skip(prev, "something entirely different".split()) == 0
    assert overlap_skip(prev, "system".split()) == 0                                  # un'unica parola non basta


def test_trim_segments_keeps_rest_and_adjusts_start():
    segs = [Segment(0, 2, "a b"), Segment(2, 6, "c d e f")]
    out = trim_segments(segs, 3)
    assert [s.text for s in out] == ["d e f"] and out[0].start > 2


# ---------------- coda ----------------
def test_queue_priority_dedupe_retry_recover(tmp_path):
    app, clock = make_app(tmp_path)
    q = app.queue
    add_session(app.db)
    q.enqueue("quality", "s", {}, dedupe_key="q1")
    q.enqueue("notes", "s", {}, dedupe_key="n1")
    q.enqueue("stt", "s", {"idx": 0}, dedupe_key="stt:s:0")
    assert q.enqueue("stt", "s", {"idx": 0}, dedupe_key="stt:s:0") is None          # nessun duplicato
    order = []
    while (t := q.claim()):
        order.append(t["kind"])
        q.complete(t["id"])
    assert order == ["stt", "notes", "quality"]                                       # ordine inderogabile
    assert q.enqueue("stt", "s", {"idx": 0}, dedupe_key="stt:s:0") is None          # 'once': mai rifatto dopo 'done'
    assert q.enqueue("notes", "s", {}, dedupe_key="n1", once=False) is not None     # i notes si possono ripetere se non attivi

    tid = q.enqueue("stt", "s", {}, dedupe_key="x", max_attempts=2)
    t = q.claim(("stt",))
    assert q.fail(t["id"], "e1") == "pending" and q.claim(("stt",)) is None          # backoff: non subito
    clock.t += 100
    t = q.claim(("stt",))
    assert q.fail(t["id"], "e2") == "failed"                                          # tentativi esauriti

    tid = q.enqueue("stt", "s", {}, dedupe_key="y")
    q.claim(("stt",))
    assert q.recover() == 1                                                           # arresto brusco: torna in coda
    assert q.claim(("stt",))["id"] == tid


def test_queue_lease_expiry_reclaims_running_task(tmp_path):
    app, clock = make_app(tmp_path)
    add_session(app.db)
    app.queue.enqueue("stt", "s", {}, dedupe_key="z")
    first = app.queue.claim()
    assert app.queue.claim() is None
    clock.t += app.settings.lease_s + 1
    assert app.queue.claim()["id"] == first["id"]


# ---------------- allowlist, modalità dati, quote ----------------
def _cloudflare_only(tmp_path, quota=None, secrets=lambda n: "acct:token"):
    cfg = mock_only_cfg()
    cfg["stage_chains"]["stt"] = ["cloudflare:@cf/openai/whisper-large-v3-turbo"]
    if quota is not None:
        cfg["providers"]["cloudflare"]["quota"] = quota
    return make_app(tmp_path, cfg=cfg, secrets=secrets)


class Spy:
    is_mock = False
    calls = 0

    def transcribe(self, *a, **k):
        Spy.calls += 1
        raise AssertionError("non doveva essere chiamato")


def test_quota_blocks_call_before_it_happens(tmp_path):
    app, _ = _cloudflare_only(tmp_path, quota={"neurons": 10})
    app.gateway.overrides[("cloudflare", "@cf/openai/whisper-large-v3-turbo")] = Spy()
    Spy.calls = 0
    with pytest.raises(Deferred):
        app.gateway.transcribe("x.wav", duration_s=45, start_s=0, language="en", prompt=None, session_id=None)
    assert Spy.calls == 0                                   # 45 s = 35 neuroni > 90% di 10: nessuna chiamata


def test_deny_by_default_unknown_provider_never_called(tmp_path):
    cfg = mock_only_cfg()
    cfg["stage_chains"]["stt"] = ["groq:whisper-large-v3", "paidco:model"]            # non in allowlist
    app, _ = make_app(tmp_path, cfg=cfg)
    with pytest.raises(Deferred):
        app.gateway.transcribe("x.wav", duration_s=5, start_s=0, language="en", prompt=None, session_id=None)


def test_mock_not_used_unless_enabled_and_real_mode_blocks_unapproved(tmp_path):
    from universityagent.config import Settings
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), settings=Settings(allow_mock=False))
    with pytest.raises(Deferred):
        app.gateway.transcribe("x.wav", duration_s=5, start_s=0, language="en", prompt=None, session_id=None)
    app2, _ = make_app(tmp_path / "b", cfg=mock_only_cfg(), settings=Settings(allow_mock=True, data_mode="real"))
    with pytest.raises(Deferred):                           # nessun provider è autorizzato per dati reali
        app2.gateway.transcribe("x.wav", duration_s=5, start_s=0, language="en", prompt=None, session_id=None)


def test_missing_credentials_means_unusable_not_error(tmp_path):
    app, _ = _cloudflare_only(tmp_path, secrets=lambda n: None)
    st = {(x["provider"], x["model"]): x for x in app.gateway.status()}
    assert st[("cloudflare", "@cf/openai/whisper-large-v3-turbo")]["reason"] == "credential missing"


def test_quota_counts_spend(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    app.gateway.transcribe(str(tone(tmp_path / "a.wav", 5)), duration_s=5, start_s=0, language="en", prompt=None, session_id=None)
    assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE ok=1 AND is_mock=1")["n"] == 1


# ---------------- appunti ----------------
def _session(app):
    cid = app.lessons.create_course("Test")
    sid = "s1"
    app.db.execute("INSERT INTO sessions(id,course_id) VALUES(?,?)", (sid, cid))
    return sid


def test_user_edits_are_never_overwritten(tmp_path):
    app, _ = make_app(tmp_path)
    sid = _session(app)
    app.notes.apply_ops(sid, [{"op": "add", "heading": "A", "markdown": "ai text"}], base_version=0)
    bid = app.notes.blocks(sid)[0]["id"]
    app.notes.user_edit(sid, bid, "my own text")
    out = app.notes.apply_ops(sid, [{"op": "update", "block_id": bid, "markdown": "AI tries"},
                                    {"op": "append", "block_id": bid, "markdown": "more"}], base_version=app.notes.version(sid))
    assert out["applied"] == 0 and len(out["rejected"]) == 2
    assert app.notes.blocks(sid)[0]["markdown"] == "my own text"


def test_stale_version_is_rejected(tmp_path):
    app, _ = make_app(tmp_path)
    sid = _session(app)
    app.notes.apply_ops(sid, [{"op": "add", "heading": "A", "markdown": "x"}], base_version=0)
    with pytest.raises(StaleVersion):
        app.notes.apply_ops(sid, [{"op": "add", "heading": "B", "markdown": "y"}], base_version=0)
    assert len(app.notes.blocks(sid)) == 1


def test_concurrent_writers_never_lose_updates(tmp_path):
    app, _ = make_app(tmp_path)
    sid = _session(app)
    done = []

    def writer(n):
        for _ in range(200):
            try:
                app.notes.apply_ops(sid, [{"op": "add", "heading": f"h{n}", "markdown": "x"}],
                                    base_version=app.notes.version(sid))
                done.append(n)
                return
            except StaleVersion:
                continue
    threads = [threading.Thread(target=writer, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(done) == 6 and len(app.notes.blocks(sid)) == 6 and app.notes.version(sid) == 6


def test_markdown_export_flags_mock_and_uncertain(tmp_path):
    app, _ = make_app(tmp_path)
    sid = _session(app)
    app.notes.apply_ops(sid, [{"op": "add", "heading": "Topic", "markdown": "text $x^2$", "uncertain": True}],
                        base_version=0, is_mock=True)
    md = app.notes.render_markdown(sid, "Title")
    assert md.startswith("# Title") and "[MOCK]" in md and "Uncertain" in md and "$x^2$" in md
