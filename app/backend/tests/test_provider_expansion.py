"""Espansione provider (2026-12-04): Qwen 3.8 27B su BlazeAPI (guardia in test_blazeapi.py) e DeepSeek V4 Pro su Router9.

Adapter FINTI e server HTTP locale (127.0.0.1), rete chiusa (conftest.py): questi test provano la logica dell'app (guardia anti-addebito di
Router9, classificazione degli errori, catalogo, configurazione, cruscotto). NON provano i provider reali: le prove reali sono nel report.
"""
from __future__ import annotations

import copy
import json
import time

import pytest
from fastapi.testclient import TestClient

from helpers import FakeServer, make_app
from test_phase5 import CF, GEMMA, GPT, Fake, as_agent
from universityagent import secrets_store
from universityagent.api import create_app
from universityagent.config import Settings, load_provider_config
from universityagent.gateway import Gateway
from universityagent.providers import gate
from universityagent.providers.base import ChatResult, ProviderError, QuotaExhausted
from universityagent.providers.http import OpenAICompatChat

R9KEY = "sk-r9k-" + "a1B2" * 8
DS = "deepseek/deepseek-v4-pro"
QWEN = "free/qwen3.8-27b"
PERIOD_END = "2027-02-01T00:00:00.000Z"
MSG = [{"role": "user", "content": "x"}]


def billing(plan="FREE", remaining=9800, paid_balance=0, allowance=10000):
    return {"success": True, "data": {"plan": plan, "allowance": allowance, "rolledOverCredits": 0, "effectiveAllowance": allowance,
                                      "planCreditsUsed": allowance - remaining, "paidCreditsUsed": 0, "remaining": remaining,
                                      "paidBalanceCredits": paid_balance, "periodEnd": PERIOD_END, "rolloverEligible": False}}


MODELS = {"object": "list", "data": [{"id": DS, "name": DS, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                                      "context_length": 1048576, "created": 1}]}


def server(**billing_kw):
    return FakeServer(200, {}, get_routes={"/billing/credits": (200, billing(**billing_kw)), "/models": (200, MODELS)})


