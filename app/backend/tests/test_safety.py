"""Cancello di fatturazione Gemini, contabilità dei Neurons Cloudflare, stati dei task, migrazioni, credenziali.

Tutto con provider FINTI e rete chiusa (vedi conftest.py): nessun test di questo file prova un provider reale.
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time

import pytest
import requests

from helpers import Clock, add_session, make_app, mock_only_cfg
from universityagent import secrets_store
from universityagent.config import load_provider_config
from universityagent.db import SCHEMA, Database
from universityagent.gateway import Deferred
from universityagent.neurons import NeuronQuota, QuotaBlocked, account_fingerprint
from universityagent.prefs import Prefs
from universityagent.providers import gate
from universityagent.providers.base import ChatResult, ProviderError, QuotaExhausted, Segment, SttResult
from universityagent.providers.check import check_gemini
from universityagent.providers.http import GeminiChat, GeminiStt
from universityagent.taskqueue import TaskQueue, display_status

KEY = "AIza" + "x" * 35
CF_ACCOUNT, CF_TOKEN = "a1b2c3d4" * 4, "tok_" + "Z9" * 20
CF = f"{CF_ACCOUNT}:{CF_TOKEN}"
WHISPER, GPT, GEMMA = "@cf/openai/whisper-large-v3-turbo", "@cf/openai/gpt-oss-120b", "@cf/google/gemma-4-26b-a4b-it"
MISTRAL = "@cf/mistralai/mistral-small-3.1-24b-instruct"


# ====================================================================== rete chiusa
def test_test_network_is_closed():
    with pytest.raises(Exception):
        requests.get("https://api.cloudflare.com/client/v4/user/tokens/verify", timeout=2)


# ====================================================================== cancello Gemini
def test_gate_is_closed_by_default_even_with_a_valid_looking_key():
    secrets_store.set_secret("gemini", KEY)
    st = gate.status()
    assert st["open"] is False and st["message"] == "Gemini unavailable – billing verification required"
    with pytest.raises(gate.BillingGateClosed):
        gate.assert_gemini_allowed()


def test_every_gemini_path_is_blocked_when_the_gate_is_closed():
    secrets_store.set_secret("gemini", KEY)
    with pytest.raises(gate.BillingGateClosed):                                  # adapter usato direttamente
        GeminiChat("gemini-3.5-flash-lite", lambda: KEY).chat([{"role": "user", "content": "hi"}])
    with pytest.raises(gate.BillingGateClosed):
        GeminiStt("gemini-3.5-transcribe", lambda: KEY).transcribe("x.wav", language="en")
    with pytest.raises(gate.BillingGateClosed):                                  # qualsiasi richiesta HTTP verso Google
        gate.guarded_session().get("https://generativelanguage.googleapis.com/v1beta/models")
    out = check_gemini()                                                         # nemmeno il controllo della chiave
    assert out["ok"] is False and out["gate_closed"] is True and "No request was sent" in out["detail"]


def test_router_never_uses_gemini_while_closed_and_recommended_profile_falls_to_cloudflare(tmp_path):
    cfg = load_provider_config()
    seen = []

    class CfVision:
        is_mock = False
        supports_vision = True
        last: dict = {}

        def chat(self, messages, **kw):
            seen.append("cloudflare")
            self.last = {"http": 200, "usage": {"neurons": 5.0}}
            return ChatResult("{}", 10, 5)

    class Boom:
        is_mock = False
        last: dict = {}

        def chat(self, *a, **k):
            raise AssertionError("Gemini must never be called while the billing gate is closed")

    class CfText(CfVision):
        pass

    ov = {("cloudflare", GEMMA): CfVision(), ("cloudflare", GPT): CfText(), ("cloudflare", MISTRAL): CfText()} | \
         {("gemini", m): Boom() for m in cfg["providers"]["gemini"]["models"]}
    app, _ = make_app(tmp_path, cfg=cfg, secrets=lambda n: KEY if n == "gemini" else CF, overrides=ov)
    assert app.gateway.registry.profile == "best"        # Best Settings es el perfil por defecto (Phase 4 correction)
    st = {(x["provider"], x["model"]): x for x in app.gateway.status()}
    assert all(x["reason"] == gate.MESSAGE for (p, _), x in st.items() if p == "gemini")
    res, p, m, _ = app.gateway.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"img"])
    assert (p, m) == ("cloudflare", GEMMA) and seen == ["cloudflare"]
    res, p, m, _ = app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None)
    assert (p, m) == ("cloudflare", GPT)                                         # Best: GPT-OSS è il primo della catena di Quality (scelta dell'utente 2026-12-04); Gemma 31B (chiuso) salta
    assert "cloudflare" in seen and app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE model=?", (GPT,))["n"] == 1
    assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE provider='gemini'")["n"] == 0
    assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE fallback_from IS NOT NULL")["n"] == 0   # non è un "fallback"
    assert app.gateway.routing()["gates"]["gemini"]["open"] is False


def test_gate_opens_only_with_declaration_tied_to_the_key_and_closes_when_it_changes():
    with pytest.raises(ValueError):                                              # senza chiave
        gate.open_gate("proj", gate.CONFIRM_PHRASE)
    secrets_store.set_secret("gemini", KEY)
    with pytest.raises(ValueError):
        gate.open_gate("proj", "yes")
    with pytest.raises(ValueError):
        gate.open_gate("  ", gate.CONFIRM_PHRASE)
    assert gate.open_gate("My clean project", gate.CONFIRM_PHRASE)["open"] is True
    assert gate.is_open()
    secrets_store.set_secret("gemini", KEY[:-1] + "Q")                           # chiave diversa = progetto diverso
    assert gate.status()["open"] is False and gate.status()["reason"] == "key_changed"
    secrets_store.set_secret("gemini", KEY)                                      # la stessa chiave di prima riapre
    assert gate.is_open()
    assert gate.status(now=time.time() + 31 * 86400)["reason"] == "attestation_expired"
    gate.close_gate()
    assert not gate.is_open()


def test_gate_fails_closed_on_corrupt_or_missing_state():
    secrets_store.set_secret("gemini", KEY)
    gate.open_gate("p", gate.CONFIRM_PHRASE)
    gate.state_path().write_text("{ not json", encoding="utf-8")
    assert gate.is_open() is False
    gate.state_path().unlink()
    assert gate.is_open() is False
    gate.state_path().write_text('["open"]', encoding="utf-8")
    assert gate.is_open() is False


def test_gate_state_never_contains_the_key():
    secrets_store.set_secret("gemini", KEY)
    gate.open_gate("p", gate.CONFIRM_PHRASE)
    assert KEY not in gate.state_path().read_text(encoding="utf-8")


# ====================================================================== Neurons: registro, soglie, prenotazioni
def make_quota(tmp_path, alloc=10000.0, acct="acct-1", policy=None, db=None, clock=None):
    db = db or Database(tmp_path / "q.db")
    clock = clock or Clock()
    add_session(db, "S")                       # migrazione 6: il registro punta a task e lezioni reali (altrimenti NULL)
    for tid in range(1, 21):
        db.execute("INSERT OR IGNORE INTO tasks(id,session_id,kind,priority,created_at,updated_at) VALUES(?,'S','stt',1,0,0)",
                   (tid,))
    return NeuronQuota(db, alloc, policy, clock, account_id=lambda: acct, prefs=Prefs(tmp_path)), db, clock


def spend(q, amount, *, stage="notes", agent="writing", task_id=None, attempt=None, seq=None, measured=True):
    r = q.reserve(stage=stage, model=GPT, amount=amount, basis="tokens_estimated", agent=agent, task_id=task_id,
                  attempt=attempt, seq=seq)
    return q.commit(r, measured=amount if measured else None)


def test_thresholds_75_80_85(tmp_path):
    q, _, _ = make_quota(tmp_path)
    spend(q, 7400)
    assert q.snapshot()["status"] == "ok"
    spend(q, 200)                                                                # 76%
    assert q.snapshot()["status"] == "warning"
    spend(q, 400)                                                                # 80%: lavoro non essenziale in pausa
    snap = q.snapshot()
    assert snap["status"] == "discretionary_stopped" and snap["percent"] == 80.0
    for stage, agent in (("quality", "quality"), ("notes", "correction"), ("vision", "vision")):
        with pytest.raises(QuotaBlocked):
            q.reserve(stage=stage, model=GPT, amount=10, basis="x", agent=agent)
    r = q.reserve(stage="notes", model=GPT, amount=200, basis="x", agent="writing")   # scrittura e trascrizione continuano
    q.commit(r, measured=200)                                                    # 82%
    r = q.reserve(stage="stt", model=WHISPER, amount=300, basis="x", agent="audio")
    q.commit(r, measured=300)                                                    # 85%
    assert q.snapshot()["status"] == "blocked"
    with pytest.raises(QuotaBlocked):
        q.reserve(stage="stt", model=WHISPER, amount=1, basis="x", agent="audio")
    assert q.snapshot()["remaining_before_stop"] == 0.0


def test_projected_request_that_would_cross_the_limit_is_not_dispatched(tmp_path):
    q, _, _ = make_quota(tmp_path)
    spend(q, 8400)
    with pytest.raises(QuotaBlocked) as e:
        q.reserve(stage="stt", model=WHISPER, amount=150, basis="x", agent="audio")      # 8400 + 150 > 8500
    assert e.value.hard and e.value.wait_s > 3600                                 # fino alla mezzanotte UTC
    q.reserve(stage="stt", model=WHISPER, amount=90, basis="x", agent="audio")           # 8490: passa


def test_stage_ceiling_is_still_honoured_and_thresholds_are_configurable(tmp_path):
    q, _, _ = make_quota(tmp_path)
    spend(q, 6000)
    with pytest.raises(QuotaBlocked):
        q.reserve(stage="quality", model=GPT, amount=100, basis="x", agent="quality", ceiling=0.6)
    q.set_thresholds(0.5, 0.6, 0.7)
    with pytest.raises(QuotaBlocked):
        q.reserve(stage="notes", model=GPT, amount=1100, basis="x", agent="writing")      # 7100 > 70%
    for bad in ((0.9, 0.8, 0.85), (0.5, 0.7, 0.97), (0.01, 0.5, 0.6)):
        with pytest.raises(ValueError):
            q.set_thresholds(*bad)


def test_concurrent_reservations_never_exceed_the_limit(tmp_path):
    q, db, _ = make_quota(tmp_path, alloc=1000.0)
    ok, blocked, held = [], [], []

    def worker():
        try:
            held.append(q.reserve(stage="notes", model=GPT, amount=100, basis="x", agent="writing"))
            ok.append(1)
        except QuotaBlocked:
            blocked.append(1)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(ok) == 8 and len(blocked) == 12                                    # 85% di 1000 = 8 richieste da 100
    assert q.snapshot()["reserved"] == 800.0
    q.release(held[0])                                                            # una prenotazione rilasciata libera spazio
    q.reserve(stage="notes", model=GPT, amount=100, basis="x", agent="writing")


def test_blocked_only_by_reservations_retries_soon_not_at_midnight(tmp_path):
    q, _, _ = make_quota(tmp_path, alloc=1000.0)
    q.reserve(stage="notes", model=GPT, amount=800, basis="x", agent="writing")
    with pytest.raises(QuotaBlocked) as e:
        q.reserve(stage="notes", model=GPT, amount=100, basis="x", agent="writing")
    assert e.value.wait_s <= 20 and not e.value.hard


def test_measured_estimated_unknown_are_kept_apart(tmp_path):
    q, _, _ = make_quota(tmp_path)
    spend(q, 12.5, measured=True)
    r = q.reserve(stage="notes", model=GPT, amount=50, basis="tokens_estimated", agent="writing")
    out = q.commit(r, measured=None, tokens=(1000, 500), mcfg={"cost": {"neurons_per_m_in": 31818, "neurons_per_m_out": 68182}})
    assert out["source"] == "estimated" and out["basis"] == "tokens_reported"
    r = q.reserve(stage="notes", model=GPT, amount=40, basis="tokens_estimated", agent="writing")
    assert q.commit(r, measured=None)["basis"] == "tokens_estimated"            # nessun dato: resta la stima prenotata
    r = q.reserve(stage="notes", model=GPT, amount=40, basis="x", agent="writing")
    q.fail(r, "rejected")
    s = q.snapshot()
    assert s["measured"] == 12.5 and s["unknown_calls"] == 1
    assert s["estimated"] == pytest.approx(out["amount"] + 40, abs=0.1) and s["used"] == pytest.approx(12.5 + s["estimated"], abs=0.1)
    assert s["calls_by_source"] == {"measured": 1, "estimated": 2, "unknown": 1}


def test_retry_after_unconfirmed_failure_is_not_counted_twice_and_commit_is_idempotent(tmp_path):
    q, _, _ = make_quota(tmp_path)
    r1 = q.reserve(stage="stt", model=WHISPER, amount=40, basis="audio_seconds", agent="audio", task_id=7, attempt=1, seq=1)
    q.fail(r1, "unconfirmed")                                                    # timeout: forse ha consumato
    assert q.snapshot()["used"] == 40.0
    r2 = q.reserve(stage="stt", model=WHISPER, amount=40, basis="audio_seconds", agent="audio", task_id=7, attempt=2, seq=1)
    q.commit(r2, measured=None)
    assert q.snapshot()["used"] == 40.0                                          # il primo tentativo non si somma
    q.commit(r2, measured=None)                                                  # secondo commit dello stesso tentativo: ignorato
    assert q.snapshot()["used"] == 40.0
    spend(q, 25, task_id=7, attempt=2, seq=2)                                    # un'altra chiamata VERA dello stesso task
    assert q.snapshot()["used"] == 65.0


def test_interrupted_requests_are_recovered_conservatively_and_superseded_by_the_retry(tmp_path):
    q, db, clock = make_quota(tmp_path)
    q.reserve(stage="stt", model=WHISPER, amount=40, basis="audio_seconds", agent="audio", task_id=9, attempt=1, seq=1)
    assert q.snapshot()["reserved"] == 40.0
    q2 = NeuronQuota(db, 10000, None, clock, account_id=lambda: "acct-1", prefs=Prefs(tmp_path))
    assert q2.recover() == 1                                                     # riavvio dopo un arresto brusco
    s = q2.snapshot()
    assert s["reserved"] == 0 and s["estimated"] == 40.0
    r = q2.reserve(stage="stt", model=WHISPER, amount=40, basis="audio_seconds", agent="audio", task_id=9, attempt=2, seq=1)
    q2.commit(r, measured=30.0)
    s = q2.snapshot()
    assert s["used"] == 30.0 and s["measured"] == 30.0 and s["estimated"] == 0.0


def test_expired_reservations_stop_counting(tmp_path):
    q, _, clock = make_quota(tmp_path, alloc=1000.0)
    q.reserve(stage="notes", model=GPT, amount=800, basis="x", agent="writing")
    clock.t += 601
    assert q.snapshot()["reserved"] == 0.0
    q.reserve(stage="notes", model=GPT, amount=800, basis="x", agent="writing")


def test_exhaustion_reported_by_provider_brings_the_count_to_100_percent(tmp_path):
    q, _, _ = make_quota(tmp_path)
    spend(q, 3000)
    r = q.reserve(stage="notes", model=GPT, amount=100, basis="x", agent="writing")
    q.fail(r, "exhausted")
    s = q.snapshot()
    assert s["status"] == "exhausted" and s["used"] == 10000.0 and s["percent"] == 100.0
    with pytest.raises(QuotaBlocked):
        q.reserve(stage="stt", model=WHISPER, amount=1, basis="x", agent="audio")


def test_daily_reset_at_utc_midnight_and_independent_accounts(tmp_path):
    q, db, clock = make_quota(tmp_path)
    spend(q, 8000)
    other = NeuronQuota(db, 10000, None, clock, account_id=lambda: "acct-2", prefs=Prefs(tmp_path))
    assert other.snapshot()["used"] == 0.0                                       # un altro account non condivide il conteggio
    snap = q.snapshot()
    assert snap["timezone"] == "UTC" and snap["resets_at"].endswith("T00:00:00+00:00") and snap["resets_in_s"] <= 86400
    clock.t += snap["resets_in_s"] + 1                                           # oltre la mezzanotte UTC
    assert q.snapshot()["used"] == 0.0 and q.snapshot()["status"] == "ok"
    assert account_fingerprint("acct-1") != account_fingerprint("acct-2")
    blob = b"".join(p.read_bytes() for p in tmp_path.glob("q.db*"))              # file principale + WAL
    assert b"acct-1" not in blob                                                 # l'Account ID in chiaro non va nel database


def test_plan_confirmation_can_only_lower_the_allocation(tmp_path):
    q, _, _ = make_quota(tmp_path)
    assert q.snapshot()["plan_confirmed"] is False and q.snapshot()["allocation"] == 10000.0   # tetto prudente
    q.confirm_plan(True, 5000)
    s = q.snapshot()
    assert s["plan_confirmed"] and s["allocation"] == 5000.0
    with pytest.raises(ValueError):
        q.confirm_plan(True, 20000)                                              # oltre i Neurons gratuiti si pagherebbe
    assert q.estimate("notes", {}, 1000)[1] == "fallback_unknown_cost"           # un costo ignoto non è mai "gratis"
    assert q.estimate("notes", {}, 1000)[0] > 0


# ====================================================================== Neurons attraverso il Gateway
class CfStt:
    is_mock = False

    def __init__(self, raises=None, last=None):
        self.raises, self.calls, self.last, self._last = raises, 0, {}, last

    def transcribe(self, path, *, language, prompt=None, start_s=0.0, duration_s=None):
        self.calls += 1
        if self.raises:
            self.last = self._last if self._last is not None else {}
            raise self.raises
        self.last = {"http": 200}                                                # Whisper non restituisce i Neurons
        return SttResult([Segment(0.0, 1.0, "hello")], "en", duration_s or 0)


class CfChat:
    is_mock = False
    supports_vision = True

    def __init__(self, neurons=None, raises=None, last=None):
        self.neurons, self.raises, self.calls, self.last, self._last = neurons, raises, 0, {}, last

    def chat(self, messages, *, json_mode=False, max_tokens=4000, temperature=0.2, images=None):
        self.calls += 1
        if self.raises:
            self.last = self._last if self._last is not None else {}
            raise self.raises
        usage = {"prompt_tokens": 200, "completion_tokens": 100}
        if self.neurons is not None:
            usage["neurons"] = self.neurons
        self.last = {"http": 200, "usage": usage}
        return ChatResult("{}", 200, 100)


def cf_app(tmp_path, ov, alloc=None):
    cfg = mock_only_cfg()
    cfg["stage_chains"].update({"stt": [f"cloudflare:{WHISPER}"], "notes": [f"cloudflare:{GPT}"],
                                "quality": [f"cloudflare:{GPT}"], "vision": [f"cloudflare:{GEMMA}"]})
    if alloc:
        cfg["providers"]["cloudflare"]["quota"] = {"neurons": alloc}
    return make_app(tmp_path, cfg=cfg, secrets=lambda n: CF if n == "cloudflare" else None, overrides=ov)


def ledger(app):
    return [dict(r) for r in app.db.query("SELECT * FROM usage_ledger ORDER BY id")]


def test_gateway_records_measured_when_provider_reports_neurons_and_estimate_otherwise(tmp_path):
    chat, stt = CfChat(neurons=12.5), CfStt()
    app, _ = cf_app(tmp_path, {("cloudflare", GPT): chat, ("cloudflare", WHISPER): stt})
    app.gateway.chat("notes", [{"role": "user", "content": "hello"}], session_id=None)
    app.gateway.transcribe("x.wav", duration_s=45, start_s=0, language="en", prompt=None, session_id=None)
    rows = ledger(app)
    assert [(r["source"], r["basis"]) for r in rows] == [("measured", "usage.neurons"), ("estimated", "audio_seconds")]
    assert rows[0]["amount"] == 12.5 and rows[1]["amount"] == pytest.approx(45 / 60 * 46.63 * 1.10, rel=1e-3)
    snap = app.metered["cloudflare"].snapshot()
    assert snap["measured"] == 12.5 and snap["estimated"] == pytest.approx(rows[1]["amount"], abs=0.1)
    assert rows[0]["account"] == account_fingerprint(CF_ACCOUNT) and CF_ACCOUNT not in str(rows)
    assert app.db.one("SELECT COUNT(*) n FROM usage_reservations")["n"] == 0     # nessuna prenotazione dimenticata


def test_gateway_blocks_before_the_call_and_task_waits_for_quota(tmp_path):
    stt = CfStt()
    app, _ = cf_app(tmp_path, {("cloudflare", WHISPER): stt}, alloc=30)          # 45 s costano ~38 Neurons > 85% di 30
    with pytest.raises(Deferred) as e:
        app.gateway.transcribe("x.wav", duration_s=45, start_s=0, language="en", prompt=None, session_id=None)
    assert e.value.code == "quota" and "Waiting for provider quota" in e.value.reason and stt.calls == 0
    assert ledger(app) == [] and app.db.one("SELECT COUNT(*) n FROM usage_reservations")["n"] == 0


def test_gateway_failure_classification_rejected_unconfirmed_and_exhausted(tmp_path):
    bad_request = CfChat(raises=ProviderError("HTTP 400: bad", retryable=False), last={"http": 400})
    timeout = CfChat(raises=ProviderError("rete: ReadTimeout"), last={"error": "ReadTimeout"})
    app, _ = cf_app(tmp_path, {("cloudflare", GPT): bad_request})
    with pytest.raises(ProviderError):
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    app.gateway.overrides[("cloudflare", GPT)] = timeout
    with pytest.raises(ProviderError):
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    rows = ledger(app)
    assert (rows[0]["source"], rows[0]["amount"], rows[0]["ok"]) == ("unknown", 0.0, 0)          # rifiutata: non eseguita
    assert (rows[1]["source"], rows[1]["basis"], rows[1]["ok"]) == ("estimated", "unconfirmed_failure", 0)
    assert rows[1]["amount"] > 0                                                 # incerta: mai considerata gratuita
    app.gateway.overrides[("cloudflare", GPT)] = CfChat(raises=QuotaExhausted("daily free allocation"), last={"http": 429})
    with pytest.raises(Deferred) as e:                                           # esaurita: stesso giro, nessun altro modello
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    assert e.value.code == "quota"
    assert app.metered["cloudflare"].snapshot()["status"] == "exhausted"
    with pytest.raises(Deferred):                                                # e da lì in poi non parte più nulla
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)


def test_failed_response_that_still_reports_neurons_is_counted_as_measured(tmp_path):
    empty = CfChat(raises=ProviderError("risposta vuota (finish_reason=length)"), last={"http": 200, "usage": {"neurons": 77.0}})
    app, _ = cf_app(tmp_path, {("cloudflare", GPT): empty})
    with pytest.raises(ProviderError):
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    r = ledger(app)[0]
    assert (r["source"], r["amount"], r["ok"]) == ("measured", 77.0, 0)


def test_quality_pauses_at_80_percent_but_notes_and_transcription_continue(tmp_path):
    chat, stt = CfChat(neurons=10), CfStt()
    app, _ = cf_app(tmp_path, {("cloudflare", GPT): chat, ("cloudflare", WHISPER): stt})
    q = app.metered["cloudflare"]
    spend(q, 8050)                                                               # 80,5% di 10.000
    assert q.snapshot()["status"] == "discretionary_stopped"
    from universityagent.gateway import CURRENT_TASK
    tok = CURRENT_TASK.set({"task_id": None, "agent": "quality", "attempt": 1, "seq": 0})
    try:
        with pytest.raises(Deferred) as e:
            app.gateway.chat("quality", [{"role": "user", "content": "review"}], session_id=None)
        assert e.value.code == "quota" and chat.calls == 0
    finally:
        CURRENT_TASK.reset(tok)
    app.gateway.chat("notes", [{"role": "user", "content": "write"}], session_id=None)          # la scrittura passa
    app.gateway.transcribe("x.wav", duration_s=5, start_s=0, language="en", prompt=None, session_id=None)
    assert chat.calls == 1 and stt.calls == 1


def test_rejected_credential_is_not_retried_until_replaced(tmp_path):
    denied = CfChat(raises=ProviderError("HTTP 401: accesso negato", retryable=False), last={"http": 401})
    app, _ = cf_app(tmp_path, {("cloudflare", GPT): denied})
    with pytest.raises(ProviderError):
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    assert denied.calls == 1
    assert "rejected" in app.gateway.why_unusable("cloudflare", GPT, "notes")
    with pytest.raises(Deferred):
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    assert denied.calls == 1                                                     # nessuna richiesta ripetuta con la stessa chiave
    app.gateway.secrets = lambda n: CF.replace(CF_TOKEN, "tok_NEW" + "Q" * 20) if n == "cloudflare" else None
    assert app.gateway.why_unusable("cloudflare", GPT, "notes") is None          # credenziale sostituita: di nuovo valida


# ====================================================================== coda: esiti, stati, trigger
def make_queue(tmp_path):
    db, clock = Database(tmp_path / "t.db"), Clock()
    add_session(db)
    return TaskQueue(db, clock, lease_s=100.0), db, clock


def test_late_result_of_a_reclaimed_attempt_is_ignored(tmp_path):
    q, db, clock = make_queue(tmp_path)
    tid = q.enqueue("stt", "s", {}, dedupe_key="k")
    first = q.claim()
    clock.t += 101                                                               # lease scaduta
    second = q.claim()
    assert second["id"] == tid and second["attempts"] == first["attempts"] + 1
    assert q.complete(tid, first["attempts"]) is False                           # il vecchio worker non può chiudere
    assert q.fail(tid, "late failure", attempt=first["attempts"]) == "running"
    assert q.complete(tid, second["attempts"]) is True
    assert q.complete(tid, second["attempts"]) is False                          # nemmeno una seconda volta
    assert db.one("SELECT state FROM tasks WHERE id=?", (tid,))["state"] == "done"


def test_completed_and_cancelled_tasks_never_return_to_pending(tmp_path):
    q, db, clock = make_queue(tmp_path)
    done = q.enqueue("stt", "s", {}, dedupe_key="d")
    q.claim()
    q.complete(done)
    assert q.fail(done, "x") == "done"
    q.defer(done, 5, "x")
    assert db.one("SELECT state FROM tasks WHERE id=?", (done,))["state"] == "done"
    with pytest.raises(sqlite3.DatabaseError):                                   # nemmeno con una UPDATE diretta
        db.execute("UPDATE tasks SET state='pending' WHERE id=?", (done,))
    gone = q.enqueue("notes", "s", {}, dedupe_key="c")
    q.claim()
    q.cancel(gone)
    q.defer(gone, 5, "quota", "quota")                                           # un Deferred tardivo non resuscita un task annullato
    assert db.one("SELECT state FROM tasks WHERE id=?", (gone,))["state"] == "cancelled"
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("INSERT INTO tasks(kind,priority,state,created_at,updated_at) VALUES('x',1,'weird',0,0)")


def test_failed_tasks_stay_recoverable_and_statuses_are_readable(tmp_path):
    q, db, clock = make_queue(tmp_path)
    tid = q.enqueue("stt", "s", {}, dedupe_key="f", max_attempts=1)
    t = q.claim()
    assert q.fail(tid, "boom", attempt=t["attempts"]) == "failed"
    assert q.retry_failed(tid) is True and q.retry_failed(tid) is False
    db.execute("UPDATE tasks SET max_attempts=5 WHERE id=?", (tid,))
    row = db.one("SELECT state,attempts FROM tasks WHERE id=?", (tid,))
    assert (row["state"], row["attempts"]) == ("pending", 0)
    t = q.claim()
    q.defer(tid, 60, "Waiting for provider quota", "quota", t["attempts"])
    tr = q.trace("s")[0]
    assert (tr["status"], tr["status_label"]) == ("waiting_for_quota", "Waiting for provider quota")
    assert q.waiting("s") == {"quota": 1}
    clock.t += 61
    t = q.claim()
    q.defer(tid, 60, "no provider", "provider", t["attempts"])
    assert q.trace("s")[0]["status"] == "waiting_for_provider"
    clock.t += 61
    q.claim()
    q.fail(tid, "e", retry_in=5)
    assert q.trace("s")[0]["status"] == "retrying"
    assert [display_status(*x) for x in (("done", None), ("failed", None), ("cancelled", None), ("running", None),
                                         ("pending", None))] == ["completed", "failed", "cancelled", "running", "pending"]


def test_recover_returns_running_tasks_to_the_queue_with_a_retry_status(tmp_path):
    q, db, clock = make_queue(tmp_path)
    tid = q.enqueue("stt", "s", {}, dedupe_key="r")
    q.claim()
    assert q.recover() == 1
    row = db.one("SELECT state,wait_reason FROM tasks WHERE id=?", (tid,))
    assert (row["state"], row["wait_reason"]) == ("pending", "retry")
    assert q.claim()["id"] == tid


# ====================================================================== sessione: mai "completata" con lavoro richiesto in coda
def test_session_is_not_completed_while_required_work_waits(tmp_path):
    from PIL import Image
    cfg = mock_only_cfg()
    cfg["stage_chains"]["vision"] = ["gemini:gemini-3.5-flash-lite"]             # cancello chiuso: nessun modello utilizzabile
    app, clock = make_app(tmp_path, cfg=cfg, secrets=lambda n: KEY if n == "gemini" else None)
    cid = app.lessons.create_course("C")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('S',?,'t','processing')", (cid,))
    img = tmp_path / "i.png"
    Image.new("RGB", (40, 40), "white").save(img)
    app.lessons.add_image("S", str(img), stage=False)
    app.queue.enqueue("finalize", "S", {}, dedupe_key="finalize:S", max_attempts=50)
    for _ in range(6):
        while app.orchestrator.run_once():
            pass
        clock.t += 120
    st = app.lessons.status("S")
    assert st["state"] == "processing" and st["completeness"]["required_pending"] == 1
    assert st["wait_label"] == "Waiting for provider" and st["agents"]["vision"]["wait"] == "waiting_for_provider"
    vid = app.db.one("SELECT id FROM tasks WHERE kind='vision'")["id"]
    assert app.queue.cancel(vid, "cancelled by the user")                        # scelta esplicita dell'utente, mai silenziosa
    for _ in range(6):
        while app.orchestrator.run_once():
            pass
        clock.t += 120
    assert app.lessons.status("S")["state"] == "completed"


# ====================================================================== database: migrazioni, backup, audit
def _legacy_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO courses(name) VALUES('Physics')")
    conn.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('old',1,'Old lesson','completed')")
    conn.execute("INSERT INTO notes_blocks(id,session_id,position,heading,markdown) VALUES('b1','old',1,'H','my text')")
    conn.execute("INSERT INTO tasks(session_id,kind,priority,created_at,updated_at,state) VALUES('old','stt',1,0,0,'done')")
    conn.commit()
    conn.close()


def test_migration_of_an_existing_database_backs_up_first_and_keeps_every_row(tmp_path):
    path = tmp_path / "data" / "universityagent.db"
    path.parent.mkdir()
    _legacy_db(path)
    db = Database(path)
    assert db.last_backup and db.last_backup.exists() and db.last_backup.parent.name == "backups"
    assert db.last_backup.name.endswith("_pre-migration.db")
    with sqlite3.connect(db.last_backup) as b:                                   # la copia è lo stato PRIMA delle migrazioni
        assert b.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
        assert "wait_reason" not in {r[1] for r in b.execute("PRAGMA table_info(tasks)")}
    assert [r["version"] for r in db.query("SELECT version FROM schema_migrations ORDER BY 1")] == list(range(1, 13))
    assert db.one("SELECT markdown FROM notes_blocks WHERE id='b1'")["markdown"] == "my text"
    assert db.one("SELECT state FROM tasks")["state"] == "done"
    cols = {r["name"] for r in db.query("PRAGMA table_info(tasks)")}
    assert {"wait_reason", "parent_id", "finished_at"} <= cols
    again = Database(path)                                                       # idempotente: nessuna nuova migrazione né copia
    assert again.last_backup is None


def test_fresh_database_needs_no_backup_and_audit_is_clean_and_read_only(tmp_path):
    from universityagent.dbaudit import audit
    db = Database(tmp_path / "fresh.db")
    assert db.last_backup is None
    db.execute("INSERT INTO courses(name) VALUES('C')")
    before = hashlib.sha256(db.path.read_bytes()).hexdigest()
    res = audit(db.path)
    assert res["ok"] is True and res["integrity_check"] == ["ok"] and res["foreign_key_check"] == []
    assert res["migrations"]["applied"] == list(range(1, 13))
    assert hashlib.sha256(db.path.read_bytes()).hexdigest() == before            # l'audit non scrive nulla


def test_audit_detects_orphans_duplicates_and_inconsistent_states(tmp_path):
    """Con le chiavi esterne attive gli orfani non si creano più: per provare l'audit li forziamo con foreign_keys=OFF."""
    from universityagent.dbaudit import audit
    db = Database(tmp_path / "bad.db")
    db.execute("INSERT INTO sessions(id,title,state) VALUES('S','t','completed')")
    conn = db.connect()
    conn.execute("PRAGMA foreign_keys=OFF")
    for sql in (
        "INSERT INTO tasks(session_id,kind,priority,created_at,updated_at,state,parent_id) VALUES('ghost','stt',1,0,0,'pending',999)",
        "INSERT INTO tasks(session_id,kind,priority,created_at,updated_at,state) VALUES('S','notes',2,0,0,'pending')",
        "INSERT INTO tasks(session_id,kind,priority,created_at,updated_at,state,dedupe_key) VALUES('S','vision',3,0,0,'pending','d')",
        "INSERT INTO tasks(session_id,kind,priority,created_at,updated_at,state,dedupe_key) VALUES('S','vision',3,0,0,'running','d')"):
        conn.execute(sql)
    conn.close()
    res = audit(db.path)
    codes = {p["code"] for p in res["problems"]}
    assert {"orphan_tasks", "bad_parent", "duplicate_active_tasks", "completed_with_required_tasks_pending",
            "foreign_key_check"} <= codes
    assert res["ok"] is False


