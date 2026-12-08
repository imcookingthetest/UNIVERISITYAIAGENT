"""Qwen 3.8 27B su BlazeAPI (2026-12-04): guardia anti-addebito, contabilità dei token del giorno, errori, chiavi.

Server HTTP locale (127.0.0.1) e adapter FINTI, rete chiusa (conftest.py): provano la logica dell'app. NON provano BlazeAPI reale: la forma di
`GET /paid/v1/usage` e delle intestazioni `x-blaze-*` non è documentata e va confermata con una chiave vera (vedi il report).
"""
from __future__ import annotations

import copy
import json

import pytest
from fastapi.testclient import TestClient

from helpers import FakeServer, make_app
from test_phase5 import CF, GPT, Fake, as_agent
from universityagent import secrets_store
from universityagent.api import create_app
from universityagent.blazeapi import parse_usage
from universityagent.config import Settings, load_provider_config
from universityagent.providers import gate
from universityagent.providers.base import ChatResult, ProviderError, QuotaExhausted
from universityagent.providers.http import OpenAICompatChat

KEY = "blaze-" + "a1B2" * 8
Q = "free/qwen3.8-27b"
MM = "free/minimax-m2.7"          # primo modello del catalogo: quello della prova di accesso
MSG = [{"role": "user", "content": "x"}]


def entry(**kw):
    """Una voce di `GET /paid/v1/models` come la restituisce BlazeAPI (campi letti dal vivo il 2026-12-04)."""
    base = {"id": Q, "model_id": Q, "object": "model", "type": "chat", "context_window": 128000, "max_output": 16000, "vision": False,
            "is_free": True, "billing_type": "token", "price_in_per_m": 0, "price_out_per_m": 0, "price_cache_per_m": 0, "min_charge_usd": 0,
            "request_cost": 0, "price_per_req_usd": 0, "min_plan": "free", "free_until": "", "available": True, "available_for_account": True,
            "globally_available": True, "unavailable_reason": None, "status": "healthy", "routes": 3, "data_stored": False, "zdr": False}
    base.update(kw)
    return base


PAID = {"id": "claude-sonnet-5", "model_id": "payg/claude-sonnet-5", "is_free": False, "price_in_per_m": 3.0, "price_out_per_m": 15.0, "min_plan": "starter"}


def models_body(**kw):
    mm = entry(**kw); mm.update(id="free/minimax-m2.7", model_id="free/minimax-m2.7")      # primo modello del catalogo
    return {"object": "list", "data": [entry(**kw), mm, PAID]}


def usage_body(plan="free", limit=200000, used=1000):
    return {"plan": plan, "daily": {"limit": limit, "used": used}}        # annidato: la lettura è tollerante


def server(models=None, usage=(200, None)):
    return FakeServer(200, {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 9, "completion_tokens": 4}},
                      get_routes={"/models": (200, models or models_body()), "/usage": (usage[0], usage[1] if usage[1] is not None else usage_body())})


class BzFake(Fake):
    def __init__(self, raises=None, headers=None, usage=None):
        super().__init__("bz", raises=raises)
        self.headers, self.usage = headers or {}, usage or {"prompt_tokens": 12, "completion_tokens": 3}

    def chat(self, messages, **kw):
        self.calls += 1
        self.last = {"http": 200, "headers": self.headers, "usage": self.usage}
        if self.raises:
            raise self.raises
        return ChatResult("OK", 12, 3)


def bz_app(tmp_path, srv, overrides=None, key=KEY):
    cfg = copy.deepcopy(load_provider_config())
    cfg["providers"]["blazeapi"]["base_url"] = srv.url
    return make_app(tmp_path, cfg=cfg, secrets=lambda n: key if n == "blazeapi" else (CF if n == "cloudflare" else None),
                    overrides=overrides or {}, settings=Settings(allow_mock=False))


def use_chain(app, agent, chain):
    app.gateway.prefs.set("custom_routing", {"base": "best", "agents": {agent: {"enabled": True, "chain": chain}}})
    app.gateway.set_profile("custom")


