"""Cruscotto d'uso dei provider: Cloudflare (Neurons) e Gemini (RPM/TPM/RPD per modello) restano separati, mai sommati.

Fonti, tutte registrate dall'app (niente valori inventati):
- provider_calls: una riga per OGNI tentativo verso un provider (un nuovo tentativo di un task = un'altra riga);
- model_usage + finestra dei 60 s del Gateway: i contatori che il limitatore usa davvero prima di inviare;
- NeuronQuota: registro Neurons di Cloudflare (misurati, stimati, prenotati).
I token compaiono solo se il provider li ha restituiti (`usage_source='measured'`); altrimenti sono "non riportati".
"""
from __future__ import annotations

import json
from datetime import datetime, time as dtime, timedelta, timezone

from .providers import gate
from .quota import seconds_to_utc_midnight, utc_day

try:                                    # il reset giornaliero delle richieste Gemini segue la mezzanotte del Pacifico
    from zoneinfo import ZoneInfo
    _PT = ZoneInfo("America/Los_Angeles")
except Exception:                       # senza database dei fusi: UTC-8 (ora solare), segnalato nell'etichetta
    _PT = timezone(timedelta(hours=-8))

RESET_LABEL = {"gemini": "midnight Pacific time", "cloudflare": "00:00 UTC"}


def day_of(provider: str, ts: float) -> str:
    """Giorno di contabilità della quota giornaliera di un provider."""
    if provider == "gemini":
        return datetime.fromtimestamp(ts, _PT).strftime("%Y-%m-%d")
    return utc_day(ts)


def day_start(provider: str, ts: float) -> float:
    if provider == "gemini":
        d = datetime.fromtimestamp(ts, _PT).date()
        return datetime.combine(d, dtime(0), tzinfo=_PT).timestamp()
    return ts - ts % 86400


def seconds_to_reset(provider: str, ts: float) -> float:
    if provider == "gemini":
        d = datetime.fromtimestamp(ts, _PT).date() + timedelta(days=1)
        return max(0.0, datetime.combine(d, dtime(0), tzinfo=_PT).timestamp() - ts)
    return seconds_to_utc_midnight(ts)


def _neurons(cost_json: str | None) -> tuple[float | None, str | None]:
    try:
        c = json.loads(cost_json or "{}")
    except ValueError:
        return None, None
    n = c.get("neurons")
    return (float(n) if isinstance(n, (int, float)) else None), c.get("neurons_source")


_COLS = "ok,seconds,cost_json,http_status,in_tokens,out_tokens,usage_source,agent,model,error_code,error_class,fallback_from,task_id,ts"