class R9Fake(Fake):
    """Adapter Router9 finto: restituisce le intestazioni di quota come le descrive la documentazione."""

    def __init__(self, raises=None, http=200, headers=None):
        super().__init__("r9", raises=raises, http=http)
        self.headers = headers if headers is not None else {"x-credits-limit": "10000", "x-credits-remaining": "9700",
                                                            "x-ratelimit-limit-4h": "5", "x-ratelimit-remaining-4h": "3",
                                                            "x-ratelimit-reset-4h": "2027-01-15T12:00:00Z"}

    def chat(self, messages, **kw):
        self.calls += 1
        self.last = {"http": self.http, "headers": self.headers, "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
        if self.raises:
            raise self.raises
        return ChatResult("OK", 12, 3)


def r9_app(tmp_path, srv, overrides=None):
    cfg = copy.deepcopy(load_provider_config())
    cfg["providers"]["router9"]["base_url"] = srv.url
    secrets = lambda n: R9KEY if n == "router9" else (CF if n == "cloudflare" else None)
    app, clock = make_app(tmp_path, cfg=cfg, secrets=secrets, overrides=overrides or {}, settings=Settings(allow_mock=False))
    return app, clock


def use_chain(app, agent, chain):
    """Scelta esplicita dell'utente (profilo Custom): è l'unico modo per mettere Qwen o DeepSeek in una catena."""
    app.gateway.prefs.set("custom_routing", {"base": "best", "agents": {agent: {"enabled": True, "chain": chain}}})
    app.gateway.set_profile("custom")


def chat_as(app, agent="writing", stage="notes"):
    return as_agent(agent, lambda: app.gateway.chat(stage, MSG, session_id=None))


# ------------------------------------------------------------------ guardia anti-addebito di Router9
def test_nothing_is_sent_until_the_account_is_verified(tmp_path):
    srv = server()
    try:
        app, _ = r9_app(tmp_path, srv)
        g = app.gateway.guards["router9"]
        v = g.verdict(DS, needs_access=True)
        assert v["allowed"] is False and v["code"] == "unverified"
        assert "Router9 account not verified" in v["reason"]
        g.verify()
        assert g.verdict(DS, needs_access=True)["code"] == "access_unconfirmed"      # piano Free ok, ma il modello non è confermato
        g.record_outcome(DS, ok=True)
        assert g.verdict(DS, needs_access=True)["allowed"] is True
    finally:
        srv.close()


@pytest.mark.parametrize("kw,code", [({"plan": "PRO"}, "paid_plan"), ({"plan": "free"}, "ok"),
                                     ({"paid_balance": 250000}, "prepaid_balance"), ({"remaining": 900}, "credits_low"),
                                     ({"remaining": 1001}, "ok")])
def test_free_plan_zero_prepaid_balance_and_credit_margin_are_enforced_fail_closed(tmp_path, kw, code):
    srv = server(**kw)
    try:
        app, _ = r9_app(tmp_path, srv)
        g = app.gateway.guards["router9"]
        g.verify()
        g.record_outcome(DS, ok=True)
        v = g.verdict(DS, needs_access=True)
        assert v["code"] == code and v["allowed"] is (code == "ok")
        if code == "credits_low":
            assert v["wait_s"] and v["wait_s"] > 86400                                 # aspetta il rinnovo del periodo, non riprova
        if code in ("paid_plan", "prepaid_balance"):
            assert "free" in v["reason"].lower() or "prepaid" in v["reason"].lower()
    finally:
        srv.close()


def test_verify_reads_account_and_public_model_list_without_sending_any_completion(tmp_path):
    srv = server()
    try:
        app, _ = r9_app(tmp_path, srv)
        st = app.gateway.guards["router9"].verify()
        assert st["billing"]["plan"] == "FREE" and st["billing"]["remaining"] == 9800 and st["billing"]["paid_balance"] == 0
        assert srv.requests == []                                                    # nessuna richiesta di generazione (POST)
        auth = {r["path"]: r["auth"] for r in srv.get_requests}
        assert auth["/billing/credits"] == f"Bearer {R9KEY}" and auth["/models"] is None   # l'elenco modelli è pubblico: nessuna chiave
        assert st["models"][DS] == {"listed": True, "input_modalities": ["text"], "output_modalities": ["text"], "context_length": 1048576}
    finally:
        srv.close()


def test_state_is_dropped_when_the_key_changes(tmp_path):
    srv = server()
    try:
        keys = {"v": R9KEY}
        cfg = copy.deepcopy(load_provider_config()); cfg["providers"]["router9"]["base_url"] = srv.url
        app, _ = make_app(tmp_path, cfg=cfg, secrets=lambda n: keys["v"] if n == "router9" else None, settings=Settings(allow_mock=False))
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)
        assert g.verdict(DS, needs_access=True)["allowed"]
        keys["v"] = "sk-r9k-" + "z" * 32                                              # un'altra chiave = un altro account, da verificare
        assert g.verdict(DS, needs_access=True)["code"] == "unverified"
    finally:
        srv.close()


def test_gateway_skips_router9_when_blocked_and_never_calls_it(tmp_path):
    srv = server(plan="PRO")
    try:
        r9, gpt = R9Fake(), Fake("gpt")
        app, _ = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): gpt})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        assert chat_as(app)[1:3] == ("cloudflare", GPT) and r9.calls == 0              # piano a pagamento: nessuna richiesta, si passa oltre
        assert "PRO plan" in app.gateway.why_unusable("router9", DS, "notes", "text", "writing")
        assert app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE provider='router9'")["n"] == 0
        row = app.db.one("SELECT fallback_from FROM provider_calls WHERE model=?", (GPT,))
        assert "router9" in (row["fallback_from"] or "")                                # il passaggio è registrato, non nascosto
    finally:
        srv.close()


