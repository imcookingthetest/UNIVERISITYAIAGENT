"""Correzione Fase 4: Gemini e Cloudflare insieme, profilo Best Settings e Custom, agenti spenti, quota per modello, 429/503,
tentativi registrati, consegne tra agenti derivate dai task veri.

Tutto con provider FINTI e rete chiusa (conftest.py). Un test che usa un adapter finto prova la logica dell'app, NON un provider reale.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from helpers import Clock, make_app, mock_only_cfg, tone
from test_multiagent import _lesson
from universityagent import secrets_store
from universityagent.api import create_app
from universityagent.config import Settings, load_provider_config
from universityagent.gateway import CURRENT_TASK, Deferred
from universityagent.providers import gate
from universityagent.providers.base import ChatResult, ProviderError
from universityagent.registry import ModelRegistry
from universityagent.usage import day_of, gemini_models, seconds_to_reset

KEY = "AIza" + "x" * 35
CF = "a1b2c3d4" * 4 + ":tok_" + "Z9" * 20
WHISPER, GPT, GEMMA = "@cf/openai/whisper-large-v3-turbo", "@cf/openai/gpt-oss-120b", "@cf/google/gemma-4-26b-a4b-it"
FLASH_LITE, HYDROGEN, FLASH36 = "gemini-3.5-flash-lite", "gemini-4-hydrogen", "gemini-3.6-flash"


class Fake:
    """Adapter di prova: restituisce un testo, oppure alza un errore HTTP; registra le chiamate."""
    is_mock, supports_vision = False, True

    def __init__(self, name="x", raises=None, http=200, usage=None):
        self.name, self.raises, self.http, self.usage, self.calls, self.last = name, raises, http, usage, 0, {}

    def chat(self, messages, **kw):
        self.calls += 1
        self.last = {"http": self.http, "usage": self.usage} if self.usage else {"http": self.http}
        if self.raises:
            raise self.raises
        return ChatResult("{}", 3, 2)


def open_gemini_gate():
    secrets_store.set_secret("gemini", KEY)
    gate.open_gate("test-project", gate.CONFIRM_PHRASE)


def both_providers(tmp_path, ov, gate_open=True, **kw):
    secrets = lambda n: KEY if n == "gemini" else CF
    out = make_app(tmp_path, cfg=load_provider_config(), secrets=secrets, overrides=ov, **kw)
    if gate_open:                                  # dopo build_app: l'app punta il cancello al file nella SUA cartella dati
        open_gemini_gate()
    return out


def as_agent(agent, fn):
    tok = CURRENT_TASK.set({"task_id": None, "agent": agent, "attempt": 1, "seq": 0})
    try:
        return fn()
    finally:
        CURRENT_TASK.reset(tok)


# ------------------------------------------------------------------ Best Settings
GEMMA31, MISTRAL = "gemma-4-31b-it", "@cf/mistralai/mistral-small-3.1-24b-instruct"


def test_best_settings_assignments_match_the_requested_table():
    reg = ModelRegistry(load_provider_config(), "best")
    assert reg.chain("stt", "audio") == [("cloudflare", WHISPER)]                 # nessuna riserva automatica Gemini Transcribe
    # 2026-12-04, scelta dell'utente dopo il test reale: GPT-OSS 120B primario, Gemma 4 31B IT (Google AI Studio) come riserva
    assert reg.chain("notes", "writing") == [("cloudflare", GPT), ("gemini", GEMMA31), ("cloudflare", GEMMA)]
    assert reg.chain("vision", "vision") == [("gemini", FLASH_LITE), ("cloudflare", GEMMA)]      # Vision: modelli già provati
    assert reg.chain("quality", "quality") == [("cloudflare", GPT), ("gemini", GEMMA31), ("cloudflare", MISTRAL), ("gemini", FLASH_LITE)]
    assert reg.chain("notes", "correction") == [("cloudflare", GPT), ("gemini", GEMMA31), ("cloudflare", GEMMA)]
    assert reg.chain("notes", "assistant") == [("cloudflare", GPT), ("gemini", GEMMA31), ("cloudflare", GEMMA)]
    assert load_provider_config()["default_profile"] == "best"


QWEN, DEEPSEEK = "free/qwen3.8-27b", "deepseek/deepseek-v4-pro"


def test_gpt_oss_is_primary_gemma_31b_is_the_reserve_and_qwen_deepseek_are_never_in_a_default_chain():
    cfg = load_provider_config()
    best = ModelRegistry(cfg, "best")
    stages = {"audio": "stt", "writing": "notes", "vision": "vision", "quality": "quality", "correction": "notes", "assistant": "notes"}
    for agent, stage in ((a, s) for a, s in stages.items() if a not in ("audio", "vision")):
        for chain in (best.chain(stage, agent), best.chain(stage, None)):         # per agente e per stadio (chiamate senza agente)
            assert chain[0] == ("cloudflare", GPT) and chain[1] == ("gemini", GEMMA31), (agent, stage)
    for agent, stage in stages.items():                                           # Qwen e DeepSeek: nel catalogo, mai in una catena predefinita
        for prof in cfg["profiles"]:
            for chain in (ModelRegistry(cfg, prof).chain(stage, agent), ModelRegistry(cfg, prof).chain(stage, None)):
                assert ("blazeapi", QWEN) not in chain and ("router9", DEEPSEEK) not in chain, (prof, agent, stage)
    assert QWEN in cfg["providers"]["blazeapi"]["models"] and DEEPSEEK in cfg["providers"]["router9"]["models"]
    assert not any("qwen" in m.lower() for m in cfg["providers"]["cloudflare"]["models"])        # Qwen: solo via BlazeAPI (scelta dell'utente)
    assert "gemini-3.5-transcribe" in cfg["providers"]["gemini"]["models"]


def test_every_best_settings_model_exists_and_was_tested_for_its_task():
    cfg = load_provider_config()
    reg = ModelRegistry(cfg, "best")
    assert reg.trial_keys() == {f"gemini:{GEMMA31}"}                              # l'unico modello non ancora valutato, dichiarato
    for agent, stage in {"audio": "stt", "writing": "notes", "vision": "vision", "quality": "quality", "correction": "notes", "assistant": "notes"}.items():
        for p, m in reg.chain(stage, agent):
            info = reg.model(p, m)
            assert info is not None and info.free_tier == "yes" and info.status != "deprecated", (agent, p, m)
            if reg.is_trial(p, m):                                                # "in valutazione": mai marcato passed
                assert info.tests.get(stage) in (None, "untested") and stage in info.stages, (agent, p, m)
            else:
                assert info.tests.get(stage) == "passed", (agent, p, m)


def test_gemini_registry_ids_and_limits_match_the_user_project():
    g = load_provider_config()["providers"]["gemini"]["models"]
    expect = {"gemini-4-hydrogen": (5, 250000, 20), "gemini-3.8-flash": (5, 250000, 20), "gemini-3.6-flash": (5, 250000, 20),
              "gemini-3-flash-preview": (5, 250000, 20), "gemini-3.5-flash-lite": (15, 250000, 500), "gemini-3.1-flash-lite": (15, 250000, 500),
              "gemini-3.5-transcribe": (3, 10000, 25), "gemma-4-26b-a4b-it": (30, 16000, 14400), "gemma-4-31b-it": (30, 16000, 14400)}
    for mid, (rpm, tpm, rpd) in expect.items():
        assert (g[mid]["limits"]["rpm"], g[mid]["limits"]["tpm"], g[mid]["limits"]["rpd"]) == (rpm, tpm, rpd), mid
    for mid in ("gemini-3-flash-preview", "gemma-4-26b-a4b-it", "gemma-4-31b-it"):      # non valutati: mai marcati "passed"
        assert "passed" not in g[mid]["tests"].values()


# ------------------------------------------------------------------ Cloudflare e Gemini insieme
def test_different_agents_use_different_providers_in_the_same_session(tmp_path):
    gem, g31, cf, gpt = Fake("gemini"), Fake("gemma31"), Fake("cloudflare"), Fake("gpt-oss")
    ov = {("gemini", FLASH_LITE): gem, ("gemini", GEMMA31): g31, ("cloudflare", GPT): gpt, ("cloudflare", GEMMA): cf}
    app, _ = both_providers(tmp_path, ov)
    r = as_agent("vision", lambda: app.gateway.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"i"]))
    assert r[1:3] == ("gemini", FLASH_LITE)
    for agent, stage in (("quality", "quality"), ("writing", "notes"), ("correction", "notes"), ("assistant", "notes")):
        r = as_agent(agent, lambda: app.gateway.chat(stage, [{"role": "user", "content": "x"}], session_id=None))
        assert r[1:3] == ("cloudflare", GPT), agent                                # GPT-OSS 120B primario (scelta dell'utente)
    assert gem.calls == 1 and gpt.calls == 4 and g31.calls == 0 and cf.calls == 0   # Gemma 31B è solo la riserva: nessuna richiesta a Google
    rows = app.db.query("SELECT agent,provider,model,ok FROM provider_calls WHERE model=?", (GPT,))
    assert sorted(r["agent"] for r in rows) == ["assistant", "correction", "quality", "writing"] and all(r["ok"] for r in rows)


def test_when_gpt_oss_is_unavailable_gemma_31b_takes_over_without_a_request_burst(tmp_path):
    gpt = Fake("gpt-oss", raises=ProviderError("HTTP 503: unavailable", retryable=True), http=503)
    g31 = Fake("gemma31")
    app, _ = both_providers(tmp_path, {("cloudflare", GPT): gpt, ("gemini", GEMMA31): g31})
    for _ in range(4):
        r = as_agent("writing", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
        assert r[1:3] == ("gemini", GEMMA31)                                       # la riserva dichiarata, in ordine
    assert gpt.calls == 1 and g31.calls == 4                                       # GPT-OSS in pausa dopo il 503: nessuna raffica


def test_provider_switch_never_opens_the_billing_gate_and_keeps_the_credential(tmp_path):
    app, _ = both_providers(tmp_path, {}, gate_open=False)
    api = create_app(app, run_worker=False)
    secrets_store.set_secret("gemini", KEY)
    with TestClient(api) as c:
        r = c.put("/providers/gemini/enabled", json={"enabled": True}).json()
        assert r["enabled"] is True and r["gate_open"] is False
        why = app.gateway.why_unusable("gemini", FLASH_LITE, "vision", "image", "vision")
        assert why == gate.MESSAGE                                   # l'interruttore non supera il cancello
        assert c.put("/providers/gemini/enabled", json={"enabled": False}).json()["enabled"] is False
        assert secrets_store.get_secret("gemini") == KEY             # spegnere non cancella la chiave
        assert app.gateway.why_unusable("gemini", FLASH_LITE, "vision", "image", "vision") == "turned off in Settings (the saved key is kept)"
        assert c.put("/providers/ovh/enabled", json={"enabled": True}).status_code == 409
        assert c.put("/providers/nope/enabled", json={"enabled": True}).status_code == 404
        sw = c.get("/providers").json()["switch"]
        assert sw["gemini"] is False and sw["cloudflare"] is True


# ------------------------------------------------------------------ Custom: validazione, avvisi, persistenza
def _agents_body(base_chain=None, **over):
    body = {"audio": {"enabled": True, "chain": [f"cloudflare:{WHISPER}", "gemini:gemini-3.5-transcribe"]},
            "writing": {"enabled": True, "chain": [f"cloudflare:{GPT}"]},
            "vision": {"enabled": True, "chain": [f"gemini:{FLASH_LITE}", f"cloudflare:{GEMMA}"]},
            "quality": {"enabled": True, "chain": [f"gemini:{FLASH_LITE}", f"cloudflare:{GPT}"]},
            "correction": {"enabled": True, "chain": [f"cloudflare:{GPT}", f"gemini:{FLASH36}"]},
            "assistant": {"enabled": True, "chain": [f"cloudflare:{GPT}", f"gemini:{FLASH36}"]},
            "document": {"enabled": True}}
    body.update(over)
    return body


def test_custom_rejects_incompatible_failed_duplicate_and_required_off(tmp_path):
    app, _ = both_providers(tmp_path, {})
    with TestClient(create_app(app, run_worker=False)) as c:
        def check(**over):
            return c.post("/config/agents/validate", json={"agents": _agents_body(**over)}).json()
        e = check(audio={"enabled": True, "chain": [f"cloudflare:{GPT}"]})["errors"]
        assert any("accepts audio" in x for x in e)                                       # modalità incompatibile
        e = check(writing={"enabled": True, "chain": ["gemini:gemini-3.1-flash-lite"]})["errors"]
        assert any("failed" in x.lower() for x in e)                                      # bocciato nel test reale per la scrittura
        e = check(quality={"enabled": True, "chain": [f"cloudflare:{GPT}", f"cloudflare:{GPT}"]})["errors"]
        assert any("twice" in x for x in e)
        e = check(audio={"enabled": False})["errors"]
        assert any("Audio is required" in x for x in e)
        e = check(vision={"enabled": True, "chain": ["gemini:gemini-2.5-flash"]})["errors"]
        assert any("deprecated" in x.lower() for x in e)
        e = check(vision={"enabled": True, "chain": ["mock:mock-chat"]})["errors"]
        assert any("not a model this app can use" in x for x in e)
        assert c.put("/config/agents", json={"agents": _agents_body(audio={"enabled": True, "chain": [f"cloudflare:{GPT}"]})}).status_code == 400


def test_custom_needs_acknowledgement_for_warnings_then_persists_across_restart(tmp_path):
    app, _ = both_providers(tmp_path, {})
    body = _agents_body(vision={"enabled": True, "chain": ["gemini:gemini-3.8-flash"]},          # non valutato per la visione
                        quality={"enabled": False})
    with TestClient(create_app(app, run_worker=False)) as c:
        r = c.put("/config/agents", json={"agents": body, "base": "best"})
        assert r.status_code == 409
        detail = r.json()["detail"]
        assert any("not tested" in w for w in detail["warnings"]) and any("Quality off" in x for x in detail["effects"])
        assert any("no backup" in w.lower() for w in detail["warnings"])
        ok = c.put("/config/agents", json={"agents": body, "base": "best", "acknowledge": True})
        assert ok.status_code == 200
        cfg = c.get("/config/agents").json()
        assert cfg["profile"] == "custom"
        vis = next(a for a in cfg["agents"] if a["id"] == "vision")
        assert [m["key"] for m in vis["chain"]] == ["gemini:gemini-3.8-flash"]
        assert next(a for a in cfg["agents"] if a["id"] == "quality")["enabled"] is False
    app2, _ = both_providers(tmp_path, {})                                  # stessa cartella dati = riavvio dell'app
    assert app2.gateway.registry.profile == "custom"
    assert app2.gateway.chain("vision", "vision") == [("gemini", "gemini-3.8-flash")]
    assert app2.gateway.agent_enabled("quality") is False
    with TestClient(create_app(app2, run_worker=False)) as c:
        assert c.put("/routing/profile", json={"profile": "best"}).status_code == 200         # tornare a Best non cancella Custom
        assert c.get("/config/agents").json()["custom"]["agents"]["quality"]["enabled"] is False
        assert c.put("/routing/profile", json={"profile": "custom"}).status_code == 200


def test_custom_choice_is_never_replaced_silently(tmp_path):
    """Il modello scelto resta l'unico tentato: se non è disponibile il task aspetta, non passa a un altro."""
    gem36, cf = Fake("g"), Fake("c")
    ov = {("gemini", FLASH36): gem36, ("cloudflare", GPT): cf}
    app, _ = both_providers(tmp_path, ov, settings=Settings(allow_mock=False))
    with TestClient(create_app(app, run_worker=False)) as c:
        body = _agents_body(writing={"enabled": True, "chain": [f"gemini:{FLASH36}"]})
        assert c.put("/config/agents", json={"agents": body, "base": "best", "acknowledge": True}).status_code == 200
    r = as_agent("writing", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    assert r[1:3] == ("gemini", FLASH36) and cf.calls == 0
    gem36.raises = ProviderError("HTTP 503: high demand", retryable=True)
    with pytest.raises(ProviderError):
        as_agent("writing", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    assert cf.calls == 0                                                     # Cloudflare non è stato usato al suo posto


# ------------------------------------------------------------------ agenti spenti: i task spariscono dalla pipeline
def test_turning_off_optional_agents_removes_their_tasks(tmp_path):
    cfg = mock_only_cfg()
    app, clock = make_app(tmp_path, cfg=cfg, settings=Settings(allow_mock=True, notes_interval_s=0, quality_every_rounds=1))
    with TestClient(create_app(app, run_worker=False)) as c:
        sid = _lesson(app, tmp_path, seconds=90)
        img = tmp_path / "p.png"
        Image.new("RGB", (40, 40), "white").save(img)
        iid = app.lessons.add_image(sid, str(img), stage=False)
        assert app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind='vision'")["n"] == 1        # prima: la foto va a Vision
        body = _agents_body(vision={"enabled": False}, quality={"enabled": False}, correction={"enabled": False},
                            document={"enabled": False}, assistant={"enabled": False})
        r = c.put("/config/agents", json={"agents": body, "base": "best", "acknowledge": True}).json()
        assert r["cancelled_tasks"] >= 1                                      # il task di visione in coda è stato tolto
        assert app.db.one("SELECT state FROM tasks WHERE kind='vision'")["state"] == "cancelled"
        img2 = tmp_path / "q.png"
        Image.new("RGB", (40, 40), "black").save(img2)
        iid2 = app.lessons.add_image(sid, str(img2), stage=False)
        assert app.db.one("SELECT status FROM images WHERE id=?", (iid2,))["status"] == "skipped"   # salvata, non analizzata
        assert app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind='vision'")["n"] == 1             # nessun nuovo task
        assert c.post(f"/sessions/{sid}/chat", json={"text": "hi"}).status_code == 400              # assistente spento
        app.lessons.stop_lesson(sid)
        while app.orchestrator.run_once():
            pass
        assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
        assert app.db.one("SELECT COUNT(*) n FROM tasks WHERE kind IN ('quality','correction','chat')")["n"] == 0


# ------------------------------------------------------------------ 429 / 503 / Retry-After / tentativi
def test_429_with_retry_after_pauses_only_that_model_and_never_loops(tmp_path):
    limited = Fake("limited", raises=ProviderError("HTTP 429: limite di richieste", retry_after=45.0, retry_after_given=True), http=429)
    backup = Fake("backup")
    ov = {("gemini", FLASH_LITE): limited, ("cloudflare", GEMMA): backup}
    app, clock = both_providers(tmp_path, ov)
    r = as_agent("vision", lambda: app.gateway.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"i"]))
    assert r[1:3] == ("cloudflare", GEMMA) and limited.calls == 1             # un tentativo, poi la riserva configurata
    cd = app.gateway.cooldown("gemini", FLASH_LITE)
    assert cd and 44 <= cd["seconds_left"] <= 45 and "429" in cd["label"]      # rispetta Retry-After
    for _ in range(5):
        as_agent("vision", lambda: app.gateway.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"i"]))
    assert limited.calls == 1                                                  # nessun nuovo tentativo mentre dura la pausa
    other = app.gateway.why_unusable("gemini", FLASH36, "quality", "text", "quality")
    assert other is None or "429" not in other                                 # gli altri modelli Gemini non sono fermi
    clock.t += 46
    assert app.gateway.cooldown("gemini", FLASH_LITE) is None
    as_agent("vision", lambda: app.gateway.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"i"]))
    assert limited.calls == 2


