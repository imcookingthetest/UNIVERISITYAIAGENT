"""Riconciliazione della quota Cloudflare: importazione storica e baseline della dashboard. Nessuna rete, nessun provider."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

from helpers import Clock, add_session
from universityagent import usage_import
from universityagent.db import Database
from universityagent.neurons import NeuronQuota, QuotaBlocked, account_fingerprint
from universityagent.prefs import Prefs

MODEL = "@cf/openai/gpt-oss-120b"
WHISPER = "@cf/openai/whisper-large-v3-turbo"
T0 = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc).timestamp()


def make(tmp_path, clock=None, acct="acct-1"):
    db = Database(tmp_path / "q.db")
    clock = clock or Clock(T0)
    return NeuronQuota(db, 10000.0, None, clock, account_id=lambda: acct, prefs=Prefs(tmp_path)), db, clock


def spend(q, amount):
    r = q.reserve(stage="notes", model=MODEL, amount=amount, basis="tokens_estimated", agent="writing")
    return q.commit(r, measured=amount)


# ------------------------------------------------------------------ baseline esterna
def test_unreconciled_day_is_visible_and_never_silently_zero_confirmed(tmp_path):
    q, _, _ = make(tmp_path)
    s = q.snapshot()
    assert s["reconciled"] is False and s["baseline"] is None and s["external"] == 0 and s["last_reconciled_at"] is None


def test_baseline_is_dashboard_minus_what_the_app_recorded_so_nothing_is_counted_twice(tmp_path):
    q, _, _ = make(tmp_path)
    spend(q, 1000)
    res = q.set_baseline(7400, "dashboard")
    assert res["app_recorded"] == 1000 and res["external"] == 6400 and res["dashboard_below_ledger"] is False
    s = q.snapshot()
    assert s["reconciled"] is True and s["external"] == 6400 and s["measured"] == 1000
    assert s["used"] == 7400 and s["percent"] == 74.0                           # = dashboard, non 8400
    assert s["baseline"]["dashboard_total"] == 7400 and s["last_reconciled_at"] == T0
    spend(q, 500)                                                                # dopo la baseline si somma solo il nuovo
    assert q.snapshot()["used"] == 7900


def test_baseline_counts_towards_the_stops_and_blocks_requests_in_time(tmp_path):
    q, _, _ = make(tmp_path)
    q.set_baseline(8400, None)                                                   # 84%: 100 Neurons sotto lo stop dell'85%
    with pytest.raises(QuotaBlocked):
        q.reserve(stage="notes", model=MODEL, amount=200, basis="x", agent="writing")
    q.reserve(stage="notes", model=MODEL, amount=50, basis="x", agent="writing")
    # a 84% il lavoro discrezionale (80%) è già fermo
    with pytest.raises(QuotaBlocked):
        q.reserve(stage="quality", model=MODEL, amount=10, basis="x", agent="quality")


def test_baseline_lower_than_the_ledger_means_zero_external_and_is_flagged(tmp_path):
    q, _, _ = make(tmp_path)
    spend(q, 900)
    res = q.set_baseline(500)
    assert res["external"] == 0 and res["dashboard_below_ledger"] is True
    assert q.snapshot()["used"] == 900                                           # il registro resta prudente


def test_a_new_baseline_replaces_the_previous_one_for_the_same_day_and_the_new_day_starts_unreconciled(tmp_path):
    q, db, clock = make(tmp_path)
    q.set_baseline(3000)
    q.set_baseline(4000)
    assert db.one("SELECT COUNT(*) n FROM quota_baselines WHERE superseded=0")["n"] == 1
    assert q.snapshot()["external"] == 4000
    clock.t += 86400                                                             # giorno UTC dopo: ripartenza e NON riconciliato
    s = q.snapshot()
    assert s["external"] == 0 and s["reconciled"] is False and s["last_reconciled_day"] == "2026-12-02"


def test_baseline_validation_and_account_required(tmp_path):
    q, _, _ = make(tmp_path)
    for bad in (-1, 2_000_000):
        with pytest.raises(ValueError):
            q.set_baseline(bad)
    q2, _, _ = make(tmp_path / "x", acct=None)
    with pytest.raises(ValueError, match="account"):
        q2.set_baseline(10)


# ------------------------------------------------------------------ importazione storica
def _fixture_results(root):
    live = root / "live"
    for d in ("bench", "bench_v2", "pipeline/20261202_192145", "correction/20261202_210741"):
        (live / d).mkdir(parents=True)
    (live / "bench" / "cloudflare_20261202_191959.json").write_text(json.dumps({
        "created": "2026-12-02T19:19:59",
        "results": [
            {"provider": "cloudflare", "model": WHISPER, "task": "stt", "ok": True, "diag": {}, "neurons_estimated_from_usage": 77.9},
            {"provider": "cloudflare", "model": MODEL, "task": "writing", "ok": True, "attempts": 2,
             "diag": {"usage": {"neurons": 50.0}}, "neurons_estimated_from_usage": 90.0},
            {"provider": "gemini", "model": "g", "task": "writing", "ok": True, "diag": {"usage": {"neurons": 999}}}]}),
        encoding="utf-8")
    (live / "bench_v2" / "cloudflare_20261202_202320.jsonl").write_text(
        json.dumps({"provider": "cloudflare", "model": MODEL, "task": "writing", "ok": True, "attempts": 2,
                    "usage": {"neurons": 133.5}}) + "\n"
        + json.dumps({"provider": "gemini", "model": "g", "task": "writing", "ok": True, "usage": {"neurons": 5}}) + "\n",
        encoding="utf-8")
    calls = [
        {"provider": "cloudflare", "model": WHISPER, "stage": "stt", "ok": 0, "error": "HTTP 500: errore SIMULATO in locale",
         "cost_json": json.dumps({"requests": 1, "neurons": 34.97})},
        {"provider": "cloudflare", "model": WHISPER, "stage": "stt", "ok": 1, "cost_json": json.dumps({"requests": 1, "neurons": 34.97})},
        {"provider": "cloudflare", "model": MODEL, "stage": "notes", "ok": 1,
         "cost_json": json.dumps({"diag": {"usage": {"neurons": 78.4}}, "neurons": 78.4})},
        {"provider": "cloudflare", "model": MODEL, "stage": "notes", "ok": 0, "error": "rete: ConnectionError",
         "cost_json": json.dumps({"neurons": 121.5})},
        {"provider": "gemini", "model": "g", "stage": "quality", "ok": 1, "cost_json": json.dumps({"requests": 1})}]
    (live / "pipeline" / "20261202_192145" / "summary.json").write_text(json.dumps({"calls": calls}), encoding="utf-8")
    (live / "correction" / "20261202_210741" / "summary.json").write_text(json.dumps({
        "calls": [{"provider": "cloudflare"}] * 4 + [{"provider": "gemini"}],
        "trace": [{"kind": "correction", "model": f"cloudflare:{MODEL}", "state": "done", "attempts": 1,
                   "started_at": T0, "usage": {"neurons": 40.0}},
                  {"kind": "correction", "model": f"cloudflare:{MODEL}", "state": "done", "attempts": 2,
                   "started_at": T0, "usage": {"neurons": 60.0}},
                  {"kind": "quality", "model": "gemini:g", "state": "done", "attempts": 1, "usage": {"requests": 1}}]}),
        encoding="utf-8")
    return root


def test_reconstruction_separates_measured_estimated_and_skips_simulated_and_other_providers(tmp_path):
    rows = usage_import.reconstruct(_fixture_results(tmp_path / "results"))
    by_src = {}
    for r in rows:
        by_src[r["source"]] = by_src.get(r["source"], 0) + r["amount"]
    assert all(r["origin"] == "benchmark_import" for r in rows)
    assert not any(r["model"] == "g" for r in rows)                              # niente Gemini
    keys = [r["call_key"] for r in rows]
    assert len(keys) == len(set(keys))
    # misurati: v1 50 + v2 133.5 (tutti i tentativi inclusi) + pipeline 78.4 + correction 40+60
    assert round(by_src["measured"], 1) == 361.9
    # stimati: whisper v1 77.9 + tentativo v1 precedente (90-50=40) + whisper pipeline 34.97 + notes fallita 121.5
    #          + correction: tentativo precedente (60) + 1 chiamata senza valore (media 50)
    assert round(by_src["estimated"], 1) == round(77.9 + 40 + 34.97 + 121.5 + 60 + 50, 1)
    assert "unknown" not in by_src
    assert not any(abs(r["amount"] - 34.97) < 1e-9 and r["basis"] == "unconfirmed_failure" for r in rows)   # SIMULATO escluso
    assert {r["basis"] for r in rows if r["source"] == "estimated"} >= {"audio_seconds", "unconfirmed_failure"}


def test_historical_rows_keep_their_original_utc_day_and_never_land_on_today(tmp_path):
    rows = usage_import.reconstruct(_fixture_results(tmp_path / "results"))
    assert {r["day"] for r in rows} == {"2026-12-02"}
    q, db, clock = make(tmp_path / "db", clock=Clock(T0 + 3 * 86400))            # oggi è 3 giorni dopo
    usage_import.apply(rows, db, account_fingerprint("acct-1"))
    assert q.snapshot()["used"] == 0                                             # la quota è già ripartita: oggi non si addebita
    clock.t = T0                                                                 # nel giorno originale il consumo c'è
    s = q.snapshot()
    assert s["measured"] > 0 and s["imported_measured"] == s["measured"] and s["imported_estimated"] == s["estimated"]


def test_import_is_idempotent_and_baseline_does_not_double_count_it(tmp_path):
    rows = usage_import.reconstruct(_fixture_results(tmp_path / "results"))
    q, db, _ = make(tmp_path / "db")
    acct = account_fingerprint("acct-1")
    first = usage_import.apply(rows, db, acct)
    second = usage_import.apply(rows, db, acct)
    assert first["new"] == len(rows) and second["new"] == 0 and second["already_present"] == len(rows)
    recorded = q.snapshot()["used"]
    assert recorded > 0
    res = q.set_baseline(recorded + 1000)                                        # la dashboard ne ha 1000 in più
    assert round(res["external"], 1) == 1000.0 and round(q.snapshot()["used"], 1) == round(recorded + 1000, 1)