def test_access_test_is_explicit_then_requests_flow_and_headers_move_the_limits(tmp_path):
    srv = server()
    try:
        r9, gpt = R9Fake(), Fake("gpt")
        app, clock = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): gpt})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        assert chat_as(app)[1:3] == ("cloudflare", GPT) and r9.calls == 0              # accesso non confermato: nessuna richiesta automatica
        assert "access" in app.gateway.why_unusable("router9", DS, "notes", "text", "writing").lower()
        res = app.gateway.access_test("router9", DS)                                    # l'unica richiesta che parte senza un task
        assert res["ok"] and res["sent"] and r9.calls == 1 and res["account"]["access"][DS]["status"] == "ok"
        assert chat_as(app)[1:3] == ("router9", DS) and r9.calls == 2                   # confermato: ora è nella catena dell'utente
        snap = app.gateway.guards["router9"].snapshot(clock.t)
        assert snap["credits"]["remaining"] == 9700 and snap["window"]["limit"] == 5 and snap["window"]["remaining"] == 3
        r9.headers = {**r9.headers, "x-ratelimit-remaining-4h": "1"}                    # restano 1 su 5: riserva, la finestra si ferma
        assert chat_as(app)[1:3] == ("router9", DS)
        assert chat_as(app)[1:3] == ("cloudflare", GPT) and r9.calls == 3
        why = app.gateway.why_unusable("router9", DS, "notes", "text", "writing")
        assert "4-hour" in why and "retry in" in why
        r9.headers = {"x-credits-limit": "10000", "x-credits-remaining": "900"}         # crediti sotto il margine del 10%
        app.gateway.guards["router9"].record_response(r9.headers)
        assert app.gateway.guards["router9"].verdict(DS, needs_access=True, now=clock.t)["code"] == "credits_low"
    finally:
        srv.close()


def test_access_test_sends_nothing_when_the_account_could_be_charged(tmp_path):
    srv = server(paid_balance=1000)
    try:
        r9 = R9Fake()
        app, _ = r9_app(tmp_path, srv, {("router9", DS): r9})
        res = app.gateway.access_test("router9", DS)
        assert res["sent"] is False and res["blocked"]["code"] == "prepaid_balance" and r9.calls == 0
    finally:
        srv.close()


def test_local_window_counter_stops_at_80_percent_even_without_headers(tmp_path):
    srv = server()
    try:
        r9 = R9Fake(headers={})
        app, clock = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): Fake("gpt")})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        app.gateway.guards["router9"].verify()
        app.gateway.guards["router9"].record_outcome(DS, ok=True)
        got = [chat_as(app)[1] for _ in range(6)]
        assert got.count("router9") == 4 and r9.calls == 4                              # 80% di 5 = 4 richieste ogni 4 ore
        clock.t += 4 * 3600 + 1
        assert chat_as(app)[1] == "router9"                                             # finestra scorsa
    finally:
        srv.close()


# ------------------------------------------------------------------ errori di Router9
def test_403_model_requires_upgrade_is_a_plan_problem_not_a_rejected_key():
    srv = FakeServer(403, {"error": {"message": "This model requires a paid plan", "type": "permission_error", "code": "model_requires_upgrade"}})
    try:
        with pytest.raises(ProviderError) as e:
            OpenAICompatChat(srv.url, DS, lambda: R9KEY).chat(MSG)
        assert e.value.error_class == "plan_required" and e.value.http_status == 403 and e.value.retryable is False
    finally:
        srv.close()


def test_gateway_pauses_a_model_that_needs_an_upgrade_without_rejecting_the_key(tmp_path):
    srv = server()
    try:
        err = ProviderError("HTTP 403: model not available on the Free plan (model_requires_upgrade)", retryable=False, http_status=403,
                            api_status="MODEL_REQUIRES_UPGRADE", error_class="plan_required")
        r9, gpt = R9Fake(raises=err, http=403), Fake("gpt")
        app, clock = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): gpt})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)                                         # (simula un accesso già confermato prima)
        assert chat_as(app)[1:3] == ("cloudflare", GPT) and r9.calls == 1
        assert gate.is_rejected("router9", R9KEY) is False                                # 403 di piano != credenziale rifiutata
        assert app.gateway._circuit == {} and app.gateway._fail_streak.get("router9", 0) == 0
        cd = app.gateway.cooldown("router9", DS)
        assert cd and "Free plan" in cd["label"] and cd["seconds_left"] > 20 * 3600       # fermo ~24 ore, non riprova a raffica
        assert g.state()["access"][DS]["status"] == "requires_upgrade"
        for _ in range(3):
            chat_as(app)
        assert r9.calls == 1
        row = app.db.one("SELECT error_class,http_status FROM provider_calls WHERE provider='router9'")
        assert (row["error_class"], row["http_status"]) == ("plan_required", 403)
    finally:
        srv.close()