def test_foreign_keys_are_enforced_and_history_survives(tmp_path):
    db = Database(tmp_path / "fk.db")
    with pytest.raises(sqlite3.IntegrityError):                                   # nessun task per una lezione che non esiste
        db.execute("INSERT INTO tasks(session_id,kind,priority,created_at,updated_at) VALUES('ghost','stt',1,0,0)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO notes_log(session_id,op,result,by) VALUES('ghost','add','applied','w')")
    add_session(db, "S")
    t = db.execute("INSERT INTO tasks(session_id,kind,priority,created_at,updated_at) VALUES('S','stt',1,0,0)")
    db.execute("INSERT INTO usage_ledger(provider,account,day,ts,model,session_id,task_id,amount,source,basis,call_key)"
               " VALUES('cloudflare','a','2026-12-02',1,'m','S',?,12.5,'measured','usage.neurons','k1')", (t,))
    db.execute("INSERT INTO provider_calls(ts,session_id,provider,model,stage,ok,task_id) VALUES(1,'S','cloudflare','m','stt',1,?)", (t,))
    with pytest.raises(sqlite3.IntegrityError):                                   # una lezione con storia non si cancella
        db.execute("DELETE FROM sessions WHERE id='S'")
    db.execute("DELETE FROM tasks WHERE id=?", (t,))                              # cancellare un task NON cancella il consumo
    row = db.one("SELECT amount, task_id, session_id FROM usage_ledger WHERE call_key='k1'")
    assert row["amount"] == 12.5 and row["task_id"] is None and row["session_id"] == "S"
    assert db.one("SELECT task_id FROM provider_calls")["task_id"] is None
    # i registri non perdono righe per un riferimento sconosciuto: diventa NULL
    db.event("no-such-session", "info", "x")
    assert db.one("SELECT session_id FROM events ORDER BY id DESC")["session_id"] is None
    # indici attesi
    idx = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_tasks_session", "ix_tasks_parent", "ix_calls_task", "ix_ledger_session", "ix_findings_block"} <= idx
    # trigger ricreati dopo la ricostruzione di `tasks`
    trg = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"trg_tasks_state_insert", "trg_tasks_state_update", "trg_tasks_no_reopen"} <= trg