def test_repeated_429_backoff_is_exponential_and_bounded(tmp_path):
    err = ProviderError("HTTP 429: limite di richieste", retry_after=60.0, retry_after_given=False)
    limited = Fake("l", raises=err, http=429)
    app, clock = both_providers(tmp_path, {("gemini", FLASH_LITE): limited, ("cloudflare", GEMMA): Fake()})
    app.gateway.jitter = lambda: 1.0                  # il jitter ha un test suo (test_retry_health.py); qui si verifica la progressione
    waits = []
    for _ in range(7):
        as_agent("vision", lambda: app.gateway.chat("vision", [{"role": "user", "content": "x"}], session_id=None, images=[b"i"]))
        cd = app.gateway.cooldown("gemini", FLASH_LITE)
        waits.append(round(cd["seconds_left"]))
        clock.t += cd["seconds_left"] + 1
    assert waits[:3] == [60, 120, 240] and max(waits) <= 900                    # esponenziale, con tetto


def test_503_is_recorded_pauses_the_model_and_falls_back_only_to_the_configured_backup(tmp_path):
    down = Fake("h", raises=ProviderError("HTTP 503: This model is currently experiencing high demand", retryable=True), http=503)
    cf = Fake("cf")
    app, clock = both_providers(tmp_path, {("gemini", HYDROGEN): down, ("cloudflare", GPT): cf})
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["writing"] = [f"gemini:{HYDROGEN}", f"cloudflare:{GPT}"]
    r = as_agent("writing", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    assert r[1:3] == ("cloudflare", GPT)
    row = app.db.one("SELECT ok,http_status,error_code,agent FROM provider_calls WHERE model=?", (HYDROGEN,))
    assert (row["ok"], row["http_status"], row["error_code"], row["agent"]) == (0, 503, "http_503", "writing")
    cd = app.gateway.cooldown("gemini", HYDROGEN)
    assert cd and "503" in cd["label"] and cd["seconds_left"] <= 600
    for _ in range(4):
        as_agent("writing", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    assert down.calls == 1                                                      # niente ritentativi a raffica


def test_every_attempt_is_a_row_with_attempt_http_status_and_honest_token_source(tmp_path):
    usage = {"promptTokenCount": 120, "candidatesTokenCount": 30, "totalTokenCount": 190}      # 40 = "pensiero", nel totale
    gem = Fake("g", usage=usage)
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): gem})
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["quality"] = [f"gemini:{GEMMA31}"]      # il test riguarda la contabilità Google, non il default
    tok = CURRENT_TASK.set({"task_id": None, "agent": "quality", "attempt": 2, "seq": 3})
    try:
        app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None)
    finally:
        CURRENT_TASK.reset(tok)
    r = app.db.one("SELECT attempt,seq,http_status,usage_source,in_tokens,out_tokens,total_tokens FROM provider_calls")
    assert (r["attempt"], r["seq"], r["http_status"], r["usage_source"]) == (2, 3, 200, "measured")
    assert (r["in_tokens"], r["out_tokens"], r["total_tokens"]) == (120, 30, 190)
    quiet = Fake("q")                                                                           # il provider non restituisce token
    app.gateway.overrides[("gemini", GEMMA31)] = quiet
    as_agent("quality", lambda: app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None))
    r2 = app.db.query("SELECT usage_source,in_tokens,out_tokens,total_tokens FROM provider_calls ORDER BY id")[-1]
    assert r2["usage_source"] == "none" and r2["total_tokens"] is None                          # mai inventati (il finto Fake restituisce 3/2 ma non come uso)
    from universityagent.usage import recent_calls
    calls = recent_calls(app.gateway, None)
    assert calls[1]["in_tokens"] == 120 and calls[0]["in_tokens"] is None