def _agg(rows) -> dict:
    """Somme su righe di provider_calls (tentativi). Un tentativo fallito non è mai conteggiato come riuscito: se la risposta è
    arrivata ma non era valida (error_class='invalid_output') è un fallimento, con i suoi token (sono stati consumati davvero)."""
    out = {"attempts": 0, "ok": 0, "failed": 0, "in_tokens": 0, "out_tokens": 0, "calls_with_tokens": 0,
           "calls_without_tokens": 0, "n429": 0, "n503": 0, "other_http_errors": 0, "network_errors": 0, "timeouts": 0,
           "invalid_outputs": 0, "fallbacks": 0, "neurons_measured": 0.0, "neurons_estimated": 0.0, "seconds": 0.0, "timed": 0}
    tasks: set = set()
    for r in rows:
        out["attempts"] += 1
        out["ok" if r["ok"] else "failed"] += 1
        if r["task_id"] is not None:
            tasks.add(r["task_id"])
        if r["fallback_from"]:
            out["fallbacks"] += 1
        if r["usage_source"] == "measured":
            out["calls_with_tokens"] += 1
            out["in_tokens"] += r["in_tokens"] or 0
            out["out_tokens"] += r["out_tokens"] or 0
        elif r["ok"]:
            out["calls_without_tokens"] += 1
        if not r["ok"]:
            h, cls = r["http_status"], r["error_class"]
            if cls == "invalid_output":
                out["invalid_outputs"] += 1
            elif cls == "timeout":
                out["timeouts"] += 1
            elif h == 429:
                out["n429"] += 1
            elif h == 503:
                out["n503"] += 1
            elif h is not None and h >= 400:
                out["other_http_errors"] += 1
            else:
                out["network_errors"] += 1
        n, src = _neurons(r["cost_json"])
        if n is not None and src in ("measured", "estimated"):
            out["neurons_" + src] += n
        if r["ok"] and r["seconds"] is not None:
            out["seconds"] += r["seconds"]
            out["timed"] += 1
    out["avg_seconds"] = round(out["seconds"] / out["timed"], 2) if out["timed"] else None
    out["tasks"] = len(tasks)
    out["calls_per_task"] = round(out["attempts"] / len(tasks), 2) if tasks else None
    out["success_rate"] = round(out["ok"] / out["attempts"], 3) if out["attempts"] else None
    out["avg_in_tokens"] = round(out["in_tokens"] / out["calls_with_tokens"]) if out["calls_with_tokens"] else None
    for k in ("neurons_measured", "neurons_estimated", "seconds"):
        out[k] = round(out[k], 2)
    return out


def _group(rows, key: str) -> list[dict]:
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r[key] or "unknown", []).append(r)
    return sorted(({key: k, **_agg(v)} for k, v in groups.items()), key=lambda g: -g["attempts"])


def gemini_models(gw, now: float) -> list[dict]:
    """Quota per modello Gemini: limiti (modificabili), uso corrente, richieste restanti, errori, stato."""
    p = gw.cfg["providers"].get("gemini", {})
    day, start = day_of("gemini", now), day_start("gemini", now)
    usage = {r["model"]: r for r in gw.db.query("SELECT model,requests,tokens FROM model_usage WHERE day=? AND provider='gemini'", (day,))}
    rows = gw.db.query(f"SELECT {_COLS} FROM provider_calls WHERE provider='gemini' AND ts>=? ORDER BY id", (start,))
    by_model: dict[str, list] = {}
    for r in rows:
        by_model.setdefault(r["model"], []).append(r)
    gate_open, enabled = gate.is_open(), gw.provider_enabled("gemini")
    out = []
    for mid, m in p.get("models", {}).items():
        lim = gw.limits("gemini", mid)
        win = gw.window_snapshot("gemini", mid, now)
        agg = _agg(by_model.get(mid, []))
        used = usage[mid]["requests"] if mid in usage else 0
        rpd, rpm, tpm = lim.get("rpd"), lim.get("rpm"), lim.get("tpm")
        cap = max(1, int(rpd * gw.model_safety)) if rpd else None
        cd = gw.cooldown("gemini", mid, now)
        if not enabled:
            status, tone = "Provider is turned off", "mute"
        elif not gate_open:
            status, tone = gate.MESSAGE, "err"
        elif m.get("status") == "deprecated":
            status, tone = "Deprecated", "mute"
        elif cd:
            status, tone = f"{cd['label']}: retry in {int(cd['seconds_left'])} s", "warn"
        elif cap is not None and used >= cap:
            status, tone = "Daily limit reached", "err"
        elif rpm and win["requests"] >= max(1, int(rpm * gw.model_safety)):
            status, tone = "Per-minute limit: waiting", "warn"
        elif tpm and win["tokens"] >= tpm * gw.model_safety:
            status, tone = "Per-minute token limit: waiting", "warn"
        else:
            status, tone = "Available", "ok"
        last_err = next((r for r in reversed(by_model.get(mid, [])) if not r["ok"]), None)
        out.append({
            "model": mid, "display": m.get("display", mid), "free_tier": m.get("free_tier"), "deprecated": m.get("status") == "deprecated",
            "limits": lim, "rpm_used": win["requests"], "tpm_used": win["tokens"], "tpm_includes_estimates": win["estimated"],
            "rpd_used": used, "rpd_stop_at": cap, "rpd_remaining": max(0, rpd - used) if rpd else None,
            "rpd_remaining_before_stop": max(0, cap - used) if cap else None,
            "status": status, "tone": tone, "cooldown": cd,
            "last_error": ({"code": last_err["error_code"], "http": last_err["http_status"], "at": last_err["ts"]} if last_err else None),
            **agg})
    return out