def test_migration_6_keeps_rows_clears_orphans_and_refuses_unsafe_cases(tmp_path):
    path = tmp_path / "d" / "universityagent.db"
    path.parent.mkdir()
    _legacy_db(path)
    c = sqlite3.connect(path)
    c.execute("INSERT INTO tasks(session_id,kind,priority,created_at,updated_at,state) VALUES('ghost','notes',2,0,0,'pending')")
    c.execute("INSERT INTO events(ts,session_id,level,message) VALUES(1,'ghost','info','m')")
    c.execute("INSERT INTO provider_calls(ts,session_id,provider,model,stage,ok) VALUES(1,'ghost','p','m','stt',1)")
    c.commit()
    n_before = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("tasks", "events", "provider_calls", "notes_blocks")}
    c.close()
    db = Database(path)
    for t in ("tasks", "provider_calls", "notes_blocks"):
        assert db.one(f"SELECT COUNT(*) n FROM {t}")["n"] == n_before[t]                 # nessuna riga persa
    assert db.one("SELECT COUNT(*) n FROM events")["n"] == n_before["events"] + 1        # + la nota della migrazione
    assert db.one("SELECT COUNT(*) n FROM tasks WHERE session_id IS NULL")["n"] == 1             # orfano azzerato, riga conservata
    assert "orphan references" in db.one("SELECT message FROM events ORDER BY id DESC")["message"]
    assert db.query("PRAGMA foreign_key_check") == [] and db.one("PRAGMA integrity_check")[0] == "ok"
    assert Database(path).last_backup is None                                    # ripetibile: la seconda volta non fa nulla
    # caso non sicuro: un orfano in una colonna obbligatoria ferma la migrazione e non cambia nulla
    bad = tmp_path / "bad" / "universityagent.db"
    bad.parent.mkdir()
    _legacy_db(bad)
    c = sqlite3.connect(bad)
    c.execute("INSERT INTO notes_log(session_id,op,result,by) VALUES('ghost','add','applied','w')")
    c.commit()
    c.close()
    with pytest.raises(RuntimeError, match="Migration 6 stopped"):
        Database(bad)
    c = sqlite3.connect(bad)
    assert c.execute("SELECT COUNT(*) FROM notes_log").fetchone()[0] == 1
    assert c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 5
    assert not [r for r in c.execute("SELECT name FROM sqlite_master WHERE name LIKE '%__new'")]
    c.close()


