"""Router9: protezione dal consumo a pagamento e contabilità della quota gratuita CONDIVISA.

Perché esiste. Router9 (https://api.router9.com/v1, compatibile OpenAI) ha un piano Free con 10.000 crediti (~1 USD) per periodo e
5 richieste ogni 4 ore. Le docs (token-plan/credits) dicono che, finiti i crediti, l'uso continua dal SALDO PREPAGATO se esiste, e
risponde 429 solo quando anche quello è finito. Quindi l'unica configurazione che non può generare addebiti è: piano Free e saldo
prepagato a zero. Questo modulo lo verifica con `GET /v1/billing/credits` (nessuna inferenza) e, a CHIUSO, non lascia partire
nessuna richiesta di generazione se:
  - lo stato dell'account non è mai stato verificato, o la verifica è più vecchia di VERIFY_TTL_S, o la chiave è cambiata;
  - il piano non è Free (un piano a pagamento non è "solo livello gratuito");
  - il saldo prepagato è maggiore di zero (potrebbe essere addebitato);
  - i crediti residui sono sotto il margine (10% dell'allowance, almeno MIN_FLOOR);
  - la finestra di 4 ore non ha richieste libere oltre il margine (si usa al massimo l'80% del limite);
  - il modello è "free_tier: account" e nessuna richiesta reale l'ha ancora confermato come accessibile al piano Free
    (la conferma è un'azione esplicita dell'utente, vedi api.py: /providers/router9/verify).
Dal 2026-12-05 `GET /v1/billing/credits` risponde 403 «solo web app» alle chiavi API (le docs dicono il contrario): in quel caso, e solo
se l'utente lo dichiara per iscritto in Settings, piano Free e saldo prepagato zero valgono come dichiarati (vedi `declare`), legati alla
chiave e validi 30 giorni; con saldo prepagato zero un uso oltre i crediti gratuiti non può essere addebitato (Router9 risponde 429). Se
l'endpoint torna a rispondere, i dati veri del provider hanno sempre la precedenza sulla dichiarazione.
L'allowance è condivisa con Router9 Studio e con ogni altra chiave dello stesso account: il contatore dell'app non è la verità. Si usano
le intestazioni X-Credits-* / X-RateLimit-*-4h di ogni risposta e il saldo letto dall'endpoint di fatturazione, mai solo il conto locale.
Lo stato (mai la chiave: solo la sua impronta) sta nelle preferenze locali, quindi sopravvive al riavvio.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Callable

import requests

from .providers import gate
from .providers.http import iso_epoch

PROVIDER = "router9"
BASE_URL = "https://api.router9.com/v1"
STATE_KEY = "router9_state"
VERIFY_TTL_S = 600.0            # lo stato dell'account si rilegge se più vecchio di 10 minuti (gratuito: nessuna inferenza)
DEFAULT_WINDOW_LIMIT = 5        # richieste in 4 ore del piano Free (docs rate-limiting); le intestazioni, se presenti, valgono di più
WINDOW_S = 4 * 3600.0
WINDOW_SAFETY = 0.8             # si usa al massimo l'80% della finestra: il resto resta a Studio e alle altre chiavi
CREDIT_MARGIN = 0.10            # ci si ferma quando restano meno del 10% dell'allowance...
MIN_FLOOR = 200                 # ...e comunque sotto 200 crediti (1 credito = 0,0001 USD)
DECLARATION_TTL_S = 30 * 86400.0   # la dichiarazione dell'utente (piano Free, saldo prepagato zero) vale 30 giorni, poi va rifatta
CONFIRM_PHRASE = "MY ROUTER9 PLAN IS FREE AND MY PREPAID BALANCE IS ZERO"
SHARED_WARNING = ("The 10,000 free credits and the 4-hour request window are shared with Router9 Studio and every other API key on "
                  "this account. The credit and window numbers come from Router9's own responses, not from a count kept by this app.")


def _num(v) -> float | None:
    try:
        return float(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


class Router9Guard:
    def __init__(self, prefs, secret: Callable[[], str | None], clock: Callable[[], float] = time.time,
                 session: Callable[[], requests.Session] = gate.guarded_session, base_url: str = BASE_URL,
                 watch_models: Callable[[], list[str]] | None = None):
        self.prefs, self.secret, self.clock, self.session, self.base = prefs, secret, clock, session, base_url.rstrip("/")
        self.watch_models = watch_models or (lambda: [])

    # ---------- stato persistente ----------
    def state(self) -> dict:
        st = self.prefs.get(STATE_KEY, {}) if self.prefs is not None else {}
        st = st if isinstance(st, dict) else {}
        key = self.secret()
        if st.get("key_fp") and st.get("key_fp") != gate.key_fingerprint(key):
            return {}                      # chiave cambiata o rimossa: tutto ciò che si sapeva dell'account non vale più
        return st

    def _save(self, st: dict) -> None:
        st["key_fp"] = gate.key_fingerprint(self.secret())
        if self.prefs is not None:
            self.prefs.set(STATE_KEY, st)

    # ---------- chiamate di sola lettura (nessuna inferenza, nessun credito) ----------
    def verify(self, *, models: bool = True, timeout: float = 20.0, clear_alerts: bool = False) -> dict:
        """Legge piano, crediti e saldo prepagato (richiede la chiave) e, se richiesto, l'elenco pubblico dei modelli. Non solleva
        mai: l'esito sta nello stato (`billing_error`)."""
        key = self.secret()
        st = self.state()
        now = self.clock()
        if not key:
            return {**st, "billing_error": {"code": "no_key", "message": "No Router9 key stored", "at": now}}
        s = self.session()
        try:
            r = s.get(f"{self.base}/billing/credits", headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
            if r.status_code == 200:
                d = (r.json() or {}).get("data") or {}
                st["billing"] = {"plan": str(d.get("plan") or "").upper() or None, "allowance": _num(d.get("effectiveAllowance", d.get("allowance"))),
                                 "base_allowance": _num(d.get("allowance")), "used": _num(d.get("planCreditsUsed")),
                                 "remaining": _num(d.get("remaining")), "paid_balance": _num(d.get("paidBalanceCredits")),
                                 "paid_used": _num(d.get("paidCreditsUsed")), "period_end": d.get("periodEnd"),
                                 "period_end_ts": iso_epoch(d.get("periodEnd")), "at": now}
                st.pop("billing_error", None)
            elif r.status_code == 403 and "web application" in (r.text or "").lower():
                # Verificato dal vivo il 2026-12-05: le docs descrivono GET /v1/billing/credits per le chiavi API, ma il server risponde
                # 403 «only accessible from the web application». Senza piano e saldo prepagato la guardia resta CHIUSA (non si indovina).
                st["billing_error"] = {"code": "web_only", "http": 403, "at": now,
                                       "message": "Router9 does not let an API key read the plan or the prepaid balance (HTTP 403: web application only)"}
                st.pop("billing", None)
            else:
                st["billing_error"] = {"code": f"http_{r.status_code}", "message": f"Router9 answered HTTP {r.status_code} to the account check",
                                       "http": r.status_code, "at": now}
                if r.status_code == 401:
                    gate.mark_rejected(PROVIDER, key)       # chiave non valida: nessuna richiesta finché non la si sostituisce
                st.pop("billing", None) if r.status_code in (401, 403) else None
        except (requests.RequestException, ValueError) as exc:
            st["billing_error"] = {"code": "network", "message": f"Router9 not reachable: {type(exc).__name__}", "at": now}
        if models:
            self._read_models(st, s, timeout, now)
        self._save(st)
        return st

    def _read_models(self, st: dict, s: requests.Session, timeout: float, now: float) -> None:
        try:
            r = s.get(f"{self.base}/models", timeout=timeout)           # elenco pubblico: nessuna chiave
            if r.status_code != 200:
                st["models_error"] = {"http": r.status_code, "at": now}
                return
            listed = {m.get("id"): m for m in (r.json() or {}).get("data", []) if isinstance(m, dict)}
            st["models"] = {mid: ({"listed": True, "input_modalities": (listed[mid].get("architecture") or {}).get("input_modalities"),
                                   "output_modalities": (listed[mid].get("architecture") or {}).get("output_modalities"),
                                   "context_length": listed[mid].get("context_length")} if mid in listed else {"listed": False})
                            for mid in self.watch_models()}
            st["models_at"] = now
            st.pop("models_error", None)
        except (requests.RequestException, ValueError) as exc:
            st["models_error"] = {"code": "network", "message": type(exc).__name__, "at": now}

    def ensure_fresh(self) -> None:
        """Prima di una richiesta di generazione: rilegge lo stato dell'account se è vecchio. Mai solleva."""
        if not self.secret():
            return
        st = self.state()
        b = st.get("billing") or {}
        err = st.get("billing_error") or {}
        if st.get("declared") and err.get("code") == "web_only" and self.clock() - (err.get("at") or 0) < VERIFY_TTL_S:
            return                                  # l'endpoint è solo-web: inutile riprovare a ogni richiesta
        if not b or self.clock() - (b.get("at") or 0) > VERIFY_TTL_S:
            try:
                self.verify(models=False)
            except Exception:
                pass

    # ---------- aggiornamento dalle risposte ----------
    def record_response(self, headers: dict | None) -> None:
        """Intestazioni di UNA risposta di Router9 (chiavi in minuscolo): sono la verità sull'account condiviso."""
        h = headers or {}
        if not any(k.startswith(("x-ratelimit", "x-credits")) for k in h):
            return
        st = self.state()
        cur = dict(st.get("headers") or {})
        for src, dst, conv in (("x-ratelimit-limit-4h", "rl_limit", _num), ("x-ratelimit-remaining-4h", "rl_remaining", _num),
                               ("x-ratelimit-reset-4h", "rl_reset", iso_epoch), ("x-credits-limit", "credits_limit", _num),
                               ("x-credits-remaining", "credits_remaining", _num), ("x-credits-reset", "credits_reset", iso_epoch),
                               ("x-credits-rollover", "credits_rollover", _num)):
            if src in h:
                cur[dst] = conv(h[src])
        cur["at"] = self.clock()
        st["headers"] = cur
        self._save(st)

    def note_sent(self) -> None:
        """Una richiesta di generazione sta per partire (contatore locale della finestra di 4 ore, per quando mancano le intestazioni)."""
        st = self.state()
        now = self.clock()
        st["sent"] = [t for t in (st.get("sent") or []) if now - t < WINDOW_S][-20:] + [now]
        self._save(st)

    def record_outcome(self, model: str, *, ok: bool, http: int | None = None, error_class: str | None = None,
                       quota_exhausted: bool = False, retry_after: float | None = None, tokens: int | None = None,
                       quota_scope: str | None = None) -> None:
        """`tokens` e `quota_scope` esistono per parità con le altre guardie (BlazeAPI conta i token del giorno): Router9 conta in crediti."""
        st = self.state()
        now = self.clock()
        acc = dict(st.get("access") or {})
        if ok:
            acc[model] = {"status": "ok", "at": now}
        elif error_class == "plan_required":
            acc[model] = {"status": "requires_upgrade", "at": now}
        elif http == 404:
            acc[model] = {"status": "not_found", "at": now}
        else:
            if quota_exhausted:
                h = dict(st.get("headers") or {})
                h["credits_remaining"], h["at"] = 0.0, now
                if retry_after:
                    h["credits_reset"] = now + retry_after
                st["headers"] = h
            st["last_error"] = {"http": http, "class": error_class, "model": model, "at": now}
            self._save(st)
            return
        st["access"] = acc
        self._save(st)

    def reset_access(self, model: str | None = None) -> None:
        """L'utente chiede di rifare la prova (es. dopo un cambio di piano)."""
        st = self.state()
        if model:
            (st.get("access") or {}).pop(model, None)
        else:
            st["access"] = {}
        self._save(st)

    def declare(self, phrase: str) -> dict:
        """Dichiarazione ESPLICITA dell'utente: «il mio piano Router9 è Free e il saldo prepagato è zero» (letti da Studio > Billing).
        L'app non può verificarlo con una chiave API (l'endpoint è solo-web): la dichiarazione è legata alla chiave e scade dopo 30 giorni."""
        if not self.secret():
            raise ValueError("Store the Router9 key first")
        if (phrase or "").strip().upper() != CONFIRM_PHRASE:
            raise ValueError("The confirmation sentence does not match")
        st = self.state()
        st["declared"] = {"plan": "FREE", "paid_balance": 0, "at": self.clock()}
        self._save(st)
        return st["declared"]

    def withdraw_declaration(self) -> None:
        st = self.state()
        st.pop("declared", None)
        self._save(st)

    # ---------- decisione ----------
    def _credits(self, st: dict) -> tuple[float | None, float | None, float | None]:
        """(crediti residui, allowance, fine periodo) dalla fonte più recente tra endpoint di fatturazione e intestazioni."""
        b, h = st.get("billing") or {}, st.get("headers") or {}
        cands = []                                  # a parità di istante vale la risposta di una richiesta vera (intestazioni), che sta prima
        if h.get("credits_remaining") is not None:
            cands.append((h.get("at") or 0, h["credits_remaining"], h.get("credits_limit") or b.get("allowance"),
                          h.get("credits_reset") or b.get("period_end_ts")))
        if b.get("remaining") is not None:
            cands.append((b.get("at") or 0, b["remaining"], b.get("allowance"), b.get("period_end_ts")))
        if not cands:
            return None, None, None
        _, rem, allow, end = max(cands, key=lambda c: c[0])
        return rem, allow, end

    def window(self, st: dict, now: float) -> dict:
        h = st.get("headers") or {}
        limit = int(h.get("rl_limit") or DEFAULT_WINDOW_LIMIT)
        safe = max(1, int(limit * WINDOW_SAFETY))
        sent = [t for t in (st.get("sent") or []) if now - t < WINDOW_S]
        rem, reset = h.get("rl_remaining"), h.get("rl_reset")
        header_live = rem is not None and reset is not None and reset > now
        return {"limit": limit, "safe_limit": safe, "remaining": int(rem) if header_live else None,
                "reset_at": reset if header_live else None, "sent_local_4h": len(sent),
                "oldest_sent": min(sent) if sent else None}

    def verdict(self, model: str | None = None, *, needs_access: bool = False, now: float | None = None) -> dict:
        """{'allowed': bool, 'code': ..., 'reason': testo per l'utente, 'wait_s': secondi o None}. Nel dubbio: NON ammesso."""
        now = self.clock() if now is None else now
        if not self.secret():
            return {"allowed": False, "code": "no_key", "reason": "credential missing", "wait_s": None}
        st = self.state()
        b = st.get("billing")
        declared = st.get("declared")
        if (not b or not b.get("plan")) and declared:           # i dati veri del provider, se ci sono, hanno la precedenza
            if now - (declared.get("at") or 0) > DECLARATION_TTL_S:
                return {"allowed": False, "code": "declaration_expired", "wait_s": None,
                        "reason": "Your Router9 plan declaration is older than 30 days. Check Studio > Billing again (plan Free, prepaid balance 0) "
                                  "and confirm it in Settings"}
            b = {"plan": "FREE", "paid_balance": 0, "at": now}
        if not b or not b.get("plan"):
            err = st.get("billing_error") or {}
            if err.get("code") == "web_only":
                return {"allowed": False, "code": "unverified", "wait_s": None,
                        "reason": "Router9 does not let an API key read the plan or the prepaid balance (HTTP 403: web application only), so this app "
                                  "cannot rule out a charge and sends nothing. Check Studio > Billing yourself: plan Free and prepaid balance 0"}
            why = f" ({err.get('message')})" if err.get("message") else ""
            return {"allowed": False, "code": "unverified", "wait_s": None,
                    "reason": "Router9 account not verified yet" + why + ": open Settings > Router9 and run the account check "
                              "(it reads your plan and prepaid balance and uses no credits)"}
        if now - (b.get("at") or 0) > VERIFY_TTL_S * 6:
            return {"allowed": False, "code": "stale", "wait_s": None,
                    "reason": "Router9 account check is out of date and could not be refreshed: no request is sent until it is"}
        if b["plan"] != "FREE":
            return {"allowed": False, "code": "paid_plan", "wait_s": None,
                    "reason": f"Your Router9 account is on the {b['plan']} plan. University Agent only uses free tiers, so it will not send requests that could be billed"}
        if b.get("paid_balance") is None:
            return {"allowed": False, "code": "unverified", "wait_s": None,
                    "reason": "Router9 did not report the prepaid balance: without it the app cannot rule out a charge"}
        if b["paid_balance"] > 0:
            return {"allowed": False, "code": "prepaid_balance", "wait_s": None,
                    "reason": f"Your Router9 account holds a prepaid balance ({int(b['paid_balance']):,} credits). When the free credits run out Router9 "
                              "spends that balance, which is real money, so the app does not use Router9 while it is above zero"}
        if needs_access and model:
            acc = (st.get("access") or {}).get(model) or {}
            if acc.get("status") == "requires_upgrade":
                return {"allowed": False, "code": "requires_upgrade", "wait_s": None,
                        "reason": "Not available on the Free plan (Router9 answered 403 model_requires_upgrade)"}
            if acc.get("status") == "not_found":
                return {"allowed": False, "code": "not_found", "wait_s": None,
                        "reason": "Router9 does not offer this model ID (404 model_not_found)"}
            if acc.get("status") != "ok":
                return {"allowed": False, "code": "access_unconfirmed", "wait_s": None,
                        "reason": "Free-plan access to this model is not confirmed yet: run the access test in Settings > Router9 (it uses 1 of the 5 free requests)"}
        rem, allow, end = self._credits(st)
        if rem is not None:
            floor = max(MIN_FLOOR, int((allow or 10000) * CREDIT_MARGIN))
            if rem <= floor:
                wait = max(0.0, end - now) if end and end > now else None
                return {"allowed": False, "code": "credits_low", "wait_s": wait,
                        "reason": f"Free credits nearly used ({int(rem):,} left, the app stops at {floor:,}). Router9 renews them on {self._fmt(end)}"}
        w = self.window(st, now)
        if w["remaining"] is not None and w["remaining"] <= w["limit"] - w["safe_limit"]:
            return {"allowed": False, "code": "window", "wait_s": max(1.0, w["reset_at"] - now),
                    "reason": f"4-hour request window used ({w['remaining']} of {w['limit']} left, kept in reserve)"}
        if w["sent_local_4h"] >= w["safe_limit"]:
            return {"allowed": False, "code": "window", "wait_s": max(1.0, w["oldest_sent"] + WINDOW_S - now),
                    "reason": f"4-hour request window: {w['sent_local_4h']} requests already sent by this app (limit {w['limit']}, the app uses at most {w['safe_limit']})"}
        return {"allowed": True, "code": "ok", "reason": None, "wait_s": None}

    @staticmethod
    def _fmt(ts: float | None) -> str:
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts else "the next billing period"

    # ---------- per l'interfaccia ----------
    def snapshot(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        st = self.state()
        b = st.get("billing") or {}
        declared = None if b.get("plan") else st.get("declared")
        rem, allow, end = self._credits(st)
        v = self.verdict(now=now)
        # il verdetto dello stato dell'account (senza il controllo per-modello) dice se Router9 è, in generale, usabile
        status, tone = (("Available", "ok") if v["allowed"] else
                        (v["reason"].split(". ")[0][:140], "warn" if v["code"] in ("window", "credits_low") else "err"))
        w = self.window(st, now)
        plan = b.get("plan") or ("FREE" if declared else None)
        return {"provider": PROVIDER, "unit": "credits", "configured": bool(self.secret()), "verified": bool(plan),
                "verified_at": b.get("at") or (declared or {}).get("at"), "plan_source": "provider" if b.get("plan") else "declared" if declared else None,
                "declaration": ({"at": declared["at"], "expires_at": declared["at"] + DECLARATION_TTL_S} if declared else None),
                "web_only": (st.get("billing_error") or {}).get("code") == "web_only", "confirm_phrase": CONFIRM_PHRASE,
                "billing_error": st.get("billing_error"), "plan": plan, "free_plan": plan == "FREE",
                "credits": {"allowance": allow, "remaining": rem, "used": b.get("used"),
                            "reset_at": end, "reset_label": self._fmt(end) if end else None,
                            "source": "billing endpoint / response headers", "stop_below": max(MIN_FLOOR, int((allow or 10000) * CREDIT_MARGIN))},
                "prepaid": {"balance_credits": b.get("paid_balance") if b.get("plan") else (0 if declared else None), "used_credits": b.get("paid_used"),
                            "declared": bool(declared)},
                "window": w, "access": st.get("access") or {}, "models": st.get("models") or {}, "last_error": st.get("last_error"),
                "allowed": v["allowed"], "code": v["code"], "blocked_reason": v["reason"], "wait_s": v["wait_s"],
                "status": status, "tone": tone, "warning": SHARED_WARNING}
