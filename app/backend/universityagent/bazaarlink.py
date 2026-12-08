"""BazaarLink: protezione dal consumo a pagamento per i soli modelli `:free` a prezzo zero.

BazaarLink (https://api.bazaarlink.ai/v1, compatibile OpenAI) elenca 141 modelli, quasi tutti a pagamento. L'app usa SOLO quelli che
`GET /v1/models` dichiara con prezzo zero (prompt e completion) E con id che finisce in `:free`. A CHIUSO, nessuna richiesta parte se il
modello non è elencato, ha un prezzo diverso da zero (anche un solo campo), o non ha il suffisso `:free`; se l'elenco è mancante o vecchio;
se una risposta riporta un addebito; se si superano i limiti locali prudenti (nessun endpoint `usage` noto: conto locale di richieste
al minuto e al giorno). Lo stato (solo l'impronta della chiave) sta nelle preferenze locali.
"""
from __future__ import annotations

from datetime import datetime, timezone

import requests

from . import blazeapi as _b
from .blazeapi import BlazeGuard, _num

PROVIDER = "bazaarlink"
BASE_URL = "https://api.bazaarlink.ai/v1"
STATE_KEY = "bazaarlink_state"
RPM_LIMIT = 10                 # limite locale prudente (limite ufficiale non noto)
RPM_SAFETY = 0.5
DAILY_REQUESTS = 100           # richieste al giorno: tetto locale prudente
DAILY_STOP = 0.9
SHARED_WARNING = ("BazaarLink free models (id ending in :free, price zero) are served by third parties, so this app only sends synthetic or "
                  "non-private text. The request limits here are a cautious local count: BazaarLink publishes no usage endpoint. Never add credit "
                  "to this account for the app.")


def _entry(m: dict) -> dict:
    p = m.get("pricing") or {}
    return {"listed": True, "id": m.get("id"), "price_in": _num(p.get("prompt")), "price_out": _num(p.get("completion")),
            "context_window": m.get("context_length"), "extra_prices": [_num(v) for k, v in p.items() if k not in ("prompt", "completion")]}


class BazaarGuard(BlazeGuard):
    def state(self) -> dict:
        st = self.prefs.get(STATE_KEY, {}) if self.prefs is not None else {}
        st = st if isinstance(st, dict) else {}
        if st.get("key_fp") and st.get("key_fp") != _b.gate.key_fingerprint(self.secret()):
            return {}
        return st

    def _save(self, st: dict) -> None:
        st["key_fp"] = _b.gate.key_fingerprint(self.secret())
        if self.prefs is not None:
            self.prefs.set(STATE_KEY, st)

    def verify(self, *, models: bool = True, timeout: float = 20.0, clear_alerts: bool = False) -> dict:
        key = self.secret()
        st, now = self.state(), self.clock()
        if not key:
            return {**st, "usage_error": {"code": "no_key", "message": "No BazaarLink key stored", "at": now}}
        if clear_alerts:
            st.pop("billing_alert", None)
        s = self.session()
        try:
            r = s.get(f"{self.base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
            if r.status_code == 200:
                listed = {str(m.get("id")): m for m in (r.json() or {}).get("data", []) if isinstance(m, dict)}
                st["models"] = {mid: (_entry(listed[mid]) if mid in listed else {"listed": False}) for mid in self.watch_models()}
                st["models_at"] = now
                st.pop("models_error", None)
            else:
                st["models_error"] = {"http": r.status_code, "at": now}
                if r.status_code == 401:
                    _b.gate.mark_rejected(PROVIDER, key)
        except (requests.RequestException, ValueError) as exc:
            st["models_error"] = {"code": "network", "message": type(exc).__name__, "at": now}
        self._save(st)
        return st

    def _model_block(self, e, now, models_at):
        if not e or not e.get("listed"):
            return {"code": "not_listed", "wait_s": None, "reason": "BazaarLink does not list this model ID right now, so nothing is sent"}
        prices = [e.get("price_in"), e.get("price_out")]
        if not str(e.get("id") or "").endswith(":free") or any(p is None for p in prices) or any(p and p > 0 for p in prices + (e.get("extra_prices") or [])):
            return {"code": "not_free", "wait_s": None,
                    "reason": "BazaarLink does not list this model as free at a price of zero (it may have become paid), so the app does not use it"}
        return None

    def daily(self, st: dict, now: float) -> dict:
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        n = [t for t in (st.get("sent_day") or []) if datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d") == day]
        lim = float(DAILY_REQUESTS)
        return {"limit": lim, "used": float(len(n)), "remaining": max(0.0, lim - len(n)), "ratio": len(n) / lim, "stop_at": lim * DAILY_STOP,
                "source": "this app's own count (BazaarLink publishes no usage endpoint)", "local_tokens_today": 0,
                "reset_at": _b._next_utc_midnight(now)}

    def note_sent(self) -> None:
        super().note_sent()
        st, now = self.state(), self.clock()
        st["sent_day"] = [t for t in (st.get("sent_day") or []) if now - t < 86400.0][-300:] + [now]
        self._save(st)

    def verdict(self, model=None, *, needs_access=False, now=None):
        v = super().verdict(model, needs_access=needs_access, now=now)
        if v.get("reason"):
            v["reason"] = v["reason"].replace("BlazeAPI", "BazaarLink").replace("Settings > BazaarLink", "Settings > AI providers")
        if v["allowed"]:
            now = self.clock() if now is None else now
            sent = [t for t in (self.state().get("sent") or []) if now - t < 60.0]
            if len(sent) >= max(1, int(RPM_LIMIT * RPM_SAFETY)):
                return {"allowed": False, "code": "rpm", "wait_s": max(1.0, min(sent) + 60.0 - now),
                        "reason": f"Request rate: {len(sent)} requests in the last minute (the app uses at most {int(RPM_LIMIT * RPM_SAFETY)})"}
        return v

    def snapshot(self, now=None) -> dict:
        snap = super().snapshot(now)
        snap.update({"provider": PROVIDER, "unit": "requests", "warning": SHARED_WARNING,
                     "window": {"limit": RPM_LIMIT, "safe_limit": int(RPM_LIMIT * RPM_SAFETY), "sent_last_minute": snap["window"]["sent_last_minute"]}})
        snap["allowance"] = {**snap["allowance"], "unit": "requests"}
        return snap