def cloudflare_models(gw, now: float) -> list[dict]:
    p = gw.cfg["providers"].get("cloudflare", {})
    rows = gw.db.query(f"SELECT {_COLS} FROM provider_calls WHERE provider='cloudflare' AND ts>=?", (day_start("cloudflare", now),))
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["model"], []).append(r)
    return [{"model": mid, "display": m.get("display", mid), **_agg(by.get(mid, []))} for mid, m in p.get("models", {}).items()
            if mid in by or m.get("status") != "deprecated"]


def recent_calls(gw, session_id: str | None, limit: int = 60) -> list[dict]:
    sql = ("SELECT id,ts,session_id,provider,model,stage,ok,seconds,cost_json,is_mock,error_code,error_class,request_chars,error,task_id,agent,"
           "in_tokens,out_tokens,attempt,seq,http_status,usage_source,total_tokens,fallback_from FROM provider_calls")
    args: tuple = ()
    if session_id:
        sql, args = sql + " WHERE session_id=?", (session_id,)
    out = []
    for r in gw.db.query(sql + " ORDER BY id DESC LIMIT ?", (*args, limit)):
        n, src = _neurons(r["cost_json"])
        out.append({"id": r["id"], "ts": r["ts"], "agent": r["agent"], "provider": r["provider"], "model": r["model"], "stage": r["stage"],
                    "task_id": r["task_id"], "attempt": r["attempt"], "seq": r["seq"], "ok": bool(r["ok"]), "is_mock": bool(r["is_mock"]),
                    "http_status": r["http_status"], "error_code": r["error_code"], "error_class": r["error_class"],
                    "error": (r["error"] or "")[:200] or None, "request_chars": r["request_chars"], "seconds": r["seconds"],
                    "in_tokens": r["in_tokens"] if r["usage_source"] == "measured" else None,
                    "out_tokens": r["out_tokens"] if r["usage_source"] == "measured" else None,
                    "total_tokens": r["total_tokens"] if r["usage_source"] == "measured" else None,
                    "usage_source": r["usage_source"] or "none",
                    "neurons": n if r["provider"] == "cloudflare" else None, "neurons_source": src if r["provider"] == "cloudflare" else None,
                    "fallback_from": r["fallback_from"]})
    return out


def agent_stats(gw) -> dict[str, dict]:
    """Per agente, su tutto lo storico registrato (ogni tentativo verso un modello, anche fallito): richieste, fallite, token, ultima
    esecuzione. I token sono solo quelli restituiti dai provider; senza, `calls_without_tokens` ("non riportati")."""
    rows = gw.db.query(f"SELECT {_COLS} FROM provider_calls WHERE is_mock=0 AND agent IS NOT NULL ORDER BY id")
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["agent"], []).append(r)
    out = {}
    for agent, rs in by.items():
        last = rs[-1]
        out[agent] = {**_agg(rs), "last_ts": last["ts"], "last_ok": bool(last["ok"]), "last_model": f"{last['model']}",
                      "last_error_class": last["error_class"]}
    return out