def chat_as(app, agent="writing", stage="notes"):
    return as_agent(agent, lambda: app.gateway.chat(stage, MSG, session_id=None))


# ------------------------------------------------------------------ lettura di sola lettura
def test_verify_reads_the_model_list_and_usage_without_any_completion(tmp_path):
    srv = server()
    try:
        app, _ = bz_app(tmp_path, srv)
        st = app.gateway.guards["blazeapi"].verify()
        assert srv.requests == []                                                        # nessuna richiesta di generazione (POST)
        assert {r["path"]: r["auth"] for r in srv.get_requests} == {"/usage": f"Bearer {KEY}", "/models": f"Bearer {KEY}"}
        e = st["models"][Q]
        assert e["listed"] and e["is_free"] and e["price_in"] == 0 and e["price_out"] == 0 and e["min_plan"] == "free" and e["max_output"] == 16000
        assert st["usage"]["plan"] == "free" and st["usage"]["limit"] == 200000 and st["usage"]["used"] == 1000
    finally:
        srv.close()


def test_without_a_key_nothing_is_read_or_sent(tmp_path):
    srv = server()
    try:
        app, _ = bz_app(tmp_path, srv, key=None)
        g = app.gateway.guards["blazeapi"]
        assert g.verdict(Q)["code"] == "no_key" and g.verify().get("models") is None
        g.ensure_fresh()
        assert srv.get_requests == [] and srv.requests == []
    finally:
        srv.close()


def test_nothing_is_sent_until_the_account_is_verified(tmp_path):
    srv = server()
    try:
        app, _ = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        v = g.verdict(Q)
        assert v["allowed"] is False and v["code"] == "unverified" and "not verified" in v["reason"]
        g.verify()
        assert g.verdict(Q)["allowed"] is True
    finally:
        srv.close()


@pytest.mark.parametrize("kw,code", [({}, "ok"), ({"is_free": False}, "not_free"), ({"price_out_per_m": 0.5}, "not_free"),
                                     ({"price_in_per_m": None}, "not_free"), ({"min_charge_usd": 0.0034}, "not_free"),
                                     ({"request_cost": 1}, "not_free"), ({"min_plan": "starter"}, "paid_plan"),
                                     ({"free_until": "2020-01-01T00:00:00Z"}, "not_free"), ({"available_for_account": False}, "not_available"),
                                     ({"status": "down"}, "provider_down"),
                                     ({"status": "degraded", "unavailable_reason": "provider_currently_down", "routes": 0, "globally_available": False}, "provider_down")])
def test_the_model_must_be_listed_free_at_price_zero_available_and_up(tmp_path, kw, code):
    srv = server(models_body(**kw))
    try:
        app, _ = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        v = g.verdict(Q)
        assert v["code"] == code and v["allowed"] is (code == "ok"), v
        if code == "provider_down":
            assert v["wait_s"] and v["wait_s"] <= 120 and "unavailable" in v["reason"]
    finally:
        srv.close()


def test_a_model_that_is_not_listed_is_never_used(tmp_path):
    srv = server({"object": "list", "data": [PAID]})
    try:
        app, _ = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        assert g.verdict(Q)["code"] == "not_listed"
    finally:
        srv.close()


def test_the_provider_down_state_is_checked_again_after_two_minutes(tmp_path):
    srv = server(models_body(status="degraded", unavailable_reason="provider_currently_down"))
    try:
        app, clock = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        n = len(srv.get_requests)
        g.ensure_fresh()
        assert len(srv.get_requests) == n                                                # troppo presto: nessuna lettura
        clock.t += 130
        g.ensure_fresh()
        assert len(srv.get_requests) > n                                                 # dopo 2 minuti rilegge l'elenco
    finally:
        srv.close()


def test_the_free_period_end_in_the_future_is_allowed(tmp_path):
    srv = server(models_body(free_until="2999-01-01T00:00:00Z"))
    try:
        app, _ = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        assert g.verdict(Q)["allowed"] is True
    finally:
        srv.close()