def test_google_thinking_tokens_are_counted_as_output_tokens(tmp_path):
    """Misura reale di Gemma 4 31B: 59 in, 44 di risposta, 346 di ragionamento, totale 449. Senza i token di ragionamento l'uso
    risulterebbe 44 invece di 390 e il TPM da 16.000 verrebbe sottostimato."""
    usage = {"promptTokenCount": 59, "candidatesTokenCount": 44, "thoughtsTokenCount": 346, "totalTokenCount": 449}
    app, _ = both_providers(tmp_path, {("gemini", GEMMA31): Fake("g", usage=usage)})
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["quality"] = [f"gemini:{GEMMA31}"]
    as_agent("quality", lambda: app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None))
    r = app.db.one("SELECT in_tokens,out_tokens,total_tokens FROM provider_calls")
    assert (r["in_tokens"], r["out_tokens"], r["total_tokens"]) == (59, 390, 449)


def test_usage_dashboard_keeps_cloudflare_neurons_and_gemini_requests_apart(tmp_path):
    app, clock = both_providers(tmp_path, {("gemini", GEMMA31): Fake(usage={"promptTokenCount": 10, "candidatesTokenCount": 5}),
                                           ("cloudflare", GPT): Fake(usage={"prompt_tokens": 50, "completion_tokens": 20, "neurons": 4.5})})
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["writing"] = [f"cloudflare:{GPT}"]
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["quality"] = [f"gemini:{GEMMA31}"]      # un agente per provider: i due conteggi restano separati
    as_agent("quality", lambda: app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None))
    as_agent("writing", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    with TestClient(create_app(app, run_worker=False)) as c:
        d = c.get("/usage").json()
    g = {m["model"]: m for m in d["gemini"]["models"]}[GEMMA31]
    assert g["rpd_used"] == 1 and g["rpm_used"] == 1 and g["rpd_remaining"] == 14399 and g["in_tokens"] == 10 and g["out_tokens"] == 5
    assert g["limits"]["rpm"] == 30 and g["status"] == "Available"
    assert d["gemini"]["reset"]["label"] == "midnight Pacific time"
    cf = d["cloudflare"]
    assert cf["neurons"]["measured"] == 4.5 and cf["today"]["neurons_measured"] == 4.5       # Neurons: solo Cloudflare
    assert "neurons_measured" in d["gemini"]["today"] and d["gemini"]["today"]["neurons_measured"] == 0
    kinds = {x["provider"]: x for x in d["calls"]}
    assert kinds["cloudflare"]["neurons"] == 4.5 and kinds["gemini"]["neurons"] is None
    assert kinds["gemini"]["in_tokens"] == 10 and kinds["cloudflare"]["in_tokens"] == 50


# ------------------------------------------------------------------ limiti per modello, modificabili
def test_model_limits_are_editable_and_enforced_with_the_80_percent_margin(tmp_path):
    gem = Fake("g")
    app, _ = both_providers(tmp_path, {("gemini", FLASH36): gem, ("cloudflare", GPT): Fake()}, settings=Settings(allow_mock=False))
    app.gateway.cfg["profiles"]["best"]["agent_chains"]["correction"] = [f"gemini:{FLASH36}"]
    with TestClient(create_app(app, run_worker=False)) as c:
        assert c.put(f"/models/gemini/{FLASH36}/limits", json={"rpd": 5}).json()["limits"]["rpd"] == 5
        assert c.put(f"/models/gemini/{FLASH36}/limits", json={"rpd": 0}).status_code == 400
        assert c.put(f"/models/cloudflare/{GPT}/limits", json={"rpd": 5}).status_code == 404       # Cloudflare usa i Neurons, non RPD
    assert app.gateway.limits("gemini", FLASH36)["source"] == "user"
    for _ in range(4):                                                       # 80% di 5 = 4 richieste
        as_agent("correction", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    with pytest.raises(Deferred) as e:
        as_agent("correction", lambda: app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None))
    assert e.value.code in ("provider", "quota") and gem.calls == 4
    m = {x["model"]: x for x in gemini_models(app.gateway, app.gateway.clock())}[FLASH36]
    assert m["rpd_used"] == 4 and m["rpd_remaining"] == 1 and m["rpd_remaining_before_stop"] == 0 and m["status"] == "Daily limit reached"
    with TestClient(create_app(app, run_worker=False)) as c:
        c.delete(f"/models/gemini/{FLASH36}/limits")
    assert app.gateway.limits("gemini", FLASH36)["rpd"] == 20 and app.gateway.limits("gemini", FLASH36)["source"] == "registry"


def test_gemini_daily_quota_resets_at_midnight_pacific_not_utc():
    from datetime import datetime, timezone
    t = datetime(2026, 12, 4, 8, 0, 0, tzinfo=timezone.utc).timestamp()          # 00:00 PST (UTC-8 in December)
    assert day_of("gemini", t - 1) == "2026-12-03" and day_of("gemini", t) == "2026-12-04"
    assert day_of("cloudflare", t - 1) == "2026-12-04"                            # il giorno UTC è già cambiato 8 ore prima
    assert abs(seconds_to_reset("gemini", t) - 86400) < 1 and abs(seconds_to_reset("gemini", t - 3600) - 3600) < 1
    assert abs(seconds_to_reset("cloudflare", t) - 57600) < 1                     # 16 ore a 00:00 UTC


def test_per_agent_daily_request_limit_waits_instead_of_failing(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    with TestClient(create_app(app, run_worker=False)) as c:
        body = _agents_body()
        body["quality"]["max_requests_day"] = 1
        assert c.put("/config/agents", json={"agents": body, "base": "best", "acknowledge": True}).status_code == 200
    app.gateway.overrides[("mock", "mock-chat")] = Fake("m")
    app.gateway.overrides[("mock", "mock-chat")].is_mock = True
    as_agent("quality", lambda: app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None))
    app.db.execute("UPDATE provider_calls SET is_mock=0")                     # il limite conta le chiamate a provider veri
    with pytest.raises(Deferred) as e:
        as_agent("quality", lambda: app.gateway.chat("quality", [{"role": "user", "content": "x"}], session_id=None))
    assert e.value.code == "quota" and "daily request limit" in e.value.reason


# ------------------------------------------------------------------ consegne tra agenti: derivate dall'esecuzione vera
def test_handoffs_come_from_real_task_relations_produced_by_the_orchestrator(tmp_path):
    """Sessione eseguita dall'orchestratore vero con provider finti: nessuna riga inserita a mano."""
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), settings=Settings(allow_mock=True, notes_interval_s=0))
    sid = _lesson(app, tmp_path, seconds=100)
    while app.orchestrator.run_once():                                        # prima la trascrizione dei blocchi audio
        pass
    app.orchestrator.tick()                                                   # poi un giro di appunti con riferimento all'audio consumato
    while app.orchestrator.run_once():
        pass
    app.lessons.stop_lesson(sid)
    while app.orchestrator.run_once():
        pass
    assert app.db.one("SELECT state FROM sessions WHERE id=?", (sid,))["state"] == "completed"
    hs = app.queue.handoffs(sid)
    pairs = {(h["from_kind"], h["to_kind"]) for h in hs}
    assert ("stt", "notes") in pairs and ("finalize", "quality") in pairs
    tasks = {t["id"]: t for t in app.queue.trace(sid)}
    for h in hs:                                                              # ogni consegna punta a task che esistono davvero
        assert h["from_task"] in tasks and h["to_task"] in tasks
        assert tasks[h["from_task"]]["agent"] == h["from_agent"] and tasks[h["to_task"]]["agent"] == h["to_agent"]
        assert h["at"] == tasks[h["to_task"]]["created_at"] and h["payload"] and h["status"] in (
            "pending", "running", "retrying", "completed", "failed", "waiting_for_quota", "waiting_for_provider", "cancelled")
    stt_notes = next(h for h in hs if (h["from_kind"], h["to_kind"]) == ("stt", "notes"))
    assert stt_notes["payload"] == "Transcript segments" and stt_notes["detail"].startswith("audio blocks")
    with TestClient(create_app(app, run_worker=False)) as c:
        assert c.get(f"/sessions/{sid}/trace").json()["handoffs"] == hs