DISPLAY = {"cloudflare": "Cloudflare Workers AI", "gemini": "Google AI Studio", "router9": "Router9", "blazeapi": "BlazeAPI", "bazaarlink": "BazaarLink"}
_FREE = ("yes", "free", "account")
_SHORT = {"unverified": "Not verified", "stale": "Refreshes on next use", "paid_plan": "Paid plan: blocked", "prepaid_balance": "Prepaid balance: blocked",
          "requires_upgrade": "Needs a paid plan", "not_found": "Model not found", "access_unconfirmed": "Access not confirmed", "credits_low": "Credits nearly used",
          "window": "Request window full", "no_key": "No key stored", "not_listed": "Model not listed", "not_free": "No longer free", "not_available": "Not available for the account",
          "provider_down": "Provider down", "billed_to_balance": "Billed outside the free tier", "daily_exhausted": "Daily tokens used up",
          "tokens_low": "Daily tokens nearly used", "rpm": "Request rate limit"}


def _headline(gw, pname: str, p: dict, now: float) -> dict:
    """Una riga di stato calcolata ADESSO (non il testo di configurazione, che racconta com'era l'integrazione quando è stata scritta)."""
    if not gw.provider_enabled(pname):
        return {"text": "Turned off in Settings. The saved key is kept; no request is sent.", "short": "Turned off", "tone": "mute"}
    if p.get("credential") and not gw.secrets(p["credential"]):
        return {"text": "No key stored yet. Add it under AI providers; nothing is sent without it.", "short": "No key stored", "tone": "mute"}
    guard = gw.guards.get(pname)
    if guard is not None:
        s = guard.snapshot(now)
        # «stale» non blocca nulla in pratica: prima di ogni richiesta la guardia rilegge lo stato dell'account (ensure_fresh)
        return {"text": "Ready: the account is verified and a free model is available." if s["allowed"] else s["blocked_reason"] or s["status"],
                "tone": "ok" if s["allowed"] else ("warn" if s["tone"] in ("warn", "") or s["code"] == "stale" else "err"),
                **({"short": _SHORT["stale"]} if s["code"] == "stale" else {"short": "Ready"} if s["allowed"] else {})}
    if not any(m.get("free_tier") in _FREE for m in p.get("models", {}).values()):
        return {"text": "Locked: no model of this provider is verified as free, so nothing is called.", "short": "Locked: no free model", "tone": "mute"}
    return {"text": "Ready.", "tone": "ok"}


def _reset_in(pname: str, acc: dict | None, now: float) -> dict:
    """Quando si rinnova la quota di questo provider: dal provider se lo dichiara, altrimenti la mezzanotte UTC dei contatori giornalieri."""
    if acc and pname == "router9":
        at = (acc.get("credits") or {}).get("reset_at")
        if at:
            return {"seconds": max(0.0, at - now), "label": "Router9 billing period"}
        return {"seconds": None, "label": "renewal date not reported"}
    return {"seconds": seconds_to_reset(pname, now), "label": "00:00 UTC"}