# ------------------------------------------------------------------ token del giorno e richieste al minuto
@pytest.mark.parametrize("used,code", [(179000, "ok"), (180000, "tokens_low"), (199999, "tokens_low")])
def test_the_app_stops_at_90_percent_of_the_daily_tokens_reported_by_blazeapi(tmp_path, used, code):
    srv = server(usage=(200, usage_body(used=used)))
    try:
        app, clock = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        v = g.verdict(Q)
        assert v["code"] == code
        if code == "tokens_low":
            assert 0 < v["wait_s"] <= 86400 and "renew daily" in v["reason"]
    finally:
        srv.close()


def test_when_usage_is_unreadable_the_local_count_against_a_prudent_limit_applies(tmp_path):
    srv = server(usage=(200, {"surprise": {"format": 1}}))
    try:
        app, _ = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        st = g.verify()
        assert st["usage"]["limit"] is None and st["usage"]["keys"] == ["format"]        # formato non riconosciuto: le chiavi si vedono, nessun valore inventato
        snap = g.snapshot()
        assert snap["allowance"]["limit"] == 200000 and "own count" in snap["allowance"]["source"]
        g.record_outcome(Q, ok=True, tokens=179999)
        assert g.verdict(Q)["allowed"] is True
        g.record_outcome(Q, ok=True, tokens=1)
        v = g.verdict(Q)
        assert v["code"] == "tokens_low" and g.snapshot()["allowance"]["local_tokens_today"] == 180000
    finally:
        srv.close()


def test_the_local_token_count_restarts_at_the_utc_day(tmp_path):
    srv = server(usage=(200, {"x": 1}))
    try:
        app, clock = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        g.record_outcome(Q, ok=True, tokens=190000)
        assert g.verdict(Q)["code"] == "tokens_low"
        clock.t += 86400 * 1.2
        g.verify()
        assert g.verdict(Q)["allowed"] is True
    finally:
        srv.close()


def test_at_most_eight_requests_a_minute_are_sent(tmp_path):
    srv = server()
    try:
        app, clock = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        for _ in range(8):
            g.note_sent()
        v = g.verdict(Q)
        assert v["code"] == "rpm" and 0 < v["wait_s"] <= 60
        clock.t += 61
        g.verify()
        assert g.verdict(Q)["allowed"] is True
    finally:
        srv.close()


@pytest.mark.parametrize("hdr,code", [({"x-blaze-billing": "plan", "x-blaze-plan": "free"}, "ok"), ({"x-blaze-billing": "balance"}, "billed_to_balance"),
                                      ({"x-blaze-plan": "pro"}, "billed_to_balance"), ({"x-other": "1"}, "ok")])
def test_a_response_that_says_it_was_billed_outside_the_free_plan_stops_everything(tmp_path, hdr, code):
    srv = server()
    try:
        app, _ = bz_app(tmp_path, srv)
        g = app.gateway.guards["blazeapi"]
        g.verify()
        g.record_response(hdr)
        v = g.verdict(Q)
        assert v["code"] == code
        if code == "billed_to_balance":
            assert "billed outside the free allowance" in v["reason"]
            g.verify()                                                                   # un semplice rileggere non basta: serve il controllo esplicito dell'utente
            assert g.verdict(Q)["code"] == "billed_to_balance"
            g.verify(clear_alerts=True)
            assert g.verdict(Q)["allowed"] is True
    finally:
        srv.close()


def test_a_new_key_invalidates_what_was_known_about_the_old_account(tmp_path):
    srv = server()
    try:
        keys = {"v": KEY}
        cfg = copy.deepcopy(load_provider_config()); cfg["providers"]["blazeapi"]["base_url"] = srv.url
        app, _ = make_app(tmp_path, cfg=cfg, secrets=lambda n: keys["v"] if n == "blazeapi" else None, settings=Settings(allow_mock=False))
        g = app.gateway.guards["blazeapi"]
        g.verify()
        assert g.verdict(Q)["allowed"] is True
        keys["v"] = "blaze-" + "Z9y8" * 8
        assert g.verdict(Q)["code"] == "unverified"
    finally:
        srv.close()


