"""Affidabilità dei provider (correzione dopo l'audit del test reale: 4 richieste Gemini riuscite e 4 HTTP 503, più tentativi per lo stesso task).

Tutto con adapter FINTI e rete chiusa (conftest.py): prova la logica dell'app, NON un provider reale.
- un 503 'high demand' non è una quota esaurita, un 429 non è un limite giornaliero, un timeout non è un rifiuto;
- backoff esponenziale con jitter, tetto di tentativi per task, interruttore del modello, richiesta troppo grande per il TPM;
- una richiesta fallita non è mai registrata come riuscita; il cancello di fatturazione resta chiuso e GPT-OSS non parte da solo.
"""
from __future__ import annotations

import random

import pytest
from fastapi.testclient import TestClient

from helpers import add_session
from test_phase5 import GEMMA, GEMMA31, GPT, MISTRAL, Fake, as_agent, both_providers
from universityagent.api import create_app
from universityagent.config import Settings
from universityagent.gateway import (BREAKER_BASE_S, CURRENT_TASK, JITTER, MAX_FAILS_PER_MODEL_PER_TASK, Deferred, classify_error)
from universityagent.providers import gate
from universityagent.providers.base import ProviderError
from universityagent.registry import ModelRegistry
from universityagent.config import load_provider_config

MSG = [{"role": "user", "content": "x"}]
NO_MOCK = Settings(allow_mock=False)
DOWN = ProviderError("HTTP 503: This model is currently experiencing high demand", retryable=True, http_status=503, api_status="UNAVAILABLE")


def only_gemma31(app, agent="writing"):
    app.gateway.cfg["profiles"]["best"]["agent_chains"][agent] = [f"gemini:{GEMMA31}"]


def chat_as(app, agent="writing", stage="notes", **kw):
    return as_agent(agent, lambda: app.gateway.chat(stage, kw.pop("messages", MSG), session_id=None, **kw))


# ------------------------------------------------------------------ classificazione
@pytest.mark.parametrize("exc,expected", [
    (ProviderError("HTTP 503: high demand", http_status=503, api_status="UNAVAILABLE"), "provider_unavailable"),
    (ProviderError("HTTP 502: bad gateway", http_status=502), "provider_unavailable"),
    (ProviderError("HTTP 504", http_status=504), "timeout"),
    (ProviderError("rete: ReadTimeout"), "timeout"),
    (ProviderError("rete: ConnectionError"), "network"),
    (ProviderError("HTTP 429: slow down", http_status=429, api_status="RESOURCE_EXHAUSTED"), "rate_limited"),
    (ProviderError("HTTP 401: key", http_status=401), "auth"),
    (ProviderError("HTTP 403: no", http_status=403), "auth"),
    (ProviderError("HTTP 400: bad", http_status=400), "invalid_request"),
    (ProviderError("HTTP 404: no model", http_status=404), "invalid_request"),
    (ProviderError("HTTP 402: pay", http_status=402), "payment_required"),
    (ProviderError("something else"), "provider_error"),
])
def test_failures_are_classified_by_cause_not_lumped_together(exc, expected):
    assert classify_error(exc) == expected


def test_daily_429_is_quota_but_a_per_minute_429_is_only_a_rate_limit():
    day = ProviderError("HTTP 429: daily", http_status=429)
    day.quota_scope = "day"
    assert classify_error(day) == "quota_exhausted"
    assert classify_error(ProviderError("HTTP 429: minute", http_status=429)) == "rate_limited"


# ------------------------------------------------------------------ 503: pausa del solo modello, nessuna quota toccata
def test_503_pauses_only_that_model_and_is_not_treated_as_a_quota_problem(tmp_path):
    down, backup, gpt = Fake("g31", raises=DOWN, http=503), Fake("cf-gemma"), Fake("gpt")
    app, clock = both_providers(tmp_path, {("gemini", GEMMA31): down, ("cloudflare", GEMMA): backup, ("cloudflare", GPT): gpt},
                                settings=NO_MOCK)
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["writing"] = [f"gemini:{GEMMA31}", f"cloudflare:{GEMMA}"]   # Gemma 31B primaria in questo test
    r = chat_as(app)
    assert r[1:3] == ("cloudflare", GEMMA)                                           # riserva configurata, non GPT-OSS
    row = app.db.one("SELECT ok,http_status,error_class,error_code,agent,fallback_from FROM provider_calls WHERE model=?", (GEMMA31,))
    assert (row["ok"], row["http_status"], row["error_class"]) == (0, 503, "provider_unavailable")
    ok_row = app.db.one("SELECT ok,fallback_from FROM provider_calls WHERE model=?", (GEMMA,))
    assert ok_row["ok"] == 1 and GEMMA31 in (ok_row["fallback_from"] or "")          # il cambio è registrato, mai nascosto
    assert app.gateway._circuit == {}                                                 # il provider non è "in pausa": solo il modello
    cd = app.gateway.cooldown("gemini", GEMMA31)
    assert cd and "Temporarily unavailable" in cd["label"] and cd["code"] == 503
    for _ in range(4):
        chat_as(app)
    assert down.calls == 1 and gpt.calls == 0                                        # nessuna richiesta a raffica, GPT-OSS mai chiamato
    clock.t += cd["seconds_left"] + 1
    chat_as(app)
    assert down.calls == 2                                                            # finita la pausa si riprova, una volta