def other_providers(gw, now: float) -> list[dict]:
    """Provider a token diversi da Cloudflare (Neurons) e Gemini: ognuno con la propria unità, mai sommati agli altri."""
    out = []
    for pname, p in gw.cfg["providers"].items():
        if p.get("kind") != "real" or pname in ("cloudflare", "gemini", "ovh"):
            continue
        rows = gw.db.query(f"SELECT {_COLS} FROM provider_calls WHERE provider=? AND ts>=?", (pname, day_start(pname, now)))
        by: dict[str, list] = {}
        for r in rows:
            by.setdefault(r["model"], []).append(r)
        usage = {r["model"]: r for r in gw.db.query("SELECT model,requests,tokens FROM model_usage WHERE day=? AND provider=?",
                                                    (day_of(pname, now), pname))}
        guard = gw.guards.get(pname)
        models = []
        for mid, m in p.get("models", {}).items():
            lim = gw.limits(pname, mid)
            used = usage[mid]["requests"] if mid in usage else 0
            cd = gw.cooldown(pname, mid, now)
            gv = gw._guard_verdict(pname, mid)           # Router9: piano Free, saldo prepagato, crediti, finestra, accesso al modello
            why = ("free tier not verified: locked" if m.get("free_tier") not in ("yes", "free", "account") else
                   ("Provider is turned off" if not gw.provider_enabled(pname) else
                    (gv["reason"] if gv is not None and not gv["allowed"] else
                     (f"{cd['label']}: retry in {int(cd['seconds_left'])} s" if cd else "Available"))))
            models.append({"model": mid, "display": m.get("display", mid), "free_tier": m.get("free_tier"), "limits": lim,
                           "rpd_used": used, "rpd_remaining": max(0, lim["rpd"] - used) if lim.get("rpd") else None,
                           "status": why, "tone": "ok" if why == "Available" else "mute", **_agg(by.get(mid, []))})
        all_rows = [r for rs in by.values() for r in rs]
        entry = {"provider": pname, "display": DISPLAY.get(pname, pname), "enabled": gw.provider_enabled(pname), "unit": p.get("unit", "tokens"),
                 "status": p.get("status", ""), "headline": _headline(gw, pname, p, now), "key_stored": bool(gw.secrets(p.get("credential"))) if p.get("credential") else None,
                 "today": _agg(all_rows), "models": models, "by_agent": _group(all_rows, "agent")}
        if guard is not None:
            entry["account"] = guard.snapshot(now)       # crediti, saldo prepagato, finestra di 4 ore, accesso per modello: dal provider, non dal conto locale
            # Le righe di oggi non bastano: il consumo di crediti è del periodo di fatturazione. Si mostra quello letto dal provider.
        entry["reset"] = _reset_in(pname, entry.get("account"), now)
        out.append(entry)
    return out


def _tone(percent: float | None, warn: float = 75.0, stop: float = 90.0) -> str:
    return "mute" if percent is None else ("err" if percent >= stop else "warn" if percent >= warn else "ok")


