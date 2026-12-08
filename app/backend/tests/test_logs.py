"""Schermata Log: chiamate ai modelli (riuscite e fallite) e task ancora da fare, in tempo reale, con ricerca e riquadro per modello.
Le righe sono scritte a mano in provider_calls e tasks: si prova la lettura, non i provider (FINTI, rete chiusa da conftest.py)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from helpers import make_app
from universityagent.api import create_app
from universityagent.config import load_provider_config

GPT, GEMMA26, WHISPER = "@cf/openai/gpt-oss-120b", "@cf/google/gemma-4-26b-a4b-it", "@cf/openai/whisper-large-v3-turbo"


def new_app(tmp_path):
    app, clock = make_app(tmp_path, cfg=load_provider_config())
    return app, clock


def add_call(app, ago, *, provider="cloudflare", model=GPT, stage="notes", ok=1, seconds=1.5, error=None, agent="writing",
             http=None, tin=100, tout=50, error_class=None, sid=None, mock=0):
    app.db.execute(
        "INSERT INTO provider_calls(ts,session_id,provider,model,stage,ok,seconds,cost_json,is_mock,error,agent,http_status,in_tokens,"
        "out_tokens,total_tokens,error_class) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (app.gateway.clock() - ago, sid, provider, model, stage, ok, seconds, "{}", mock, error, agent, http, tin, tout, tin + tout,
         error_class))


def add_task(app, kind="notes", state="pending", *, wait=None, not_before=0.0, error=None, sid=None, ago=5.0):
    tid = app.queue.enqueue(kind, sid, {})
    now = app.gateway.clock()
    app.db.execute("UPDATE tasks SET state=?, wait_reason=?, not_before=?, last_error=?, updated_at=? WHERE id=?",
                   (state, wait, not_before, error, now - ago, tid))
    return tid


def feed(c, **params):
    r = c.get("/logs", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_an_empty_log_is_a_valid_answer(tmp_path):
    app, _ = new_app(tmp_path)
    with TestClient(create_app(app, run_worker=False)) as c:
        d = feed(c)
    assert d["entries"] == [] and d["models"] == [] and d["total"] == 0 and d["has_more"] is False
    assert d["counts"] == {"all": 0, "ok": 0, "failed": 0, "todo": 0} and d["latest_call_id"] == 0
    assert len(d["pulse"]["buckets"]) == 48


def test_successful_and_failed_calls_are_listed_newest_first_and_the_status_filter_splits_them(tmp_path):
    app, _ = new_app(tmp_path)
    add_call(app, 300)
    add_call(app, 200, ok=0, error="HTTP 429 rate limit", http=429, error_class="rate_limited")
    add_call(app, 100, model=GEMMA26, stage="vision", agent="vision")
    with TestClient(create_app(app, run_worker=False)) as c:
        d = feed(c)
        assert [e["status"] for e in d["entries"]] == ["ok", "failed", "ok"]
        assert d["entries"][0]["model_label"] == "Gemma 4 26B (Cloudflare)" and d["entries"][0]["agent_label"] == "Vision"
        assert d["counts"] == {"all": 3, "ok": 2, "failed": 1, "todo": 0}
        failed = feed(c, status="failed")
        assert [e["http_status"] for e in failed["entries"]] == [429] and failed["entries"][0]["error_class"] == "rate_limited"
        assert failed["total"] == 1 and len(feed(c, status="ok")["entries"]) == 2
        assert feed(c, status="todo")["entries"] == []                       # una chiamata già fatta non è mai "da fare"
        assert d["latest_call_id"] >= 3


def test_the_model_panel_splits_calls_per_model_with_success_rate_tokens_and_last_error(tmp_path):
    app, _ = new_app(tmp_path)
    for i in range(3):
        add_call(app, 500 - i, tin=1000, tout=200)
    add_call(app, 50, ok=0, error="HTTP 503 unavailable", http=503, error_class="provider_unavailable")
    add_call(app, 40, model=GEMMA26, stage="vision", agent="vision", seconds=3.0)
    with TestClient(create_app(app, run_worker=False)) as c:
        d = feed(c)
        by = {m["key"]: m for m in d["models"]}
        gpt = by[f"cloudflare:{GPT}"]
        assert (gpt["calls"], gpt["ok"], gpt["failed"], gpt["tokens"]) == (4, 3, 1, 3 * 1200 + 150)
        assert gpt["label"] == "GPT-OSS 120B" and gpt["provider_label"] == "Cloudflare" and "503" in gpt["last_error"]
        assert by[f"cloudflare:{GEMMA26}"]["calls"] == 1 and by[f"cloudflare:{GEMMA26}"]["last_error"] is None
        assert abs(sum(m["share"] for m in d["models"]) - 1.0) < 0.01
        # scegliere un modello restringe le righe ma NON il pannello: gli altri modelli restano scegliibili
        one = feed(c, model=f"cloudflare:{GPT}")
        assert {e["model"] for e in one["entries"]} == {GPT} and len(one["models"]) == 2 and one["counts"]["all"] == 4


def test_search_needs_every_word_and_finds_error_text_status_codes_and_display_names(tmp_path):
    app, _ = new_app(tmp_path)
    app.db.execute("INSERT INTO sessions(id,title) VALUES('s1','Thermodynamics lecture')")
    add_call(app, 90, ok=0, error="HTTP 429: daily quota reached", http=429, error_class="quota_exhausted", sid="s1")
    add_call(app, 80, model=GEMMA26, stage="vision", agent="vision")
    add_call(app, 70, ok=0, error="timeout while reading the response", error_class="timeout")
    with TestClient(create_app(app, run_worker=False)) as c:
        assert len(feed(c, q="quota")["entries"]) == 1
        assert len(feed(c, q="429")["entries"]) == 1                         # codice HTTP
        assert len(feed(c, q="thermodynamics")["entries"]) == 1              # titolo della lezione
        assert len(feed(c, q="(cloudflare)")["entries"]) == 1                # solo nel nome mostrato: "Gemma 4 26B (Cloudflare)"
        assert len(feed(c, q="gpt-oss failed")["entries"]) == 2              # ogni parola deve comparire
        assert feed(c, q="gpt-oss succeeded")["entries"] == []
        assert len(feed(c, q="QUOTA")["entries"]) == 1                       # senza distinguere le maiuscole
        assert feed(c, q="no such thing")["entries"] == []
        counts = feed(c, q="gpt-oss")["counts"]
        assert counts == {"all": 2, "ok": 0, "failed": 2, "todo": 0}          # i contatori seguono la ricerca


def test_search_treats_percent_and_underscore_as_plain_characters(tmp_path):
    app, _ = new_app(tmp_path)
    add_call(app, 10, ok=0, error="usage at 100% of the allowance")
    add_call(app, 9, ok=0, error="plain failure")
    with TestClient(create_app(app, run_worker=False)) as c:
        assert len(feed(c, q="100%")["entries"]) == 1
        assert feed(c, q="%")["entries"][0]["error"].startswith("usage at 100%")
        assert feed(c, q="_")["entries"] == []                                 # nessuna riga contiene un trattino basso: non è un jolly


def test_the_range_limits_old_calls_but_an_open_task_is_always_listed(tmp_path):
    app, _ = new_app(tmp_path)
    add_call(app, 30)
    add_call(app, 3 * 3600)
    add_call(app, 3 * 86400)
    add_task(app, ago=10 * 86400)                                            # in coda da 10 giorni: resta da fare
    with TestClient(create_app(app, run_worker=False)) as c:
        calls = lambda **p: [e for e in feed(c, **p)["entries"] if e["type"] == "call"]
        assert len(calls(range="1h")) == 1 and len(calls(range="24h")) == 2
        assert len(calls(range="7d")) == 3 and len(calls(range="all")) == 3
        assert feed(c, range="1h", status="todo")["counts"]["todo"] == 1
        assert c.get("/logs", params={"range": "nope"}).status_code == 400
        assert c.get("/logs", params={"status": "nope"}).status_code == 400


def test_tasks_still_to_do_show_the_state_the_wait_and_never_an_invented_model(tmp_path):
    app, _ = new_app(tmp_path)
    now = app.gateway.clock()
    add_task(app, "notes", "pending")
    add_task(app, "vision", "pending", wait="quota", not_before=now + 120, error="Waiting for provider quota: today's allocation is used up")
    add_task(app, "quality", "running")
    add_task(app, "stt", "failed", error="HTTP 503 unavailable")
    add_task(app, "correction", "cancelled", error="cancelled by the user")
    done = add_task(app, "document", "done")
    with TestClient(create_app(app, run_worker=False)) as c:
        d = feed(c)
        tasks = {e["kind"]: e for e in d["entries"] if e["type"] == "task"}
        assert set(tasks) == {"notes", "vision", "quality", "stt", "correction"}      # il task concluso non compare
        assert tasks["notes"]["status"] == "pending" and tasks["notes"]["group"] == "todo"
        assert tasks["vision"]["status"] == "waiting_for_quota" and tasks["vision"]["status_label"] == "Waiting for provider quota"
        assert 100 < tasks["vision"]["retry_in_s"] <= 120 and "used up" in tasks["vision"]["error"]
        assert tasks["quality"]["status"] == "running" and tasks["stt"]["group"] == "failed" and tasks["correction"]["group"] == "cancelled"
        assert tasks["notes"]["agent_label"] == "Writing" and all(t["model"] is None for t in tasks.values())
        assert d["counts"] == {"all": 5, "ok": 0, "failed": 1, "todo": 3}
        assert d["queue"] == {"running": 1, "queued": 2, "waiting": 1, "failed": 1}
        assert {e["kind"] for e in feed(c, status="todo")["entries"]} == {"notes", "vision", "quality"}
        assert [e["kind"] for e in feed(c, status="failed")["entries"]] == ["stt"]
        assert feed(c, q="waiting quota")["entries"][0]["kind"] == "vision"
        assert done not in [e["task_id"] for e in d["entries"]]


def test_calls_and_tasks_are_merged_in_time_order_and_the_limit_reports_more(tmp_path):
    app, _ = new_app(tmp_path)
    add_call(app, 400)
    add_task(app, ago=300)
    add_call(app, 200)
    add_call(app, 100)
    with TestClient(create_app(app, run_worker=False)) as c:
        d = feed(c)
        assert [e["type"] for e in d["entries"]] == ["call", "call", "task", "call"]
        small = feed(c, limit=2)
        assert len(small["entries"]) == 2 and small["has_more"] is True and small["total"] == 4
        assert feed(c, limit=0)["entries"] != [] and len(feed(c, limit=5000)["entries"]) == 4      # limite ricondotto a 1..1000


def test_per_model_returns_the_latest_calls_of_every_model_even_when_one_model_floods_the_limit(tmp_path):
    app, _ = new_app(tmp_path)
    add_call(app, 5000, model=GEMMA26, stage="vision", agent="vision")        # il modello meno usato è anche il meno recente
    add_call(app, 4000, model=GEMMA26, stage="vision", agent="vision", ok=0, error="boom", error_class="timeout")
    for i in range(30):
        add_call(app, 100 + i)
    add_task(app)
    with TestClient(create_app(app, run_worker=False)) as c:
        flat = feed(c, limit=10)
        assert {e["model"] for e in flat["entries"] if e["type"] == "call"} == {GPT}        # senza per_model il modello poco recente sparisce
        grouped = feed(c, per_model=3)
        calls = [e for e in grouped["entries"] if e["type"] == "call"]
        assert sorted((e["model"] for e in calls)).count(GPT) == 3 and sorted((e["model"] for e in calls)).count(GEMMA26) == 2
        assert [e["ts"] for e in calls] == sorted((e["ts"] for e in calls), reverse=True)
        assert any(e["type"] == "task" for e in grouped["entries"]) and grouped["has_more"] is False
        assert {m["key"]: m["calls"] for m in grouped["models"]} == {f"cloudflare:{GPT}": 30, f"cloudflare:{GEMMA26}": 2}
        only = feed(c, per_model=3, model=f"cloudflare:{GEMMA26}", status="failed")
        assert [e["status"] for e in only["entries"] if e["type"] == "call"] == ["failed"]
        assert len([e for e in feed(c, per_model=500)["entries"] if e["type"] == "call"]) == 32   # tetto di 50 per modello: qui bastano 30 + 2


def test_the_pulse_counts_every_call_of_the_range_once(tmp_path):
    app, _ = new_app(tmp_path)
    for ago in (10, 20, 30, 2500, 3500):                                      # 24 h / 48 colonne = 1800 s: le ultime tre stanno nell'ultima
        add_call(app, ago)
    add_call(app, 40, ok=0, error="boom")
    add_call(app, 2 * 86400)                                                  # fuori da 24 h
    with TestClient(create_app(app, run_worker=False)) as c:
        p = feed(c, range="24h")["pulse"]
        assert len(p["buckets"]) == 48 and sum(b["ok"] for b in p["buckets"]) == 5 and sum(b["failed"] for b in p["buckets"]) == 1
        assert p["buckets"][-1]["ok"] == 3 and p["buckets"][-1]["failed"] == 1       # le chiamate più recenti sono nell'ultima colonna
        everything = feed(c, range="all")["pulse"]
        assert sum(b["ok"] + b["failed"] for b in everything["buckets"]) == 7


def test_long_errors_are_clipped_and_test_calls_are_flagged(tmp_path):
    app, _ = new_app(tmp_path)
    add_call(app, 5, ok=0, error="x" * 5000)
    add_call(app, 4, provider="mock", model="mock-chat", mock=1)
    with TestClient(create_app(app, run_worker=False)) as c:
        d = feed(c)
        assert len(d["entries"][1]["error"]) <= 400
        assert d["entries"][0]["is_mock"] is True and d["entries"][0]["provider_label"] == "Test"