def test_backoff_is_exponential_bounded_and_jittered(tmp_path):
    down = Fake("g31", raises=DOWN, http=503)
    app, clock = both_providers(tmp_path, {("gemini", GEMMA31): down}, settings=NO_MOCK)
    only_gemma31(app)
    app.gateway.rng = random.Random(7)
    waits = []
    for _ in range(3):                                                                # 3 fallimenti: l'interruttore (a 3) non è ancora in gioco nei valori letti sotto
        with pytest.raises(ProviderError):
            chat_as(app)
        rec = app.gateway._cool[("gemini", GEMMA31)]
        waits.append(rec["until"] - clock.t)
        clock.t = rec["until"] + 1
    lo, hi = JITTER
    for n, w in enumerate(waits):
        base = 30.0 * 2 ** n
        assert base * lo - 0.01 <= w <= base * hi + 0.01, (n, w)
    assert len({round(w / (30.0 * 2 ** n), 4) for n, w in enumerate(waits)}) > 1      # il fattore casuale cambia davvero


# ------------------------------------------------------------------ interruttore del modello
def test_breaker_opens_after_repeated_failures_probes_once_and_closes_after_success(tmp_path):
    down = Fake("g31", raises=DOWN, http=503)
    app, clock = both_providers(tmp_path, {("gemini", GEMMA31): down}, settings=NO_MOCK)
    only_gemma31(app)
    app.gateway.jitter = lambda: 1.0
    for i in range(3):
        with pytest.raises(ProviderError):
            chat_as(app)
        if i < 2:
            clock.t += app.gateway.cooldown("gemini", GEMMA31)["seconds_left"] + 1
    cd = app.gateway.cooldown("gemini", GEMMA31)
    assert cd["code"] == "breaker" and BREAKER_BASE_S - 1 <= cd["seconds_left"] <= BREAKER_BASE_S
    assert "Paused after repeated failures" in cd["label"]
    for _ in range(5):                                                                # in pausa: nessuna richiesta al provider
        with pytest.raises(Deferred):
            chat_as(app)
    assert down.calls == 3
    clock.t += BREAKER_BASE_S + 1                                                     # prova UNA richiesta: fallisce, la pausa raddoppia
    with pytest.raises(ProviderError):
        chat_as(app)
    assert down.calls == 4
    cd2 = app.gateway.cooldown("gemini", GEMMA31)
    assert cd2["code"] == "breaker" and cd2["seconds_left"] > BREAKER_BASE_S * 1.5
    clock.t += cd2["seconds_left"] + 1
    down.raises = None                                                                # il provider torna: una richiesta riuscita chiude l'interruttore
    assert chat_as(app)[1:3] == ("gemini", GEMMA31)
    assert app.gateway.cooldown("gemini", GEMMA31) is None
    assert down.calls == 5


def test_errors_caused_by_the_request_do_not_trip_the_breaker_or_pause_the_model(tmp_path):
    bad = Fake("g31", raises=ProviderError("HTTP 400: invalid argument", retryable=False, http_status=400), http=400)
    app, clock = both_providers(tmp_path, {("gemini", GEMMA31): bad}, settings=NO_MOCK)
    only_gemma31(app)
    for _ in range(5):
        with pytest.raises(ProviderError):
            chat_as(app)
    assert bad.calls == 5 and app.gateway.cooldown("gemini", GEMMA31) is None and app.gateway._circuit == {}
    assert {r["error_class"] for r in app.db.query("SELECT error_class FROM provider_calls")} == {"invalid_request"}