def quota_summary(gw, now: float | None = None) -> list[dict]:
    """Riga compatta per provider (per la barra laterale): quanto resta, in quale unità, e se il provider sta lavorando.
    Nessuna rete e nessun conto nuovo: solo ciò che l'app sa già (registro Neurons, righe di provider_calls, stato delle guardie).
    Le unità non si sommano mai: ogni voce ha la sua (Neurons, richieste, crediti, token)."""
    now = gw.clock() if now is None else now
    out: list[dict] = []
    cf = (gw.metered or {}).get("cloudflare")
    if cf is not None and "cloudflare" in gw.cfg["providers"]:
        n = cf.snapshot()
        pct = float(n["percent"])
        t = n["thresholds"]
        out.append({"id": "cloudflare", "name": "Cloudflare", "enabled": gw.provider_enabled("cloudflare"), "unit": "Neurons", "used": n["used"], "limit": n["allocation"],
                    "percent": pct, "tone": _tone(pct, t["warn"] * 100, t["hard_stop"] * 100) if gw.provider_enabled("cloudflare") else "mute",
                    "detail": f"{round(n['used']):,} of {round(n['allocation']):,} Neurons today", "reset_seconds": seconds_to_reset("cloudflare", now)})
    gp = gw.cfg["providers"].get("gemini")
    if gp:
        enabled, open_ = gw.provider_enabled("gemini"), gate.is_open()
        models = gemini_models(gw, now) if enabled and open_ else []
        pcts = [m["rpd_used"] / m["rpd_stop_at"] * 100 for m in models if m["rpd_stop_at"] and m["rpd_used"]]
        reqs = sum(m["rpd_used"] for m in models)
        pct = max(pcts) if pcts else 0.0
        out.append({"id": "gemini", "name": "Google", "enabled": enabled, "unit": "requests", "used": reqs, "limit": None,
                    "percent": None if not (enabled and open_) else pct,
                    "tone": "mute" if not enabled else "err" if not open_ else _tone(pct, 80.0, 100.0),
                    "detail": "Turned off" if not enabled else "Blocked: billing protection" if not open_ else
                    f"{reqs} requests today" + (f" · busiest model at {round(pct)}% of its daily limit" if pcts else ""),
                    "reset_seconds": seconds_to_reset("gemini", now)})
    for pname, p in gw.cfg["providers"].items():
        if p.get("kind") != "real" or pname in ("cloudflare", "gemini", "ovh"):
            continue
        enabled, head = gw.provider_enabled(pname), _headline(gw, pname, p, now)
        guard = gw.guards.get(pname)
        item = {"id": pname, "name": DISPLAY.get(pname, pname), "enabled": enabled, "unit": p.get("unit", "tokens"), "used": None, "limit": None,
                "percent": None, "tone": "mute" if not enabled else head["tone"], "detail": "Turned off" if not enabled else head.get("short") or head["text"].split(". ")[0][:80],
                "note": None if not enabled else head["text"], "reset_seconds": None}
        if guard is not None and enabled and gw.secrets(p["credential"]):
            s = guard.snapshot(now)
            blocked = None if s["allowed"] else _SHORT.get(s["code"], "Blocked")
            if pname == "router9" and s["credits"]["remaining"] is not None and s["credits"]["allowance"]:
                c = s["credits"]
                item.update(used=c["allowance"] - c["remaining"], limit=c["allowance"], unit="credits",
                            percent=(c["allowance"] - c["remaining"]) / c["allowance"] * 100,
                            detail=blocked or f"{round(c['remaining']):,} of {round(c['allowance']):,} credits left",
                            reset_seconds=max(0.0, c["reset_at"] - now) if c["reset_at"] else None)
            elif pname in ("blazeapi", "bazaarlink") and s["verified"]:
                a = s["allowance"]
                pc = a["used"] / a["limit"] * 100 if a["limit"] else None
                item.update(used=a["used"], limit=a["limit"], unit=a["unit"], percent=pc, reset_seconds=max(0.0, a["reset_at"] - now),
                            detail=blocked or f"{round(a['used']):,} of {round(a['limit']):,} {a['unit']} today")
            elif blocked:
                item["detail"] = blocked
            if item["tone"] == "ok" and item["percent"] is not None:
                item["tone"] = _tone(item["percent"])
        out.append(item)
    return out


def dashboard(gw, session_id: str | None = None, now: float | None = None, limit: int = 60) -> dict:
    now = gw.clock() if now is None else now
    meters = gw.metered or {}
    gm_p = gw.cfg["providers"].get("gemini", {})
    cf_rows = gw.db.query(f"SELECT {_COLS} FROM provider_calls WHERE provider='cloudflare' AND ts>=?", (day_start("cloudflare", now),))
    gm_rows = gw.db.query(f"SELECT {_COLS} FROM provider_calls WHERE provider='gemini' AND ts>=?", (day_start("gemini", now),))
    return {
        "now": now,
        "cloudflare": {"enabled": gw.provider_enabled("cloudflare"), "configured": "cloudflare" in meters,
                       "neurons": meters["cloudflare"].snapshot() if "cloudflare" in meters else None,
                       "reset": {"seconds": seconds_to_reset("cloudflare", now), "label": RESET_LABEL["cloudflare"]},
                       "today": _agg(cf_rows), "models": cloudflare_models(gw, now), "by_agent": _group(cf_rows, "agent")},
        "gemini": {"enabled": gw.provider_enabled("gemini"), "gate": gate.status(now), "present": bool(gm_p),
                   "reset": {"seconds": seconds_to_reset("gemini", now), "label": RESET_LABEL["gemini"]},
                   "safety": gw.model_safety, "today": _agg(gm_rows), "models": gemini_models(gw, now),
                   "by_agent": _group(gm_rows, "agent")},
        "others": other_providers(gw, now),
        "agents": agent_stats(gw),
        "calls": recent_calls(gw, session_id, max(1, min(int(limit), 500))),
    }