def test_parse_usage_is_tolerant_and_never_invents_values():
    assert parse_usage({"plan": "Free", "limit": 100, "used": 40}) == {"plan": "free", "limit": 100.0, "used": 40.0, "remaining": 60.0, "balance": None, "keys": ["limit", "plan", "used"]}
    p = parse_usage({"data": {"tier": "go", "daily_limit": "550000", "remaining": 500000, "balance_usd": 0}})
    assert p["plan"] == "go" and p["limit"] == 550000 and p["used"] == 50000 and p["balance"] == 0
    assert parse_usage([1, 2]) == {"plan": None, "limit": None, "used": None, "remaining": None, "balance": None, "keys": []}


# ------------------------------------------------------------------ attraverso il Gateway
def test_a_verified_free_route_is_called_and_its_real_tokens_are_counted(tmp_path):
    srv = server(usage=(200, {"nothing": 1}))
    try:
        bz = BzFake(headers={"x-blaze-billing": "plan", "x-blaze-plan": "free"})
        app, _ = bz_app(tmp_path, srv, {("blazeapi", Q): bz})
        use_chain(app, "writing", [f"blazeapi:{Q}"])
        g = app.gateway.guards["blazeapi"]
        chat_as(app)                                                                     # ensure_fresh legge elenco e usage, poi la richiesta parte
        assert bz.calls == 1
        row = app.db.one("SELECT provider,model,ok,in_tokens,out_tokens,agent FROM provider_calls WHERE provider='blazeapi'")
        assert (row["model"], row["ok"], row["in_tokens"], row["out_tokens"], row["agent"]) == (Q, 1, 12, 3, "writing")
        assert g.snapshot()["allowance"]["local_tokens_today"] == 15 and g.verdict(Q)["allowed"] is True
    finally:
        srv.close()


def test_when_the_model_is_down_the_gateway_skips_it_and_uses_the_next_model_without_sending(tmp_path):
    srv = server(models_body(status="degraded", unavailable_reason="provider_currently_down", routes=0))
    try:
        bz, gpt = BzFake(), Fake("gpt")
        app, _ = bz_app(tmp_path, srv, {("blazeapi", Q): bz, ("cloudflare", GPT): gpt})
        use_chain(app, "writing", [f"blazeapi:{Q}", f"cloudflare:{GPT}"])
        chat_as(app)
        assert bz.calls == 0 and gpt.calls == 1 and srv.requests == []
        reason = app.gateway.why_unusable("blazeapi", Q, "notes", "text", "writing", pin=True)
        assert "unavailable right now" in reason and "provider currently down" in reason
    finally:
        srv.close()


def test_a_daily_limit_answer_pauses_the_provider_until_the_reset_and_is_remembered(tmp_path):
    srv = server()
    try:
        bz = BzFake(raises=QuotaExhausted("HTTP 429: token gratuiti del giorno esauriti", retry_after=7200.0))
        app, clock = bz_app(tmp_path, srv, {("blazeapi", Q): bz})
        use_chain(app, "writing", [f"blazeapi:{Q}"])
        with pytest.raises(Exception):
            chat_as(app)
        v = app.gateway.guards["blazeapi"].verdict(Q)
        assert v["code"] == "daily_exhausted" and 7000 < v["wait_s"] <= 7200
        rows = app.db.query("SELECT error_class FROM provider_calls WHERE provider='blazeapi'")
        assert [r["error_class"] for r in rows] == ["quota_exhausted"]
        clock.t += 7300
        app.gateway.guards["blazeapi"].verify()
        assert app.gateway.guards["blazeapi"].verdict(Q)["allowed"] is True
    finally:
        srv.close()