# ------------------------------------------------------------------ tetto di tentativi per task
def test_one_task_cannot_resend_to_the_same_model_without_limit(tmp_path):
    flaky = Fake("g31", raises=ProviderError("boom", retryable=True), http=500)
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): flaky}, settings=NO_MOCK)
    only_gemma31(app)
    add_session(app.db, "S")
    tid = app.queue.enqueue("notes", "S", {}, dedupe_key="n")
    tok = CURRENT_TASK.set({"task_id": tid, "agent": "writing", "attempt": 1, "seq": 0})
    try:
        for _ in range(MAX_FAILS_PER_MODEL_PER_TASK):
            with pytest.raises(ProviderError):
                app.gateway.chat("notes", MSG, session_id="S")
        assert flaky.calls == MAX_FAILS_PER_MODEL_PER_TASK
        with pytest.raises(ProviderError) as e:                                       # tetto raggiunto: nessuna nuova richiesta
            app.gateway.chat("notes", MSG, session_id="S")
        assert "already failed" in str(e.value) and "Last error" in str(e.value)
        assert flaky.calls == MAX_FAILS_PER_MODEL_PER_TASK
    finally:
        CURRENT_TASK.reset(tok)
    other = app.queue.enqueue("notes", "S", {"x": 1}, dedupe_key="n2")               # un altro task ha il suo conto
    tok = CURRENT_TASK.set({"task_id": other, "agent": "writing", "attempt": 1, "seq": 0})
    try:
        with pytest.raises(ProviderError):
            app.gateway.chat("notes", MSG, session_id="S")
    finally:
        CURRENT_TASK.reset(tok)
    assert flaky.calls == MAX_FAILS_PER_MODEL_PER_TASK + 1


def test_request_larger_than_the_per_minute_token_limit_is_never_sent(tmp_path):
    ok = Fake("g31")
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): ok}, settings=NO_MOCK)
    only_gemma31(app)
    huge = [{"role": "user", "content": "x" * 60000}]                                 # ~15.000 token > 80% di 16.000 al minuto
    with pytest.raises(ProviderError) as e:
        chat_as(app, messages=huge)
    assert "per-minute token limit" in str(e.value) and ok.calls == 0
    assert chat_as(app)[1:3] == ("gemini", GEMMA31) and ok.calls == 1                 # una richiesta normale passa


# ------------------------------------------------------------------ agente effettivo
def test_writing_rounds_inside_the_finalize_task_follow_the_writing_chain(tmp_path):
    """Difetto trovato nell'audit: i giri di scrittura finali girano DENTRO il task 'finalize' (agente 'finalizer', senza modello)
    e seguivano la catena per stadio invece di quella del Writing Agent. Per distinguere le due catene il Writing Agent è fissato su Gemma 31B,
    mentre la catena per stadio 'notes' parte da GPT-OSS."""
    g31, gpt = Fake("g31"), Fake("gpt")
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): g31, ("cloudflare", GPT): gpt}, settings=NO_MOCK)
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["writing"] = [f"gemini:{GEMMA31}"]
    assert app.gateway.chain("notes", None)[0] == ("cloudflare", GPT)                 # la catena per stadio e quella dell'agente differiscono
    tok = CURRENT_TASK.set({"task_id": None, "agent": "finalizer", "attempt": 1, "seq": 0})
    try:
        r = app.gateway.chat("notes", MSG, session_id=None, agent="writing")
    finally:
        CURRENT_TASK.reset(tok)
    assert r[1:3] == ("gemini", GEMMA31) and gpt.calls == 0
    assert app.db.one("SELECT agent FROM provider_calls")["agent"] == "writing"       # registrato per l'agente che ha lavorato davvero


# ------------------------------------------------------------------ routing, cancello, GPT-OSS
def test_gemma_is_routable_in_best_only_as_a_declared_trial_and_never_marked_passed(tmp_path):
    cfg = load_provider_config()
    assert "passed" not in cfg["providers"]["gemini"]["models"]["gemma-4-31b-it"]["tests"].values()
    assert ModelRegistry(cfg, "best").why_not_routable("gemini", GEMMA31, "notes", "text", mock_ok=False) is None
    why = ModelRegistry(cfg, "recommended").why_not_routable("gemini", GEMMA31, "notes", "text", mock_ok=False)
    assert why == "real test 'notes': untested"                                       # fuori dal profilo in prova resta non instradabile
    assert ModelRegistry(cfg, "best").why_not_routable("gemini", GEMMA31, "vision", "image", mock_ok=False) == "not on the allowlist"


def test_closed_billing_gate_blocks_gemma_and_the_next_backup_in_order_takes_over(tmp_path):
    g31, backup = Fake("g31"), Fake("cf-gemma")
    gpt = Fake("gpt", raises=DOWN, http=503)
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): g31, ("cloudflare", GEMMA): backup, ("cloudflare", GPT): gpt},
                            gate_open=False, settings=NO_MOCK)
    assert app.gateway.why_unusable("gemini", GEMMA31, "notes", "text", "writing") == gate.MESSAGE
    r = chat_as(app)
    assert r[1:3] == ("cloudflare", GEMMA) and g31.calls == 0 and gpt.calls == 1      # GPT-OSS cade, Google chiuso: nessuna richiesta a Google, si va avanti nell'ordine