def test_401_marks_the_credential_rejected_and_stops_sending(tmp_path):
    srv = server()
    try:
        r9 = R9Fake(raises=ProviderError("HTTP 401: accesso negato", retryable=False, http_status=401), http=401)
        app, _ = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): Fake("gpt")})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)
        chat_as(app)
        assert gate.is_rejected("router9", R9KEY) is True
        for _ in range(3):
            assert chat_as(app)[1] == "cloudflare"
        assert r9.calls == 1
        assert "rejected" in app.gateway.why_unusable("router9", DS, "notes", "text", "writing")
    finally:
        srv.close()


def test_429_monthly_credits_and_429_four_hour_window_are_told_apart():
    srv = FakeServer(429, {"error": "Monthly credit quota exhausted. Resets at 2027-02-01T00:00:00.000Z. Upgrade your plan or top up credits to continue."},
                     headers={"X-Credits-Reset": PERIOD_END})
    try:
        with pytest.raises(QuotaExhausted) as e:
            OpenAICompatChat(srv.url, DS, lambda: R9KEY).chat(MSG)
        assert e.value.retry_after > 86400                                                # aspetta il reset dei crediti
    finally:
        srv.close()
    srv = FakeServer(429, {"error": "4-hour rate limit exceeded. Resets at 2027-01-15T12:00:00Z"}, headers={"Retry-After": "1800"})
    try:
        with pytest.raises(ProviderError) as e:
            OpenAICompatChat(srv.url, DS, lambda: R9KEY).chat(MSG)
        assert e.value.quota_scope == "window" and e.value.retry_after == 1800.0 and e.value.retry_after_given and e.value.http_status == 429
    finally:
        srv.close()


def test_four_hour_429_pause_follows_retry_after_not_the_15_minute_cap(tmp_path):
    srv = server()
    try:
        err = ProviderError("HTTP 429: limite di richieste", retry_after=1800.0, retry_after_given=True, quota_scope="window", http_status=429)
        r9, gpt = R9Fake(raises=err, http=429), Fake("gpt")
        app, _ = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): gpt})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)
        chat_as(app)
        cd = app.gateway.cooldown("router9", DS)
        assert cd and 1790 <= cd["seconds_left"] <= 1800 and "429" in cd["label"]
    finally:
        srv.close()


def test_monthly_credit_exhaustion_pauses_router9_until_the_reset(tmp_path):
    srv = server()
    try:
        r9 = R9Fake(raises=QuotaExhausted("HTTP 429: crediti gratuiti del periodo esauriti", retry_after=5 * 86400.0), http=429)
        app, clock = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): Fake("gpt")})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)
        chat_as(app)
        for _ in range(3):
            chat_as(app)
        assert r9.calls == 1                                                              # un solo tentativo, poi fermo fino al reset
        assert g.verdict(DS, needs_access=True, now=clock.t)["code"] == "credits_low"     # anche dopo un riavvio: lo stato è persistente
        rows = app.db.query("SELECT error_class FROM provider_calls WHERE provider='router9'")
        assert [r["error_class"] for r in rows] == ["quota_exhausted"]
    finally:
        srv.close()


# ------------------------------------------------------------------ Qwen 3.8 27B su BlazeAPI (non più su Cloudflare)
def test_qwen_is_only_on_blazeapi_and_no_longer_in_the_cloudflare_catalog():
    cfg = load_provider_config()["providers"]
    assert not any("qwen" in m.lower() for m in cfg["cloudflare"]["models"])                # scelta dell'utente: Qwen passa da BlazeAPI
    m = cfg["blazeapi"]["models"][QWEN]
    assert m["adapter"] == "openai_chat" and m["vision"] is False and m["modalities"] == ["text"] and m["context"] == 128000
    assert m["free_tier"] == "account" and "passed" not in m["tests"].values()              # gratis solo con la rotta free/ a prezzo zero; non valutato
    assert cfg["blazeapi"]["base_url"] == "https://api.blazeapi.org/paid/v1" and cfg["blazeapi"]["credential"] == "blazeapi"
    assert QWEN.startswith("free/") and QWEN.endswith("qwen3.8-27b") and "flash" not in QWEN   # rotta gratuita, non Qwen 3.8 Flash
    assert set(m["stages"]) == {"notes", "quality"}                                          # visione, strumenti e streaming: non verificati