def test_session_state_must_be_valid(tmp_path):
    db = Database(tmp_path / "s.db")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("INSERT INTO sessions(id,title,state) VALUES('x','t','weird')")
    db.execute("INSERT INTO sessions(id,title,state) VALUES('x','t','recording')")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE sessions SET state='nonsense' WHERE id='x'")


# ====================================================================== credenziali
def test_cloudflare_account_id_and_token_are_stored_separately(_keyring_in_memory):
    mem = _keyring_in_memory
    secrets_store.set_secret("cloudflare", CF)
    assert mem.d[("UniversityAgent", secrets_store.CF_ACCOUNT)] == CF_ACCOUNT
    assert mem.d[("UniversityAgent", secrets_store.CF_TOKEN)] == CF_TOKEN
    assert ("UniversityAgent", "cloudflare") not in mem.d                         # nessuna voce unica ACCOUNT:TOKEN
    assert secrets_store.get_secret("cloudflare") == CF and secrets_store.cloudflare_account_id() == CF_ACCOUNT
    secrets_store.delete_secret("cloudflare")
    assert not [k for k in mem.d if k[1].startswith("cloudflare")]
    assert secrets_store.get_secret("cloudflare") is None


def test_legacy_combined_credential_still_works_and_migrates_without_loss(_keyring_in_memory):
    mem = _keyring_in_memory
    mem.d[("UniversityAgent", "cloudflare")] = CF                                 # formato delle versioni precedenti
    assert secrets_store.get_secret("cloudflare") == CF
    assert secrets_store.cloudflare_account_id() == CF_ACCOUNT
    assert secrets_store.migrate_legacy() is True
    assert ("UniversityAgent", "cloudflare") not in mem.d and secrets_store.get_secret("cloudflare") == CF
    assert secrets_store.migrate_legacy() is False                                # idempotente