def test_the_daily_token_limit_message_becomes_a_quota_error_with_a_reset_not_a_minute_retry():
    srv = FakeServer(429, {"error": {"message": "Daily token limit exceeded for the free plan", "type": "rate_limit_error"}})
    try:
        with pytest.raises(QuotaExhausted) as ei:
            OpenAICompatChat(srv.url, Q, lambda: "t").chat(MSG)
        assert 60 <= ei.value.retry_after <= 86400
    finally:
        srv.close()
    srv = FakeServer(429, {"error": {"message": "Rate limit: too many requests per minute"}})        # il limite al minuto resta un limite al minuto
    try:
        with pytest.raises(ProviderError) as ei:
            OpenAICompatChat(srv.url, Q, lambda: "t").chat(MSG)
        assert not isinstance(ei.value, QuotaExhausted) and ei.value.retry_after == 60.0
    finally:
        srv.close()


def test_401_marks_the_key_rejected_and_stops_sending(tmp_path):
    srv = FakeServer(200, {}, get_routes={"/models": (200, models_body()), "/usage": (401, {"error": {"message": "Invalid API key"}})})
    try:
        bz = BzFake()
        app, _ = bz_app(tmp_path, srv, {("blazeapi", Q): bz})
        use_chain(app, "writing", [f"blazeapi:{Q}"])
        app.gateway.guards["blazeapi"].verify()
        assert gate.is_rejected("blazeapi", KEY) is True
        with pytest.raises(Exception):
            chat_as(app)
        assert bz.calls == 0
    finally:
        srv.close()


def test_403_for_the_plan_is_not_a_rejected_key_and_pauses_only_the_model(tmp_path):
    srv = server()
    try:
        bz = BzFake(raises=ProviderError("HTTP 403: model not available on the plan", retryable=False, http_status=403, error_class="plan_required"))
        app, _ = bz_app(tmp_path, srv, {("blazeapi", Q): bz})
        use_chain(app, "writing", [f"blazeapi:{Q}"])
        with pytest.raises(Exception):
            chat_as(app)
        assert gate.is_rejected("blazeapi", KEY) is False
        assert app.gateway.guards["blazeapi"].snapshot()["access"][Q]["status"] == "requires_upgrade"
    finally:
        srv.close()


# ------------------------------------------------------------------ API, cruscotto e chiavi
def test_account_endpoints_cover_blazeapi_and_the_test_request_is_opt_in(tmp_path):
    srv = server()
    try:
        bz = BzFake()
        keys = {"v": None}
        cfg = copy.deepcopy(load_provider_config()); cfg["providers"]["blazeapi"]["base_url"] = srv.url
        app, _ = make_app(tmp_path, cfg=cfg, secrets=lambda n: keys["v"] if n == "blazeapi" else None, overrides={("blazeapi", Q): bz, ("blazeapi", MM): bz},
                          settings=Settings(allow_mock=False))
        with TestClient(create_app(app, run_worker=False)) as c:
            assert c.post("/providers/blazeapi/verify", json={}).status_code == 409           # senza chiave: nessuna richiesta
            assert srv.get_requests == [] and srv.requests == []
            keys["v"] = KEY
            secrets_store.set_secret("blazeapi", KEY)
            r = c.post("/providers/blazeapi/verify", json={}).json()
            assert r["test"] is None and r["account"]["allowed"] is True and r["account"]["provider"] == "blazeapi" and bz.calls == 0
            r = c.post("/providers/blazeapi/verify", json={"test_request": True}).json()
            assert r["test"]["ok"] and bz.calls == 1 and r["account"]["access"][MM]["status"] == "ok"
            assert c.post("/providers/blazeapi/verify", json={"test_request": True, "model": "nope"}).status_code == 404
            assert c.get("/providers/blazeapi/account").json()["unit"] == "tokens"
            assert c.get("/providers/cloudflare/account").status_code == 404                  # nessuna guardia: nessuna scorciatoia
    finally:
        srv.close()