def test_qwen_blazeapi_gateway_adapter_uses_the_blazeapi_base_url_and_key(tmp_path):
    app, _ = make_app(tmp_path, cfg=copy.deepcopy(load_provider_config()), secrets=lambda n: "blaze-" + "x" * 20 if n == "blazeapi" else None,
                      settings=Settings(allow_mock=False))
    adapter = app.gateway._adapter("blazeapi", QWEN)
    assert adapter.base == "https://api.blazeapi.org/paid/v1" and adapter.model == QWEN and adapter.supports_vision is False
    assert adapter.extra_body == {} and adapter.key() == "blaze-" + "x" * 20                  # nessun parametro non verificato nella richiesta


def test_qwen_is_selectable_only_by_the_user_and_never_a_default(tmp_path):
    app, _ = make_app(tmp_path, cfg=copy.deepcopy(load_provider_config()), secrets=lambda n: CF if n == "cloudflare" else None,
                      settings=Settings(allow_mock=False))
    gw = app.gateway
    assert gw.why_unusable("blazeapi", QWEN, "notes", "text", "writing") == "real test 'notes': untested"       # il profilo Best non lo instrada
    assert gw.why_unusable("blazeapi", QWEN, "vision", "image", "vision", pin=True) is not None                  # mai visione
    assert gw.why_unusable("blazeapi", QWEN, "stt", "audio", "audio", pin=True) is not None                      # mai audio


# ------------------------------------------------------------------ configurazione e cruscotto
def test_agent_config_offers_qwen_and_deepseek_with_honest_warnings(tmp_path):
    srv = server()
    try:
        app, _ = r9_app(tmp_path, srv)
        with TestClient(create_app(app, run_worker=False)) as c:
            cfg = c.get("/config/agents").json()
            ag = {a["id"]: a for a in cfg["agents"]}
            for aid in ("writing", "quality", "correction", "assistant"):
                keys = {m["key"]: m for m in ag[aid]["models"]}
                assert keys[f"blazeapi:{QWEN}"]["selectable"] and keys[f"router9:{DS}"]["selectable"], aid
                assert keys[f"router9:{DS}"]["free_tier_basis"] == "account" and keys[f"blazeapi:{QWEN}"]["free_tier_basis"] == "account"
                assert ag[aid]["chain"][0]["key"] == f"cloudflare:{GPT}"                          # il default non è cambiato
            vis = {m["key"] for m in ag["vision"]["models"]}
            assert f"blazeapi:{QWEN}" not in vis and f"router9:{DS}" not in vis                    # Qwen via BlazeAPI e DeepSeek: solo testo
            assert not any(m["key"] in (f"blazeapi:{QWEN}", f"router9:{DS}") for m in ag["audio"]["models"])
            body = {a: {"enabled": True, "chain": [m["key"] for m in ag[a]["chain"]]} for a in ag}
            body["writing"] = {"enabled": True, "chain": [f"router9:{DS}", f"blazeapi:{QWEN}", f"cloudflare:{GPT}"]}
            r = c.post("/config/agents/validate", json={"agents": body}).json()
            assert r["errors"] == []
            assert any("free only on a Free router9 account" in w for w in r["warnings"])
            assert any("free only while BlazeAPI lists it as free at a price of zero" in w for w in r["warnings"])
            assert not any("Free blazeapi account" in w for w in r["warnings"])             # il testo del piano/saldo vale solo per Router9
            assert any("Qwen 3.8 27B" in w and "not tested" in w for w in r["warnings"])
            bad = c.post("/config/agents/validate", json={"agents": {**body, "audio": {"enabled": True, "chain": [f"blazeapi:{QWEN}"]}}}).json()
            assert any("accepts audio input" in e for e in bad["errors"])
    finally:
        srv.close()


def test_usage_dashboard_shows_router9_in_credits_apart_from_neurons_and_tokens(tmp_path):
    srv = server(remaining=9100)
    try:
        app, _ = r9_app(tmp_path, srv, {("router9", DS): R9Fake(), ("cloudflare", GPT): Fake(usage={"prompt_tokens": 5, "completion_tokens": 2, "neurons": 1.5})})
        use_chain(app, "writing", [f"router9:{DS}"])
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)
        chat_as(app)
        with TestClient(create_app(app, run_worker=False)) as c:
            d = c.get("/usage").json()
            prov = c.get("/providers").json()
        r9 = {p["provider"]: p for p in d["others"]}["router9"]
        assert r9["unit"] == "credits" and r9["today"]["attempts"] == 1 and r9["today"]["ok"] == 1
        acc = r9["account"]
        assert acc["plan"] == "FREE" and acc["free_plan"] and acc["prepaid"]["balance_credits"] == 0
        assert acc["credits"]["allowance"] == 10000 and acc["credits"]["remaining"] == 9700           # intestazioni più recenti dell'endpoint
        assert acc["window"]["limit"] == 5 and acc["credits"]["reset_label"].startswith("2027-02-01")
        assert "shared with Router9 Studio" in acc["warning"]
        assert r9["models"][0]["in_tokens"] == 12 and d["cloudflare"]["today"]["neurons_measured"] == 0
        assert prov["gates"]["router9"]["plan"] == "FREE" and "router9" in prov["secrets"]
    finally:
        srv.close()


