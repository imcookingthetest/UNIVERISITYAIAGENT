"""Profili dell'utente con nome: ognuno ha i suoi agenti, le sue catene di modelli e le sue impostazioni dell'orchestratore.
Provider FINTI, rete chiusa (conftest.py)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from helpers import make_app, mock_only_cfg
from universityagent import profiles
from universityagent.api import create_app
from universityagent.config import Settings, load_provider_config

CF = "a1b2c3d4" * 4 + ":tok_" + "Z9" * 20
WHISPER, GPT, GEMMA = "@cf/openai/whisper-large-v3-turbo", "@cf/openai/gpt-oss-120b", "@cf/google/gemma-4-26b-a4b-it"


def real_app(tmp_path, **kw):
    return make_app(tmp_path, cfg=load_provider_config(), secrets=lambda n: CF, **kw)


def agents(**over):
    body = {"audio": {"enabled": True, "chain": [f"cloudflare:{WHISPER}"]},
            "writing": {"enabled": True, "chain": [f"cloudflare:{GPT}", f"cloudflare:{GEMMA}"]},
            "vision": {"enabled": True, "chain": [f"cloudflare:{GEMMA}"]},
            "quality": {"enabled": True, "chain": [f"cloudflare:{GPT}"]},
            "correction": {"enabled": True, "chain": [f"cloudflare:{GPT}"]},
            "assistant": {"enabled": True, "chain": [f"cloudflare:{GEMMA}", f"cloudflare:{GPT}"]},
            "document": {"enabled": True}}
    body.update(over)
    return body


def save(c, **kw):
    """Salva e conferma gli avvisi (qui interessa la logica dei profili, non il testo degli avvisi)."""
    return c.put("/config/agents", json={"acknowledge": True, **kw})


# ------------------------------------------------------------------ creare, usare e tenere più profili
def test_two_named_profiles_keep_their_own_agents_and_models_and_switching_never_deletes_one(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        a = save(c, name="Exam week", base="best", agents=agents(quality={"enabled": False}, assistant={"enabled": True, "chain": [f"cloudflare:{GEMMA}"]}))
        assert a.status_code == 200, a.text
        ka = a.json()["profile"]
        assert ka.startswith("user:") and app.gateway.registry.profile == ka
        assert app.gateway.agent_enabled("quality") is False and app.gateway.chain("notes", "assistant") == [("cloudflare", GEMMA)]
        b = save(c, name="Light", base="recommended", agents=agents(writing={"enabled": True, "chain": [f"cloudflare:{GEMMA}"]}))
        kb = b.json()["profile"]
        assert kb != ka and app.gateway.registry.profile == kb
        assert app.gateway.agent_enabled("quality") is True and app.gateway.chain("notes", "writing") == [("cloudflare", GEMMA)]
        for key, quality_on, writing in ((ka, False, [("cloudflare", GPT), ("cloudflare", GEMMA)]), (kb, True, [("cloudflare", GEMMA)]),
                                         ("best", True, None)):
            assert c.put("/routing/profile", json={"profile": key}).status_code == 200
            assert app.gateway.registry.profile == key and app.gateway.agent_enabled("quality") is quality_on
            if writing:
                assert app.gateway.chain("notes", "writing") == writing
        cfg = c.get("/config/agents").json()
        assert [p["name"] for p in cfg["user_profiles"]] == ["Exam week", "Light"]
        assert cfg["profiles"][ka]["kind"] == "user" and cfg["profiles"]["best"]["kind"] == "preset"
        assert {ka, kb} <= set(cfg["presets"])                                          # si può partire da un proprio profilo


def test_profiles_survive_a_restart_and_a_deleted_profile_falls_back_to_the_default(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        key = save(c, name="Mine", base="best", agents=agents(quality={"enabled": False})).json()["profile"]
    app2, _ = real_app(tmp_path)                                                         # stessa cartella dati = riavvio
    assert app2.gateway.registry.profile == key and app2.gateway.agent_enabled("quality") is False
    with TestClient(create_app(app2, run_worker=False)) as c:
        r = c.delete(f"/config/profiles/{key}")
        assert r.status_code == 200 and r.json() == {**r.json(), "deleted": True, "now_using": "best"}
        assert app2.gateway.registry.profile == "best" and c.get("/config/agents").json()["user_profiles"] == []
        assert c.delete(f"/config/profiles/{key}").status_code == 404
        assert c.delete("/config/profiles/best").status_code == 404                      # un profilo predefinito non si cancella
    app3, _ = real_app(tmp_path)
    assert app3.gateway.registry.profile == "best"


def test_deleting_another_profile_does_not_change_the_one_in_use(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        one = save(c, name="One", base="best", agents=agents()).json()["profile"]
        two = save(c, name="Two", base="best", agents=agents()).json()["profile"]
        r = c.delete(f"/config/profiles/{one}").json()
        assert r["deleted"] is True and r["now_using"] is None and app.gateway.registry.profile == two


def test_updating_a_profile_keeps_its_name_and_creation_time_and_the_legacy_custom_slot_still_works(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        key = save(c, name="Keep", base="best", agents=agents()).json()["profile"]
        before = c.get("/config/agents").json()["user_profiles"][0]
        r = save(c, profile=key, base="best", agents=agents(quality={"enabled": False}))
        assert r.status_code == 200 and r.json()["profile"] == key
        after = c.get("/config/agents").json()["user_profiles"][0]
        assert after["name"] == "Keep" and after["created_at"] == before["created_at"] and after["updated_at"] >= before["updated_at"]
        assert save(c, profile="user:00000000", base="best", agents=agents()).status_code == 404     # profilo inesistente: mai ricreato in silenzio
        assert save(c, profile="best", base="best", agents=agents()).status_code == 404              # un predefinito non si sovrascrive
        legacy = save(c, base="best", agents=agents())                                              # chi non conosce i profili con nome: slot "custom"
        assert legacy.status_code == 200 and legacy.json()["profile"] == "custom" and app.gateway.registry.profile == "custom"
        names = [p["name"] for p in c.get("/config/agents").json()["user_profiles"]]
        assert names == ["Keep", "Custom"] or names == ["Custom", "Keep"]


# ------------------------------------------------------------------ nomi e limiti
def test_names_are_validated_and_unique_and_the_number_of_profiles_is_limited(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        def attempt(name):
            return save(c, name=name, base="best", agents=agents())
        assert attempt("").status_code == 400 and attempt("   ").status_code == 400
        assert attempt("x" * (profiles.NAME_MAX + 1)).status_code == 400
        assert attempt("Best Settings").status_code == 400                                           # nome di un profilo predefinito
        ok = attempt("  My   profile \n")
        assert ok.status_code == 200 and c.get("/config/agents").json()["user_profiles"][0]["name"] == "My profile"
        assert attempt("my PROFILE").status_code == 400                                              # unico senza badare alle maiuscole
        for i in range(profiles.MAX_PROFILES - 1):
            assert attempt(f"P{i}").status_code == 200
        full = attempt("One too many")
        assert full.status_code == 400 and "at most" in str(full.json())
        assert len(c.get("/config/agents").json()["user_profiles"]) == profiles.MAX_PROFILES


def test_rename_checks_the_new_name_but_allows_the_same_name_for_the_same_profile(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        a = save(c, name="Alpha", base="best", agents=agents()).json()["profile"]
        b = save(c, name="Beta", base="best", agents=agents()).json()["profile"]
        assert c.patch(f"/config/profiles/{b}", json={"name": "Alpha"}).status_code == 400
        assert c.patch(f"/config/profiles/{a}", json={"name": "alpha"}).status_code == 200            # stesso profilo: cambia solo le maiuscole
        assert c.patch(f"/config/profiles/{b}", json={"name": "Gamma"}).json() == {"key": b, "name": "Gamma"}
        assert c.patch("/config/profiles/user:nope", json={"name": "Z"}).status_code == 404
        assert c.patch("/config/profiles/best", json={"name": "Z"}).status_code == 404
        assert app.gateway.registry.profiles()[b]["label"] == "Gamma"


def test_an_unknown_profile_cannot_be_activated(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        assert c.put("/routing/profile", json={"profile": "user:abcdef01"}).status_code == 404
        assert c.put("/routing/profile", json={"profile": "custom"}).status_code == 404               # nulla salvato nello slot storico
        assert app.gateway.registry.profile == "best"


# ------------------------------------------------------------------ orchestratore
@pytest.mark.parametrize("bad", [{"nope": 1}, {"workers": 0}, {"workers": 7}, {"workers": 2.5}, {"workers": "3"}, {"workers": True},
                                 {"notes_interval_s": 30}, {"notes_interval_s": 99999}, {"context_chars": 100}, {"quality_every_rounds": -1}])
def test_orchestrator_settings_out_of_range_or_wrong_type_are_rejected(tmp_path, bad):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        r = c.post("/config/agents/validate", json={"agents": agents(), "orchestrator": bad}).json()
        assert r["errors"], bad
        assert save(c, name="Bad", base="best", agents=agents(), orchestrator=bad).status_code == 400
        assert c.get("/config/agents").json()["user_profiles"] == []                                  # niente è stato salvato


def test_orchestrator_settings_are_saved_with_the_profile_and_apply_immediately(tmp_path):
    app, _ = real_app(tmp_path)
    defaults = profiles.effective(app.settings, None)
    assert app.orchestrator.opts() == defaults and defaults["workers"] == 3 and defaults["notes_interval_s"] == 420.0
    with TestClient(create_app(app, run_worker=False)) as c:
        orch = {"notes_interval_s": 150, "workers": 2, "quality_every_rounds": 0, "max_corrections": 1, "context_chars": 12000}
        key = save(c, name="Tight", base="best", agents=agents(), orchestrator=orch).json()["profile"]
        assert app.orchestrator.opts() == {**defaults, **orch}
        cfg = c.get("/config/agents").json()
        assert cfg["orchestrator"]["values"] == orch and cfg["orchestrator"]["effective"]["workers"] == 2
        assert {k["id"] for k in cfg["orchestrator"]["knobs"]} == set(defaults) and all("default" in k for k in cfg["orchestrator"]["knobs"])
        c.put("/routing/profile", json={"profile": "best"})
        assert app.orchestrator.opts() == defaults                                                    # un profilo predefinito: valori predefiniti
        c.put("/routing/profile", json={"profile": key})
        assert app.orchestrator.opts()["notes_interval_s"] == 150
        assert save(c, profile=key, base="best", agents=agents()).status_code == 200                  # salvato senza valori = tutto predefinito
        assert app.orchestrator.opts() == defaults


def test_orchestrator_warnings_explain_the_consequences(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        w = c.post("/config/agents/validate", json={"agents": agents(), "orchestrator": {
            "notes_interval_s": 150, "workers": 6, "quality_every_rounds": 0, "max_corrections": 0, "context_chars": 40000}}).json()["warnings"]
        text = " ".join(w)
        assert "free daily quota" in text and "parallel workers" in text and "live review is off" in text
        assert "No correction is made automatically" in text and "large context" in text
        quiet = c.post("/config/agents/validate", json={"agents": agents(quality={"enabled": False}), "orchestrator": {"quality_every_rounds": 0}}).json()["warnings"]
        assert not any("live review" in x for x in quiet)                                            # con Quality spento non ha senso avvisare
        assert c.put("/config/agents", json={"agents": agents(), "base": "best", "name": "Warned", "orchestrator": {"workers": 6}}).status_code == 409


def test_a_hand_edited_out_of_range_value_never_reaches_the_orchestrator(tmp_path):
    app, _ = real_app(tmp_path)
    profiles.put(app.gateway.prefs, "user:feedc0de", {"name": "Broken", "base": "best", "agents": {}, "orchestrator":
                 {"workers": 99, "notes_interval_s": -5, "context_chars": "huge", "max_corrections": 2}})
    app.gateway.set_profile("user:feedc0de")
    eff = app.orchestrator.opts()
    assert eff["workers"] == 3 and eff["notes_interval_s"] == 420.0 and eff["context_chars"] == 24000 and eff["max_corrections"] == 2


def test_the_notes_interval_of_the_active_profile_decides_when_notes_are_requested(tmp_path):
    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), settings=Settings(allow_mock=True))          # predefinito: 420 s
    cid = app.lessons.create_course("Physics")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state) VALUES('S',?,'t','recording')", (cid,))
    app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('S',0,0,45,'and then the particle moves along the line')")
    app.db.execute("UPDATE sessions SET merged_through=0, notes_cursor=-1 WHERE id='S'")
    count = lambda: app.db.one("SELECT COUNT(*) n FROM tasks WHERE session_id='S' AND kind='notes'")["n"]
    clock.t = 10_000.0
    app.db.execute("UPDATE sessions SET last_notes_enqueued=? WHERE id='S'", (clock.t - 200,))
    app.orchestrator.tick()
    assert count() == 0                                                                              # 200 s < 420 s
    profiles.put(app.gateway.prefs, "user:aa000001", {"name": "Fast", "base": None, "agents": {}, "orchestrator": {"notes_interval_s": 150}})
    app.gateway.set_profile("user:aa000001")
    app.orchestrator.tick()
    assert count() == 1                                                                              # 200 s >= 150 s: con il profilo scelto scatta
    # il numero di worker del profilo attivo decide chi lavora: un worker oltre il numero scelto non prende task
    profiles.put(app.gateway.prefs, "user:aa000001", {"name": "Fast", "base": None, "agents": {}, "orchestrator": {"workers": 1}})
    assert app.orchestrator.opts()["workers"] == 1


def test_a_worker_beyond_the_profile_worker_count_stays_idle(tmp_path):
    import threading
    import time
    app, _ = make_app(tmp_path, cfg=mock_only_cfg(), settings=Settings(allow_mock=True))
    profiles.put(app.gateway.prefs, "user:aa000002", {"name": "One", "base": None, "agents": {}, "orchestrator": {"workers": 1}})
    app.gateway.set_profile("user:aa000002")
    calls = {0: 0, 1: 0}
    orch = app.orchestrator
    def run_once(kinds=None):
        calls[threading.current_thread().idx] += 1
        return False
    orch.run_once = run_once
    threads = []
    for idx in (0, 1):
        t = threading.Thread(target=orch._worker, args=(0.01, idx), daemon=True)
        t.idx = idx
        t.start()
        threads.append(t)
    time.sleep(0.3)
    orch.stop()
    for t in threads:
        t.join(timeout=2)
    assert calls[0] > 0 and calls[1] == 0                                                           # il secondo worker non prende nulla con workers=1


def test_the_orchestrator_is_described_as_plain_code_with_no_model(tmp_path):
    app, _ = real_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        info = c.get("/config/agents").json()
        assert "no AI model" in info["orchestrator"]["note"]
        assert any(s["id"] == "orchestrator" for s in info["system"])