def test_a_blocked_account_refuses_the_test_request_without_sending_it(tmp_path):
    srv = server(models_body(status="down"))
    try:
        bz = BzFake()
        app, _ = bz_app(tmp_path, srv, {("blazeapi", Q): bz})
        secrets_store.set_secret("blazeapi", KEY)
        with TestClient(create_app(app, run_worker=False)) as c:
            r = c.post("/providers/blazeapi/verify", json={"test_request": True}).json()
            assert r["test"]["sent"] is False and r["test"]["blocked"]["code"] == "provider_down" and bz.calls == 0
    finally:
        srv.close()


def test_blazeapi_key_is_validated_stored_redacted_and_checked_read_only(tmp_path):
    assert secrets_store.validate("blazeapi", "abc") is not None and secrets_store.validate("blazeapi", "sk-r9k-" + "a" * 20) is not None
    assert secrets_store.validate("blazeapi", KEY) is None
    secrets_store.set_secret("blazeapi", KEY)
    assert KEY not in secrets_store.redact(f"boom {KEY}") and "***" in secrets_store.redact(f"boom {KEY}")
    assert KEY not in str(ProviderError(f"HTTP 401 for {KEY}"))
    srv = server()
    try:
        app, _ = bz_app(tmp_path, srv)
        with TestClient(create_app(app, run_worker=False)) as c:
            assert c.put("/secrets/blazeapi", json={"value": "nonsense"}).status_code == 400
            assert c.put("/secrets/blazeapi", json={"value": KEY}).json() == {"stored": True}
            r = c.post("/secrets/blazeapi/check").json()
            assert r["ok"] is True and "Key accepted" in r["detail"] and srv.requests == []
            assert KEY not in json.dumps(r) and KEY not in json.dumps(c.get("/providers").json())
            assert c.get("/providers").json()["secrets"]["blazeapi"] == {"label": "BlazeAPI", "stored": True}
    finally:
        srv.close()


def test_dashboard_shows_blazeapi_in_tokens_with_its_own_account_panel(tmp_path):
    srv = server(usage=(200, usage_body(used=50000)))
    try:
        app, _ = bz_app(tmp_path, srv, {("blazeapi", Q): BzFake(), ("cloudflare", GPT): Fake(usage={"prompt_tokens": 5, "completion_tokens": 2, "neurons": 1.5})})
        use_chain(app, "writing", [f"blazeapi:{Q}"])
        chat_as(app)
        with TestClient(create_app(app, run_worker=False)) as c:
            d = c.get("/usage").json()
            prov = c.get("/providers").json()
        bz = {p["provider"]: p for p in d["others"]}["blazeapi"]
        assert bz["unit"] == "tokens" and bz["today"]["attempts"] == 1 and {m["model"]: m for m in bz["models"]}[Q]["in_tokens"] == 12
        acc = bz["account"]
        assert acc["allowance"]["used"] == 50000 and acc["allowance"]["limit"] == 200000 and acc["allowance"]["source"] == "BlazeAPI usage endpoint"
        assert acc["window"]["limit"] == 10 and "does not promise zero data retention" in acc["warning"]
        assert d["cloudflare"]["today"]["neurons_measured"] == 0                          # token di BlazeAPI e Neurons non si mescolano
        assert prov["gates"]["blazeapi"]["unit"] == "tokens" and prov["gates"]["router9"]["unit"] == "credits"
    finally:
        srv.close()


def test_every_real_provider_with_a_credential_can_get_its_key_from_the_app():
    """Ogni credenziale del catalogo deve poter essere inserita dall'utente nell'app (Settings > AI providers) e finire nel Credential Manager."""
    cfg = load_provider_config()["providers"]
    needed = {p["credential"] for p in cfg.values() if p.get("kind") == "real" and p.get("credential")}
    assert needed <= set(secrets_store.KNOWN_NAMES) and needed <= set(secrets_store._RAW_NAMES)
    import universityagent.api as api_mod
    assert needed <= set(api_mod.SECRET_NAMES)
    assert all(secrets_store.validate(n, "x") is not None or n == "cloudflare" for n in needed - {"cloudflare"})   # ogni chiave ha un controllo di formato