def test_router9_key_is_validated_stored_redacted_and_checked_read_only(tmp_path):
    assert secrets_store.validate("router9", "abc") is not None and secrets_store.validate("router9", "sk-r9k-short") is not None
    assert secrets_store.validate("router9", R9KEY) is None
    secrets_store.set_secret("router9", R9KEY)
    assert "***" in secrets_store.redact(f"boom {R9KEY} boom") and R9KEY not in secrets_store.redact(f"boom {R9KEY}")
    assert R9KEY not in str(ProviderError(f"HTTP 401 for {R9KEY}"))
    srv = server()
    try:
        app, _ = r9_app(tmp_path, srv)
        with TestClient(create_app(app, run_worker=False)) as c:
            r = c.post("/secrets/router9/check").json()
            assert r["ok"] is True and "Plan FREE" in r["detail"] and srv.requests == []         # nessuna richiesta di generazione
            assert R9KEY not in json.dumps(r)
    finally:
        srv.close()


def test_router9_verify_endpoint_needs_the_key_and_the_test_request_is_opt_in(tmp_path):
    srv = server()
    try:
        r9 = R9Fake()
        cfg = copy.deepcopy(load_provider_config()); cfg["providers"]["router9"]["base_url"] = srv.url
        keys = {"v": None}
        app, _ = make_app(tmp_path, cfg=cfg, secrets=lambda n: keys["v"] if n == "router9" else None, overrides={("router9", DS): r9},
                          settings=Settings(allow_mock=False))
        with TestClient(create_app(app, run_worker=False)) as c:
            assert c.post("/providers/router9/verify", json={}).status_code == 409                # senza chiave: nessuna richiesta
            assert srv.get_requests == [] and srv.requests == []
            keys["v"] = R9KEY
            secrets_store.set_secret("router9", R9KEY)
            r = c.post("/providers/router9/verify", json={}).json()
            assert r["test"] is None and r["account"]["plan"] == "FREE" and r9.calls == 0         # controllo di sola lettura
            r = c.post("/providers/router9/verify", json={"test_request": True}).json()
            assert r["test"]["ok"] and r9.calls == 1 and r["account"]["access"][DS]["status"] == "ok"
            assert c.post("/providers/router9/verify", json={"test_request": True, "model": "nope"}).status_code == 404
    finally:
        srv.close()


# ---------- 2026-12-05: prova reale su Router9 e riquadro della quota ----------

def test_router9_billing_endpoint_web_only_keeps_guard_closed_and_says_why(tmp_path):
    """Verificato dal vivo il 2026-12-05: con una chiave API GET /v1/billing/credits risponde 403 «only accessible from the web application».
    La guardia resta chiusa (non si indovina il piano), ma il messaggio non rimanda a un controllo che non può riuscire."""
    web_only = FakeServer(200, {}, get_routes={"/billing/credits": (403, {"error": "This endpoint is only accessible from the web application"}),
                                               "/models": (200, MODELS)})
    try:
        app, _ = r9_app(tmp_path, web_only, {("router9", DS): R9Fake()})
        g = app.gateway.guards["router9"]
        g.verify()
        snap = g.snapshot()
        assert snap["billing_error"]["code"] == "web_only" and snap["verified"] is False
        assert snap["allowed"] is False and snap["code"] == "unverified"
        assert "web application only" in snap["blocked_reason"] and "run the account check" not in snap["blocked_reason"]
        out = app.gateway.access_test("router9", DS)
        assert out["sent"] is False and web_only.requests == []                  # nessuna richiesta di generazione è partita
    finally:
        web_only.close()


