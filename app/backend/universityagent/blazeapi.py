"""BlazeAPI: protezione dal consumo a pagamento e contabilità della quota gratuita giornaliera CONDIVISA.

Perché esiste. BlazeAPI (https://api.blazeapi.org/paid/v1, compatibile OpenAI) è un servizio a pagamento che offre alcune rotte `free/…`
a prezzo zero: 200.000 token al giorno condivisi fra tutte le rotte gratuite dell'account (audit del 2026-10-05; le FAQ del sito parlano di
550.000, per prudenza si usa il valore più basso finché l'endpoint `usage` non riporta il limite vero) e 10 richieste al minuto, previa verifica
dell'email. Nello stesso account possono esistere un piano o un saldo a pagamento (ricarica in cripto): non devono mai essere toccati.

Come lo garantisce. L'elenco pubblico `GET /paid/v1/models` dichiara per ogni modello `is_free`, i prezzi (`price_in_per_m`, `price_out_per_m`,
`min_charge_usd`, `request_cost`…), il piano minimo, `available_for_account`, lo stato e la causa di un'eventuale indisponibilità. A CHIUSO,
nessuna richiesta di generazione parte se il modello:
  - non è elencato, o non è dichiarato gratuito, o ha un prezzo diverso da zero (anche un solo campo), o richiede un piano diverso da free;
  - ha una data `free_until` già passata;
  - non è disponibile per l'account o il provider lo dà come fermo (`provider_currently_down`): si riprova a rileggere l'elenco ogni 2 minuti;
oppure se:
  - la chiave non c'è, non è stata verificata o l'elenco è più vecchio di 6 volte la validità;
  - una risposta ha dichiarato (intestazioni `x-blaze-billing`/`x-blaze-plan`) che la richiesta è stata addebitata al saldo o a un piano a
    pagamento: il blocco resta finché l'utente non rifà il controllo dell'account;
  - i token del giorno hanno raggiunto il 90% del limite (letto da `GET /paid/v1/usage` quando riconoscibile; altrimenti 200.000 e il conto locale);
  - le richieste dell'ultimo minuto hanno raggiunto l'80% del limite di 10 al minuto.
Il formato esatto di `usage` non è documentato: lo si legge in modo tollerante (rapporto usato/limite, nella stessa unità) e, se non riconosciuto,
vale il conto locale. Lo stato (mai la chiave: solo la sua impronta) sta nelle preferenze locali, quindi sopravvive al riavvio.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import requests

from .providers import gate
from .providers.http import iso_epoch

PROVIDER = "blazeapi"
BASE_URL = "https://api.blazeapi.org/paid/v1"
STATE_KEY = "blazeapi_state"
VERIFY_TTL_S = 600.0            # l'elenco dei modelli e `usage` si rileggono se più vecchi di 10 minuti (nessuna inferenza, nessun token)
DOWN_RECHECK_S = 120.0          # con il modello fermo si rilegge più spesso: appena torna disponibile si riparte
DEFAULT_DAILY_LIMIT = 200_000   # token al giorno del piano gratuito (audit); `usage`, se riconosciuto, vale di più
TOKEN_STOP = 0.90               # ci si ferma al 90% del limite giornaliero (il resto resta agli altri usi dell'account)
RPM_LIMIT = 10                  # richieste al minuto degli account gratuiti (FAQ BlazeAPI)
RPM_SAFETY = 0.8
BILLING_FREE_VALUES = ("plan", "free", "none", "")
SHARED_WARNING = ("The free allowance (about 200,000 tokens a day, shared by every free route and every API key on this account) and the limit of "
                  "10 requests a minute come from BlazeAPI, not from a count kept by this app. BlazeAPI may answer a request through a third-party "
                  "supplier and does not promise zero data retention on this route. Never top up a balance or buy a plan for this key.")

_USAGE_KEYS = {
    "plan": ("plan", "plan_name", "tier", "plan_id"),
    "limit": ("daily_limit", "daily_token_limit", "daily_tokens_limit", "token_limit", "tokens_limit", "limit", "daily_cap", "cap"),
    "used": ("daily_used", "used", "tokens_used", "daily_spend", "daily_spent", "spent", "tokens_today", "daily_tokens_used", "usage"),
    "remaining": ("remaining", "tokens_remaining", "daily_remaining", "left"),
    "balance": ("balance", "balance_usd", "credit", "credits"),
}


def _num(v) -> float | None:
    try:
        return float(v) if v is not None and not isinstance(v, bool) and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _flat(d, depth: int = 0, out: dict | None = None) -> dict:
    out = {} if out is None else out
    if isinstance(d, dict) and depth < 3:
        for k, v in d.items():
            if isinstance(v, dict):
                _flat(v, depth + 1, out)
            else:
                out.setdefault(str(k).lower(), v)
    return out


def parse_usage(d) -> dict:
    """Legge la risposta di `GET /paid/v1/usage` senza presumerne il formato: piano, limite, usato, residuo, saldo (se riconoscibili)."""
    flat = _flat(d)
    pick = lambda names: next((flat[n] for n in names if n in flat and flat[n] not in (None, "")), None)   # noqa: E731
    plan, limit, used, rem, bal = pick(_USAGE_KEYS["plan"]), _num(pick(_USAGE_KEYS["limit"])), _num(pick(_USAGE_KEYS["used"])), \
        _num(pick(_USAGE_KEYS["remaining"])), _num(pick(_USAGE_KEYS["balance"]))
    if used is None and limit is not None and rem is not None:
        used = limit - rem
    if rem is None and limit is not None and used is not None:
        rem = limit - used
    return {"plan": str(plan).lower() if plan is not None else None, "limit": limit, "used": used, "remaining": rem, "balance": bal,
            "keys": sorted(flat)[:40]}


def _next_utc_midnight(now: float) -> float:
    d = datetime.fromtimestamp(now, timezone.utc)
    return (d.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()


def _entry(m: dict) -> dict:
    return {"listed": True, "is_free": m.get("is_free") is True, "billing_type": m.get("billing_type"),
            "price_in": _num(m.get("price_in_per_m")), "price_out": _num(m.get("price_out_per_m")),
            "min_charge_usd": _num(m.get("min_charge_usd")), "request_cost": _num(m.get("request_cost")),
            "price_per_req_usd": _num(m.get("price_per_req_usd")), "min_plan": m.get("min_plan"),
            "free_until": m.get("free_until") or None, "available": m.get("available"),
            "available_for_account": m.get("available_for_account"), "globally_available": m.get("globally_available"),
            "status": m.get("status"), "unavailable_reason": m.get("unavailable_reason"),
            "context_window": m.get("context_window"), "max_output": m.get("max_output"), "vision": m.get("vision"),
            "data_stored": m.get("data_stored"), "zdr": m.get("zdr")}


class BlazeGuard:
    def __init__(self, prefs, secret: Callable[[], str | None], clock: Callable[[], float] = time.time,
                 session: Callable[[], requests.Session] = gate.guarded_session, base_url: str = BASE_URL,
                 watch_models: Callable[[], list[str]] | None = None):
        self.prefs, self.secret, self.clock, self.session, self.base = prefs, secret, clock, session, base_url.rstrip("/")
        self.watch_models = watch_models or (lambda: [])

    # ---------- stato persistente ----------
    def state(self) -> dict:
        st = self.prefs.get(STATE_KEY, {}) if self.prefs is not None else {}
        st = st if isinstance(st, dict) else {}
        if st.get("key_fp") and st.get("key_fp") != gate.key_fingerprint(self.secret()):
            return {}                      # chiave cambiata o rimossa: ciò che si sapeva dell'account non vale più
        return st

    def _save(self, st: dict) -> None:
        st["key_fp"] = gate.key_fingerprint(self.secret())
        if self.prefs is not None:
            self.prefs.set(STATE_KEY, st)

    # ---------- chiamate di sola lettura (nessuna inferenza, nessun token) ----------
    def verify(self, *, models: bool = True, timeout: float = 20.0, clear_alerts: bool = False) -> dict:
        """Rilegge l'elenco dei modelli e `usage` (con la chiave). Non solleva mai: gli esiti stanno nello stato. `models` esiste per parità
        con le altre guardie: qui l'elenco è la base della decisione e si legge sempre."""
        key = self.secret()
        st = self.state()
        now = self.clock()
        if not key:
            return {**st, "usage_error": {"code": "no_key", "message": "No BlazeAPI key stored", "at": now}}
        if clear_alerts:
            st.pop("billing_alert", None)
        s = self.session()
        auth = {"Authorization": f"Bearer {key}"}
        try:
            r = s.get(f"{self.base}/usage", headers=auth, timeout=timeout)
            if r.status_code == 200:
                u = parse_usage(r.json())
                st["usage"] = {**u, "at": now}
                st.pop("usage_error", None)
            else:
                st["usage_error"] = {"code": f"http_{r.status_code}", "message": f"BlazeAPI answered HTTP {r.status_code} to the usage check",
                                     "http": r.status_code, "at": now}
                if r.status_code == 401:
                    gate.mark_rejected(PROVIDER, key)       # chiave non valida: nessuna richiesta finché non la si sostituisce
                    st.pop("usage", None)
        except (requests.RequestException, ValueError) as exc:
            st["usage_error"] = {"code": "network", "message": f"BlazeAPI not reachable: {type(exc).__name__}", "at": now}
        self._read_models(st, s, auth, timeout, now)
        self._save(st)
        return st

    def _read_models(self, st: dict, s: requests.Session, auth: dict, timeout: float, now: float) -> None:
        try:
            r = s.get(f"{self.base}/models", headers=auth, timeout=timeout)
            if r.status_code != 200:
                st["models_error"] = {"http": r.status_code, "at": now}
                return
            listed = {str(m.get("model_id") or m.get("id")): m for m in (r.json() or {}).get("data", []) if isinstance(m, dict)}
            for m in list(listed.values()):                    # l'id può essere anche quello "visibile": si accettano entrambi
                listed.setdefault(str(m.get("id")), m)
            st["models"] = {mid: (_entry(listed[mid]) if mid in listed else {"listed": False}) for mid in self.watch_models()}
            st["models_at"] = now
            st.pop("models_error", None)
        except (requests.RequestException, ValueError) as exc:
            st["models_error"] = {"code": "network", "message": type(exc).__name__, "at": now}

    def ensure_fresh(self) -> None:
        """Prima di una richiesta di generazione: rilegge l'elenco e `usage` se sono vecchi (ogni 2 minuti se il modello risulta fermo). Mai solleva."""
        if not self.secret():
            return
        st = self.state()
        age = self.clock() - (st.get("models_at") or 0)
        down = any((e.get("status") == "down" or e.get("unavailable_reason")) for e in (st.get("models") or {}).values())
        if not st.get("models") or age > (DOWN_RECHECK_S if down else VERIFY_TTL_S):
            try:
                self.verify(models=True)
            except Exception:
                pass

    # ---------- aggiornamento dalle risposte ----------
    def record_response(self, headers: dict | None) -> None:
        """Intestazioni di UNA risposta (chiavi in minuscolo). `x-blaze-billing` / `x-blaze-plan` dicono come BlazeAPI ha addebitato la richiesta."""
        h = {k: str(v)[:80] for k, v in (headers or {}).items() if k.startswith(("x-blaze", "x-ratelimit"))}
        if not h:
            return
        st = self.state()
        st["headers"] = {**h, "at": self.clock()}
        billing = next((v for k, v in h.items() if k.startswith("x-blaze") and "billing" in k), None)
        plan = next((v for k, v in h.items() if k.startswith("x-blaze") and k.endswith("plan")), None)
        bad = (billing is not None and billing.strip().lower() not in BILLING_FREE_VALUES) or \
              (plan is not None and plan.strip().lower() not in ("free", ""))
        if bad:
            st["billing_alert"] = {"billing": billing, "plan": plan, "at": self.clock()}
        self._save(st)

    def note_sent(self) -> None:
        """Una richiesta di generazione sta per partire (contatore locale dell'ultimo minuto: conta anche i tentativi falliti)."""
        st = self.state()
        now = self.clock()
        st["sent"] = [t for t in (st.get("sent") or []) if now - t < 60.0][-30:] + [now]
        self._save(st)

    def record_outcome(self, model: str, *, ok: bool, http: int | None = None, error_class: str | None = None,
                       quota_exhausted: bool = False, retry_after: float | None = None, tokens: int | None = None,
                       quota_scope: str | None = None) -> None:
        st = self.state()
        now = self.clock()
        if tokens:
            day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
            cur = st.get("tokens_day") or {}
            st["tokens_day"] = {"day": day, "tokens": (cur.get("tokens", 0) if cur.get("day") == day else 0) + int(tokens)}
        acc = dict(st.get("access") or {})
        if ok:
            acc[model] = {"status": "ok", "at": now}
            st.pop("daily_exhausted_until", None)
        elif error_class == "plan_required":
            acc[model] = {"status": "requires_upgrade", "at": now}
        elif http == 404:
            acc[model] = {"status": "not_found", "at": now}
        else:
            if quota_exhausted or (http == 429 and quota_scope == "day"):
                st["daily_exhausted_until"] = now + max(60.0, retry_after or (_next_utc_midnight(now) - now))
            st["last_error"] = {"http": http, "class": error_class, "model": model, "at": now}
            self._save(st)
            return
        st["access"] = acc
        self._save(st)

    def reset_access(self, model: str | None = None) -> None:
        st = self.state()
        if model:
            (st.get("access") or {}).pop(model, None)
        else:
            st["access"] = {}
        self._save(st)

    # ---------- decisione ----------
    def daily(self, st: dict, now: float) -> dict:
        """Token del giorno: dal provider se `usage` è fresco e riconoscibile, altrimenti dal conto locale contro il limite prudente."""
        u = st.get("usage") or {}
        fresh = u and now - (u.get("at") or 0) <= VERIFY_TTL_S * 6
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        td = st.get("tokens_day") or {}
        local = td.get("tokens", 0) if td.get("day") == day else 0
        if fresh and u.get("limit") and u.get("used") is not None:
            lim, used, src = u["limit"], u["used"], "BlazeAPI usage endpoint"
        else:
            lim, used, src = float(DEFAULT_DAILY_LIMIT), float(local), "this app's own count (BlazeAPI usage not readable)"
        return {"limit": lim, "used": used, "remaining": max(0.0, lim - used), "ratio": used / lim if lim else 0.0, "stop_at": lim * TOKEN_STOP,
                "source": src, "local_tokens_today": local, "reset_at": _next_utc_midnight(now)}

    def _model_block(self, e: dict | None, now: float, models_at: float) -> dict | None:
        if not e or not e.get("listed"):
            return {"code": "not_listed", "wait_s": None, "reason": "BlazeAPI does not list this model ID right now, so nothing is sent"}
        prices = [e.get(k) for k in ("price_in", "price_out")]
        extras = [e.get(k) for k in ("min_charge_usd", "request_cost", "price_per_req_usd")]
        if not e.get("is_free") or any(p is None for p in prices) or any(p and p > 0 for p in prices + extras):
            return {"code": "not_free", "wait_s": None,
                    "reason": "BlazeAPI does not list this model as free at a price of zero (it may have become paid), so the app does not use it"}
        if e.get("min_plan") not in (None, "", "free"):
            return {"code": "paid_plan", "wait_s": None, "reason": f"This model needs the {e['min_plan']} plan, and the app only uses the free plan"}
        fu = iso_epoch(e.get("free_until")) if e.get("free_until") else None
        if e.get("free_until") and (fu is None or fu < now):
            return {"code": "not_free", "wait_s": None, "reason": "The free period of this model has ended or its end date cannot be read"}
        if e.get("available") is False or e.get("available_for_account") is False:
            return {"code": "not_available", "wait_s": None,
                    "reason": "BlazeAPI says this model is not available for your account" + (f" ({e['unavailable_reason']})" if e.get("unavailable_reason") else "")}
        if e.get("status") == "down" or e.get("unavailable_reason"):
            why = e.get("unavailable_reason") or "down"
            return {"code": "provider_down", "wait_s": max(30.0, DOWN_RECHECK_S - (now - models_at)),
                    "reason": f"BlazeAPI reports this model is unavailable right now ({str(why).replace('_', ' ')}). The app checks again every 2 minutes and sends nothing meanwhile"}
        return None

    def verdict(self, model: str | None = None, *, needs_access: bool = False, now: float | None = None) -> dict:
        """{'allowed': bool, 'code': ..., 'reason': testo per l'utente, 'wait_s': secondi o None}. Nel dubbio: NON ammesso."""
        now = self.clock() if now is None else now
        if not self.secret():
            return {"allowed": False, "code": "no_key", "reason": "credential missing", "wait_s": None}
        st = self.state()
        models = st.get("models") or {}
        if not models or not st.get("models_at"):
            err = st.get("models_error") or st.get("usage_error") or {}
            why = f" ({err.get('message') or 'HTTP ' + str(err.get('http'))})" if err else ""
            return {"allowed": False, "code": "unverified", "wait_s": None,
                    "reason": "BlazeAPI account not verified yet" + why + ": open Settings > BlazeAPI and run the account check (it reads the model list and "
                              "your usage, and uses no tokens)"}
        if now - (st.get("models_at") or 0) > VERIFY_TTL_S * 6:
            return {"allowed": False, "code": "stale", "wait_s": None,
                    "reason": "BlazeAPI model list is out of date and could not be refreshed: no request is sent until it is"}
        if st.get("billing_alert"):
            a = st["billing_alert"]
            return {"allowed": False, "code": "billed_to_balance", "wait_s": None,
                    "reason": f"A BlazeAPI response said this request was billed outside the free allowance (billing={a.get('billing')}, plan={a.get('plan')}). "
                              "Nothing more is sent until you have checked your BlazeAPI balance and run the account check in Settings"}
        target = model or next(iter(models), None)
        if target is not None:
            blocked = self._model_block(models.get(target), now, st.get("models_at") or now)
            if blocked:
                return {"allowed": False, **blocked}
        if st.get("daily_exhausted_until") and st["daily_exhausted_until"] > now:
            return {"allowed": False, "code": "daily_exhausted", "wait_s": st["daily_exhausted_until"] - now,
                    "reason": "BlazeAPI answered that today's free tokens are used up. The app waits for the daily reset"}
        d = self.daily(st, now)
        if d["used"] >= d["stop_at"]:
            return {"allowed": False, "code": "tokens_low", "wait_s": max(60.0, d["reset_at"] - now),
                    "reason": f"Free tokens of today nearly used ({int(d['used']):,} of {int(d['limit']):,}, the app stops at {int(d['stop_at']):,}). They renew daily"}
        sent = [t for t in (st.get("sent") or []) if now - t < 60.0]
        if len(sent) >= max(1, int(RPM_LIMIT * RPM_SAFETY)):
            return {"allowed": False, "code": "rpm", "wait_s": max(1.0, min(sent) + 60.0 - now),
                    "reason": f"Request rate: {len(sent)} requests in the last minute (limit {RPM_LIMIT}, the app uses at most {int(RPM_LIMIT * RPM_SAFETY)})"}
        return {"allowed": True, "code": "ok", "reason": None, "wait_s": None}

    # ---------- per l'interfaccia ----------
    def snapshot(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        st = self.state()
        u = st.get("usage") or {}
        v = self.verdict(now=now)
        status, tone = (("Available", "ok") if v["allowed"] else
                        (v["reason"].split(". ")[0][:140], "warn" if v["code"] in ("rpm", "tokens_low", "daily_exhausted", "provider_down") else "err"))
        d = self.daily(st, now)
        sent = [t for t in (st.get("sent") or []) if now - t < 60.0]
        return {"provider": PROVIDER, "unit": "tokens", "configured": bool(self.secret()), "verified": bool(st.get("models_at")),
                "verified_at": st.get("models_at"), "billing_error": st.get("usage_error") or st.get("models_error"),
                "plan": u.get("plan"), "free_plan": (u.get("plan") in (None, "free")) if u else None,
                "allowance": {"unit": "tokens", "limit": d["limit"], "used": d["used"], "remaining": d["remaining"], "stop_at": d["stop_at"],
                              "source": d["source"], "reset_at": d["reset_at"], "local_tokens_today": d["local_tokens_today"]},
                "balance": u.get("balance"),
                "window": {"limit": RPM_LIMIT, "safe_limit": int(RPM_LIMIT * RPM_SAFETY), "sent_last_minute": len(sent)},
                "access": st.get("access") or {}, "models": st.get("models") or {}, "last_error": st.get("last_error"),
                "headers": st.get("headers"), "billing_alert": st.get("billing_alert"), "usage_keys": u.get("keys"),
                "allowed": v["allowed"], "code": v["code"], "blocked_reason": v["reason"], "wait_s": v["wait_s"],
                "status": status, "tone": tone, "warning": SHARED_WARNING}
