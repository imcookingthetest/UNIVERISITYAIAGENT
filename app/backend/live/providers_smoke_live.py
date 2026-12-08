"""Prova REALE e minima di ogni provider dell'app, con una sola richiesta sintetica ciascuno.

Cosa fa, in ordine, per ogni provider (mai più di UNA richiesta di generazione a modello):
  - Cloudflare: controllo del token e del catalogo (sola lettura, 0 Neurons) + una richiesta a GPT-OSS 120B attraverso il Gateway.
  - Gemini: solo se il cancello di fatturazione è aperto (dichiarazione dell'utente): elenco modelli (sola lettura) + una richiesta a Gemma 4 31B IT.
  - Router9: controllo account (piano, saldo prepagato, crediti: nessun credito speso) e, SOLO se la guardia lo ammette, la prova di accesso
    del Gateway (1 delle 5 richieste gratuite ogni 4 ore).
  - BlazeAPI: controllo account (elenco modelli e usage: 0 token) e, SOLO se la guardia lo ammette, la prova di accesso (al massimo 64 token).
  - BazaarLink: mai chiamato (nessun modello verificato come gratuito: bloccato per progetto).

Dati SINTETICI (la frase "Reply with the single word OK."), nessun contenuto di lezione. Lo script lavora su una cartella dati TEMPORANEA
(copia di prefs.json e del cancello Gemini, database nuovo): non tocca il database dell'app in uso. Le chiavi si leggono dal Credential
Manager e non vengono mai stampate. Il risultato è salvato in `results/live/providers_smoke/<data>/summary.json`.

    $env:UA_ALLOW_LIVE_AI = "1"; .venv\\Scripts\\python.exe app\\backend\\live\\providers_smoke_live.py
    # --save-state --only-bazaarlink copia lo stato verificato nelle preferenze reali
    # per escludere un provider: --skip router9 --skip gemini ; --no-chat salta la seconda richiesta a BlazeAPI
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "app" / "backend"), str(ROOT / "app" / "backend" / "live")]

import _guard  # noqa: E402

_guard.require_opt_in("providers_smoke_live")       # chiama provider reali: serve UA_ALLOW_LIVE_AI=1

from universityagent import agentcfg  # noqa: E402
from universityagent.config import Settings, data_dir, load_provider_config  # noqa: E402
from universityagent.providers import gate  # noqa: E402
from universityagent.providers.check import check_cloudflare, check_gemini  # noqa: E402
from universityagent.runtime import build_app  # noqa: E402
from universityagent.secrets_store import get_secret, redact  # noqa: E402

SKIP = {sys.argv[i + 1] for i, a in enumerate(sys.argv[:-1]) if a == "--skip"}
PROMPT = [{"role": "user", "content": "Reply with the single word OK."}]

run = ROOT / "results" / "live" / "providers_smoke" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
work = Path(tempfile.mkdtemp(prefix="ua_smoke_"))
for name in ("prefs.json", "provider_gates.json"):
    src = data_dir() / name
    if src.exists():
        shutil.copy(src, work / name)

cfg = load_provider_config()
cfg["stage_chains"] = {k: [x for x in v if not x.startswith("mock:")] for k, v in cfg["stage_chains"].items()}
app = build_app(work, settings=Settings(data_mode="synthetic", allow_mock=False, notes_interval_s=1.0), cfg=cfg)
gw = app.gateway
results: dict[str, dict] = {}


def record(name: str, **kw) -> None:
    results[name] = {k: v for k, v in kw.items()}
    print(f"[{name}]", json.dumps(kw, ensure_ascii=False, default=str)[:900])


def pinned_chat(pname: str, model: str) -> dict:
    """Una richiesta attraverso il Gateway con la catena fissata su UN solo modello: nessuna riserva, nessun cambio nascosto."""
    pin = {"assistant": {"enabled": True, "chain": [f"{pname}:{model}"]}}
    verdict = agentcfg.validate(gw, pin)
    if verdict["errors"]:
        return {"ok": False, "sent": False, "error": f"catena rifiutata: {verdict['errors']}"}
    agentcfg.apply_custom(gw, app.queue, pin, "best")
    started = time.time()
    try:
        res, used_p, used_m, _mock = gw.chat("notes", PROMPT, session_id=None, json_mode=False, max_tokens=400, agent="assistant")
    except Exception as exc:      # noqa: BLE001 - l'esito (anche un blocco della guardia) fa parte del risultato
        return {"ok": False, "sent": type(exc).__name__ != "Deferred", "error": redact(f"{type(exc).__name__}: {exc}")[:300],
                "seconds": round(time.time() - started, 2)}
    return {"ok": True, "sent": True, "answered_by": f"{used_p}:{used_m}", "text": (res.text or "").strip()[:60],
            "seconds": round(time.time() - started, 2), "in_tokens": getattr(res, "in_tokens", None), "out_tokens": getattr(res, "out_tokens", None)}


def ledger(pname: str) -> dict:
    rows = [dict(r) for r in app.db.query("SELECT ok,seconds,http_status,in_tokens,out_tokens,usage_source,cost_json,error_class FROM provider_calls WHERE provider=?", (pname,))]
    return {"rows": len(rows), "ok": sum(1 for r in rows if r["ok"]), "last": rows[-1] if rows else None}


# ---------- Cloudflare ----------
if "cloudflare" not in SKIP:
    model = "@cf/openai/gpt-oss-120b"
    chk = check_cloudflare(list(cfg["providers"]["cloudflare"]["models"]))
    record("cloudflare.check", ok=chk.get("ok"), token=chk.get("token_status"), models={m: v.get("found") for m, v in (chk.get("models") or {}).items()}, detail=chk.get("detail"))
    if chk.get("ok"):
        record("cloudflare.chat", model=model, **pinned_chat("cloudflare", model), ledger=ledger("cloudflare"),
               neurons=app.metered["cloudflare"].snapshot()["used"] if app.metered else None)

# ---------- Gemini ----------
if "gemini" not in SKIP:
    if not gate.is_open():
        record("gemini", ok=None, sent=False, note="cancello di fatturazione chiuso: nessuna richiesta a Google")
    else:
        chk = check_gemini()
        want = ["gemma-4-31b-it", "gemini-3.5-flash-lite", "gemini-3.6-flash"]
        record("gemini.check", ok=chk.get("ok"), detail=chk.get("detail"), visible={m: (m in (chk.get("models") or {})) for m in want})
        if chk.get("ok"):
            record("gemini.chat", model="gemma-4-31b-it", **pinned_chat("gemini", "gemma-4-31b-it"), ledger=ledger("gemini"))

# ---------- Router9 / BlazeAPI: solo tramite la guardia dell'account ----------
for pname in ("router9", "blazeapi", "bazaarlink"):
    if pname in SKIP:
        continue
    if not get_secret(pname):
        record(pname, ok=None, sent=False, note="nessuna chiave salvata")
        continue
    g = gw.guards[pname]
    g.verify(models=True, clear_alerts=True)
    snap = g.snapshot()
    brief = {k: snap.get(k) for k in ("status", "plan", "allowed", "code", "blocked_reason", "billing_error")}
    brief["models"] = snap.get("models")
    if pname == "router9":
        brief["credits"], brief["window"], brief["prepaid"] = snap["credits"], snap["window"], snap["prepaid"]
    else:
        brief["allowance"], brief["window"] = snap["allowance"], snap["window"]
    record(f"{pname}.account", **brief)
    for model in cfg["providers"][pname]["models"]:                  # ogni modello del catalogo, ma solo se la guardia lo ammette
        v = g.verdict(model, now=gw.clock())
        if not v["allowed"]:
            record(f"{pname}.access", ok=False, sent=False, model=model, note=f"guardia: {v['code']}: nessuna richiesta inviata")
            continue
        t = gw.access_test(pname, model)
        t.pop("account", None)
        record(f"{pname}.access", model=model, **t, ledger=ledger(pname))
        if t.get("ok") and pname in ("blazeapi", "bazaarlink") and "--no-chat" not in sys.argv:       # una risposta vera, per vedere cosa restituisce il modello
            record(f"{pname}.chat", model=model, **pinned_chat(pname, model), ledger=ledger(pname))

# --save-state: copia lo stato verificato delle guardie (mai la chiave) nelle preferenze REALI dell'app, come fa il pulsante "Check account"
if "--save-state" in sys.argv:
    real, tmp = data_dir() / "prefs.json", work / "prefs.json"
    if real.exists() and tmp.exists():
        rp, tp = json.loads(real.read_text(encoding="utf-8")), json.loads(tmp.read_text(encoding="utf-8"))
        for k in ("router9_state", "blazeapi_state", "bazaarlink_state"):
            if k in tp and f"--only-{k.split('_')[0]}" in sys.argv:
                rp[k] = tp[k]
                print("stato salvato:", k)
        real.write_text(json.dumps(rp, indent=1, ensure_ascii=False), encoding="utf-8")

run.mkdir(parents=True, exist_ok=True)
(run / "summary.json").write_text(redact(json.dumps(results, indent=1, ensure_ascii=False, default=str)), encoding="utf-8")
print("\nsalvato in", run)
shutil.rmtree(work, ignore_errors=True)