def test_usage_dashboard_has_one_card_per_provider_and_summary_keeps_units_apart(tmp_path):
    srv = server(remaining=9100)
    try:
        app, _ = r9_app(tmp_path, srv, {("router9", DS): R9Fake()})
        use_chain(app, "writing", [f"router9:{DS}"])
        g = app.gateway.guards["router9"]
        g.verify(); g.record_outcome(DS, ok=True)
        chat_as(app)
        with TestClient(create_app(app, run_worker=False)) as c:
            d = c.get("/usage").json()
            s = {p["id"]: p for p in c.get("/usage/summary").json()["providers"]}
        others = {p["provider"]: p for p in d["others"]}
        assert {"router9", "blazeapi", "bazaarlink"} <= set(others)
        r9 = others["router9"]
        assert r9["display"] == "Router9" and r9["headline"]["tone"] == "ok" and r9["key_stored"] is True
        assert [a["agent"] for a in r9["by_agent"]] == ["writing"] and r9["reset"]["label"] == "Router9 billing period"
        assert others["blazeapi"]["key_stored"] is False and others["blazeapi"]["headline"]["tone"] == "mute"
        assert others["bazaarlink"]["headline"]["tone"] == "mute"
        assert s["router9"]["unit"] == "credits" and s["router9"]["used"] == 300 and s["router9"]["limit"] == 10000        # intestazioni più recenti: 9700 restanti
        assert s["cloudflare"]["unit"] == "Neurons" and s["blazeapi"]["detail"].startswith("No key")
        assert s["bazaarlink"]["tone"] == "mute" and s["bazaarlink"]["percent"] is None
    finally:
        srv.close()


def test_bazaarlink_switched_on_with_a_key_waits_for_the_account_check_and_is_never_called(tmp_path):
    """Interruttore acceso e chiave salvata, ma l'elenco dei prezzi non è stato letto: nulla parte."""
    cfg = copy.deepcopy(load_provider_config())
    secrets = lambda n: "bz-" + "k" * 30 if n == "bazaarlink" else (CF if n == "cloudflare" else None)
    app, _ = make_app(tmp_path, cfg=cfg, secrets=secrets, settings=Settings(allow_mock=False))
    app.gateway.prefs.set("provider_switch", {"bazaarlink": True})
    with TestClient(create_app(app, run_worker=False)) as c:
        bz = {p["provider"]: p for p in c.get("/usage").json()["others"]}["bazaarlink"]
    assert bz["enabled"] is True and bz["key_stored"] is True and bz["today"]["attempts"] == 0
    assert bz["headline"]["tone"] in ("warn", "err") and "not verified" in bz["headline"]["text"]