def test_default_chains_never_include_a_paid_or_unverified_model(tmp_path):
    app, _ = both_providers(tmp_path, {}, settings=NO_MOCK)
    reg = app.gateway.registry
    for agent, stage in {"audio": "stt", "writing": "notes", "vision": "vision", "quality": "quality", "correction": "notes", "assistant": "notes"}.items():
        for p, m in reg.chain(stage, agent):
            assert reg.model(p, m).free_tier == "yes", (agent, p, m)          # "account" (Router9) non è mai in una catena predefinita
    assert reg.chain("quality", "quality")[:3] == [("cloudflare", GPT), ("gemini", GEMMA31), ("cloudflare", MISTRAL)]


# ------------------------------------------------------------------ configurazione e cruscotto
def test_validation_rejects_incompatible_and_paid_models_and_keeps_agents_independent(tmp_path):
    app, _ = both_providers(tmp_path, {}, settings=NO_MOCK)
    with TestClient(create_app(app, run_worker=False)) as c:
        body = {a["id"]: {"enabled": True, "chain": [m["key"] for m in a["chain"]]} for a in c.get("/config/agents").json()["agents"]}
        base_writing = list(body["writing"]["chain"])
        r = c.post("/config/agents/validate", json={"agents": {**body, "vision": {"enabled": True, "chain": [f"gemini:{GEMMA31}"]}}}).json()
        assert any("accepts image input" in e for e in r["errors"])                  # modello solo testo su Vision: non si salva
        r = c.post("/config/agents/validate", json={"agents": {**body, "writing": {"enabled": True, "chain": ["bazaarlink:deepseek/deepseek-v4-flash"]}}}).json()
        assert any("Paid models are never used" in e for e in r["errors"])            # DeepSeek su BazaarLink: a pagamento, bloccato
        r = c.post("/config/agents/validate", json={"agents": {**body, "audio": {"enabled": True, "chain": [f"gemini:{GEMMA31}"]}}}).json()
        assert any("accepts audio input" in e for e in r["errors"])
        body["quality"] = {"enabled": True, "chain": [f"cloudflare:{MISTRAL}"]}        # cambia SOLO Quality
        assert c.put("/config/agents", json={"agents": body, "base": "best", "acknowledge": True}).status_code == 200
    assert app.gateway.chain("notes", "writing") == [tuple(x.split(":", 1)) for x in base_writing]   # gli altri agenti non cambiano
    assert app.gateway.chain("quality", "quality") == [("cloudflare", MISTRAL)]


def test_usage_dashboard_shows_failures_other_providers_and_per_agent_stats(tmp_path):
    down, backup = Fake("g31", raises=DOWN, http=503), Fake("cf-gemma", usage={"prompt_tokens": 40, "completion_tokens": 10})
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): down, ("cloudflare", GEMMA): backup}, settings=NO_MOCK)
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["writing"] = [f"gemini:{GEMMA31}", f"cloudflare:{GEMMA}"]
    chat_as(app)
    with TestClient(create_app(app, run_worker=False)) as c:
        d = c.get("/usage").json()
        cfg = c.get("/config/agents").json()
    g = {m["model"]: m for m in d["gemini"]["models"]}[GEMMA31]
    assert g["attempts"] == 1 and g["failed"] == 1 and g["n503"] == 1 and g["ok"] == 0 and g["success_rate"] == 0.0
    w = d["agents"]["writing"]
    assert (w["attempts"], w["ok"], w["failed"], w["fallbacks"]) == (2, 1, 1, 1) and w["calls_per_task"] is None
    assert w["last_ok"] is True and w["last_model"] == GEMMA
    blaze = {p["provider"]: p for p in d["others"]}
    assert set(blaze) == {"blazeapi", "bazaarlink", "router9"} and blaze["bazaarlink"]["unit"] == "requests" and blaze["bazaarlink"]["today"]["attempts"] == 0
    assert blaze["router9"]["unit"] == "credits" and blaze["router9"]["today"]["attempts"] == 0      # Router9: crediti, mai token né Neurons
    assert blaze["bazaarlink"]["models"][0]["status"] == "Provider is turned off"      # spento e mai chiamato
    row = d["calls"][1]                                                               # il tentativo fallito è una riga, con la sua classe
    assert row["ok"] is False and row["http_status"] == 503 and row["error_class"] == "provider_unavailable"
    writing = next(a for a in cfg["agents"] if a["id"] == "writing")
    assert writing["stats"]["attempts"] == 2 and writing["chain"][0]["key"] == f"gemini:{GEMMA31}" and writing["chain"][0]["trial"] is True
    m31 = next(m for m in writing["models"] if m["key"] == f"gemini:{GEMMA31}")
    assert m31["benchmark"]["state"] == "trial" and m31["selectable"] is True
    deepseek = next(m for m in writing["models"] if m["key"] == "bazaarlink:deepseek/deepseek-v4-flash")
    assert deepseek["selectable"] is False and "free" in deepseek["blocked_reason"].lower()