def test_no_handoff_without_a_real_relation(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    sid = _lesson(app, tmp_path, seconds=50)
    assert app.queue.handoffs(sid) == []                                      # solo task audio in coda: nessun passaggio inventato


# ------------------------------------------------------------------ migrazione 11
def test_migration_11_is_additive_idempotent_and_keeps_rows(tmp_path):
    import sqlite3
    from universityagent.db import Database
    db = Database(tmp_path / "x.db")
    cid = db.execute("INSERT INTO courses(name) VALUES('C')")
    db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('S',?,'t','processing')", (cid,))
    db.execute("INSERT INTO provider_calls(ts,session_id,provider,model,stage,ok,seconds,cost_json,is_mock) VALUES(1,'S','gemini','m','notes',1,1,'{}',0)")
    with sqlite3.connect(db.path) as c:
        c.execute("DELETE FROM schema_migrations WHERE version=11")
    Database(db.path)                                                         # riapplicata: nessun errore, nessuna riga persa
    assert db.one("SELECT COUNT(*) n FROM provider_calls")["n"] == 1
    cols = {r["name"] for r in db.query("PRAGMA table_info(provider_calls)")}
    assert {"attempt", "seq", "http_status", "usage_source", "total_tokens", "retry_after"} <= cols


def test_every_model_note_shown_in_the_interface_is_english():
    """Le note dei modelli compaiono nell'editor ("Limitations"): l'interfaccia è solo inglese. Segnale: parole italiane comuni."""
    import re
    italian = re.compile(r"\b(il|della|sul|che|spesso|richieste|giorno|più|ma|escluso|ottimo|lento|deprecato)\b", re.I)
    cfg = load_provider_config()
    bad = [(p, m, d["notes"]) for p, pv in cfg["providers"].items() for m, d in pv.get("models", {}).items()
           if isinstance(d.get("notes"), str) and italian.search(d["notes"])]
    assert not bad, bad