def test_no_secret_reaches_the_database_events_or_errors(tmp_path):
    secrets_store.set_secret("cloudflare", CF)
    secrets_store.set_secret("gemini", KEY)
    leaky = CfChat(raises=ProviderError(f"HTTP 500: upstream echoed {CF_TOKEN} and {CF_ACCOUNT} and {KEY}"), last={"http": 500})
    cfg = mock_only_cfg()
    cfg["stage_chains"]["notes"] = [f"cloudflare:{GPT}"]
    app, _ = make_app(tmp_path, cfg=cfg, secrets=secrets_store.get_secret, overrides={("cloudflare", GPT): leaky})
    with pytest.raises(ProviderError) as e:
        app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
    assert CF_TOKEN not in str(e.value) and KEY not in str(e.value)
    app.db.event(None, "warn", f"token {CF_TOKEN} key {KEY}")
    add_session(app.db, "S")
    tid = app.queue.enqueue("notes", "S", {}, dedupe_key="leak")
    app.queue.claim()
    app.queue.fail(tid, f"boom {CF_TOKEN}")
    blob = b"".join(p.read_bytes() for p in tmp_path.rglob("universityagent.db*"))
    for secret in (CF_TOKEN, KEY):
        assert secret.encode() not in blob
    assert CF_ACCOUNT.encode() not in blob
    if gate.state_path().exists():
        assert KEY not in gate.state_path().read_text(encoding="utf-8")


# ---------------------------------------------------------------- script live: opt-in esplicito ----

def test_live_scripts_refuse_without_opt_in():
    """Gli script che chiamano provider reali escono subito (codice 2) se manca UA_ALLOW_LIVE_AI=1."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    env = {k: v for k, v in os.environ.items() if k != "UA_ALLOW_LIVE_AI"}
    scripts = ["bench_v2", "correction_live", "live_disconnect", "ovh_stt_live", "pipeline_live", "provider_bench"]
    for name in scripts:
        r = subprocess.run([sys.executable, "-I", str(root / "app" / "backend" / "live" / f"{name}.py")],
                           capture_output=True, text=True, env=env, timeout=60)
        assert r.returncode == 2, (name, r.returncode, r.stderr[-300:])
        assert "Nessuna richiesta" in r.stderr
    r = subprocess.run([sys.executable, str(root / "tools" / "provider_tests" / "run.py"), "writing"],
                       capture_output=True, text=True, env=env, timeout=60, cwd=str(root / "tools" / "provider_tests"))
    assert r.returncode == 2 and "UA_ALLOW_LIVE_AI" in r.stderr