BZ_MODELS = {"data": [
    {"id": "deepseek/deepseek-flash-free:free", "context_length": 1048576, "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "qwen/qwen3.7-flash:free", "context_length": 1000000, "pricing": {"prompt": "0.000001", "completion": "0"}},     # diventato a pagamento
    {"id": "deepseek/deepseek-v4-flash", "context_length": 1000000, "pricing": {"prompt": "0", "completion": "0"}},        # prezzo 0 ma senza :free
]}


def test_bazaarlink_guard_only_allows_listed_zero_price_free_ids(tmp_path):
    srv = FakeServer(200, {}, get_routes={"/models": (200, BZ_MODELS)})
    try:
        cfg = copy.deepcopy(load_provider_config())
        cfg["providers"]["bazaarlink"]["base_url"] = srv.url
        secrets = lambda n: "bz-" + "k" * 30 if n == "bazaarlink" else (CF if n == "cloudflare" else None)
        app, _ = make_app(tmp_path, cfg=cfg, secrets=secrets, settings=Settings(allow_mock=False))
        g = app.gateway.guards["bazaarlink"]
        assert g.verdict("deepseek/deepseek-flash-free:free")["code"] == "unverified"
        g.verify()
        assert g.verdict("deepseek/deepseek-flash-free:free")["allowed"] is True
        assert g.verdict("qwen/qwen3.7-flash:free")["code"] == "not_free"            # un solo campo di prezzo diverso da zero
        assert g.verdict("deepseek/deepseek-v4-flash")["code"] == "not_free"         # prezzo zero ma id senza :free
        snap = g.snapshot()
        assert snap["provider"] == "bazaarlink" and snap["unit"] == "requests" and snap["allowance"]["unit"] == "requests"
        for _ in range(5):
            g.note_sent()
        assert g.verdict("deepseek/deepseek-flash-free:free")["code"] == "rpm"       # tetto prudente: 5 richieste al minuto
        assert app.gateway.access_test("bazaarlink", "qwen/qwen3.7-flash:free")["sent"] is False
        assert srv.requests == []                                                    # nessuna richiesta di generazione
    finally:
        srv.close()


# ---------- 2026-12-05: dichiarazione dell'utente quando l'endpoint di fatturazione è solo-web ----------
WEB_ONLY = (403, {"error": "This endpoint is only accessible from the web application"})


def web_only_server():
    return FakeServer(200, {}, get_routes={"/billing/credits": WEB_ONLY, "/models": (200, MODELS)})


def test_router9_declaration_needs_the_exact_sentence_and_still_requires_the_access_test(tmp_path):
    from universityagent.router9 import CONFIRM_PHRASE
    srv = web_only_server()
    try:
        r9, gpt = R9Fake(), Fake("gpt")
        app, clock = r9_app(tmp_path, srv, {("router9", DS): r9, ("cloudflare", GPT): gpt})
        use_chain(app, "writing", [f"router9:{DS}", f"cloudflare:{GPT}"])
        with TestClient(create_app(app, run_worker=False)) as c:
            assert c.put("/providers/router9/declaration", json={"confirm": "yes"}).status_code == 400          # frase sbagliata: nulla cambia
            assert app.gateway.guards["router9"].snapshot()["allowed"] is False
            snap = c.put("/providers/router9/declaration", json={"confirm": CONFIRM_PHRASE.lower()}).json()
            assert snap["plan_source"] == "declared" and snap["plan"] == "FREE" and snap["prepaid"]["balance_credits"] == 0
            assert snap["allowed"] is True and snap["declaration"]["expires_at"] > snap["declaration"]["at"]
            assert srv.requests == []                                                                           # dichiarare non invia nulla
            assert chat_as(app)[1:3] == ("cloudflare", GPT) and r9.calls == 0                                   # l'accesso al modello va ancora provato
            out = app.gateway.access_test("router9", DS)
            assert out["sent"] is True and out["ok"] and r9.calls == 1
            assert chat_as(app)[1:3] == ("router9", DS)
            assert c.delete("/providers/router9/declaration").json()["allowed"] is False                        # ritirata: guardia di nuovo chiusa
            assert chat_as(app)[1:3] == ("cloudflare", GPT)
    finally:
        srv.close()


def test_router9_declaration_expires_and_provider_data_always_wins(tmp_path):
    from universityagent.router9 import CONFIRM_PHRASE, DECLARATION_TTL_S
    srv = web_only_server()
    paid = server(plan="PRO")
    try:
        app, clock = r9_app(tmp_path, srv, {("router9", DS): R9Fake()})
        g = app.gateway.guards["router9"]
        g.verify()
        g.declare(CONFIRM_PHRASE)
        assert g.verdict(now=clock.t)["allowed"] is True
        clock.t += DECLARATION_TTL_S + 1
        assert g.verdict(now=clock.t)["code"] == "declaration_expired"                                           # dopo 30 giorni va rifatta
        g.declare(CONFIRM_PHRASE)
        g.base = paid.url.rstrip("/")                                                                            # l'endpoint ora risponde: piano PRO
        g.verify()
        v = g.verdict(now=clock.t)
        assert v["allowed"] is False and v["code"] == "paid_plan"                                                # il dato vero batte la dichiarazione
    finally:
        srv.close(); paid.close()


def test_router9_declaration_is_lost_when_the_key_changes(tmp_path):
    from universityagent.router9 import CONFIRM_PHRASE
    srv = web_only_server()
    try:
        app, _ = r9_app(tmp_path, srv, {("router9", DS): R9Fake()})
        g = app.gateway.guards["router9"]
        g.declare(CONFIRM_PHRASE)
        assert g.verdict()["allowed"] is True
        keys = {"v": R9KEY}
        g.secret = lambda: keys["v"]
        g._save(g.state())
        keys["v"] = "sk-r9k-" + "z9Y8" * 8                                                                        # chiave sostituita
        assert g.state() == {} and g.verdict()["allowed"] is False and g.snapshot()["declaration"] is None
    finally:
        srv.close()
