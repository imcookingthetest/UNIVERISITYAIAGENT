"""Cloudflare Workers AI: contabilità dei Neurons, prenotazioni e arresto preventivo.

Principi (vedi docs/QUOTA_CLOUDFLARE.md):
- ogni chiamata a un modello Cloudflare lascia UNA riga nel registro `usage_ledger` (SQLite), con la fonte del numero:
  `measured` (restituito dal provider in usage.neurons), `estimated` (calcolato da prezzi ufficiali e dimensione
  della richiesta, con un margine prudente) oppure `unknown` (richiesta rifiutata prima dell'esecuzione: consumo non
  verificato, contato 0 ma mostrato a parte). Una stima non viene mai presentata come misura.
- prima di ogni richiesta si PRENOTA il costo stimato (`usage_reservations`, dentro una transazione): richieste
  concorrenti vedono le prenotazioni delle altre. A risposta ricevuta la prenotazione diventa la riga del registro
  (con il valore misurato, se c'è); in caso di errore viene rilasciata o convertita in stima prudente.
- una richiesta parte solo se uso + prenotazioni + costo stimato resta sotto il limite applicabile:
    soglia 75%  → avviso;
    soglia 80%  → stop di revisioni e lavoro non essenziale (agenti `discretionary_agents`);
    soglia 85%  → stop di ogni nuova richiesta Cloudflare (il restante 15% è riserva di sicurezza).
  Le soglie sono configurabili (config/app_providers.json, e dalle impostazioni) e non possono superare il 95%.
- l'allocazione giornaliera si azzera alle 00:00 UTC (documentazione Cloudflare Workers AI, Pricing). Il conteggio è
  per account (impronta dell'Account ID), non per chiave né per processo.
- nessuna rotazione tra più account e nessun aggiramento del limite: se la quota non basta il task resta in coda.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .quota import seconds_to_utc_midnight, utc_day

PROVIDER = "cloudflare"
DEFAULT_POLICY = {
    "warn": 0.75, "discretionary_stop": 0.80, "hard_stop": 0.85,
    "discretionary_agents": ["quality", "correction", "vision"],
    "estimate_margin": 1.10,                # le stime si gonfiano del 10% (prudenza)
    "unknown_estimate_neurons": 300.0,      # richiesta di cui non si conosce il prezzo: mai considerata gratuita
    "reservation_ttl_s": 600.0,             # una prenotazione dimenticata scade da sola
    "max_threshold": 0.95,
}
STAGE_AGENT = {"stt": "audio", "notes": "writing", "vision": "vision", "quality": "quality"}


class QuotaBlocked(Exception):
    """Richiesta non inviata per proteggere la quota: il task resta in coda ('Waiting for provider quota')."""

    def __init__(self, reason: str, wait_s: float, hard: bool = True):
        super().__init__(reason)
        self.reason, self.wait_s, self.hard = reason, wait_s, hard


def account_fingerprint(account_id: str | None) -> str:
    """Identificativo stabile e non reversibile dell'account (non si salva l'Account ID nel database)."""
    return hashlib.sha256(("ua-acct:" + account_id).encode()).hexdigest()[:12] if account_id else "no-account"


@dataclass
class Reservation:
    id: int
    account: str
    day: str
    amount: float
    basis: str
    call_key: str
    stage: str
    agent: str | None
    model: str
    session_id: str | None
    task_id: int | None
    attempt: int | None


class NeuronQuota:
    def __init__(self, db, allocation: float, policy: dict | None, clock: Callable[[], float] = time.time,
                 account_id: Callable[[], str | None] = lambda: None, prefs=None, provider: str = PROVIDER):
        self.db, self.base_allocation, self.clock, self.account_id, self.prefs = db, float(allocation), clock, account_id, prefs
        self.provider = provider
        self.policy = {**DEFAULT_POLICY, **(policy or {})}

    # ------------------------------------------------------------ configurazione
    def _prefs(self) -> dict:
        return (self.prefs.get("quota_cloudflare", {}) if self.prefs else {}) or {}

    def thresholds(self) -> dict:
        user = self._prefs().get("thresholds", {})
        th = {k: float(user.get(k, self.policy[k])) for k in ("warn", "discretionary_stop", "hard_stop")}
        top = float(self.policy["max_threshold"])
        th = {k: max(0.05, min(v, top)) for k, v in th.items()}
        th["discretionary_stop"] = min(th["discretionary_stop"], th["hard_stop"])
        th["warn"] = min(th["warn"], th["discretionary_stop"])
        return th

    def set_thresholds(self, warn: float, discretionary_stop: float, hard_stop: float) -> dict:
        if not (0.05 <= warn <= discretionary_stop <= hard_stop <= float(self.policy["max_threshold"])):
            raise ValueError("Thresholds must satisfy 5% <= warning <= optional-work stop <= hard stop <= "
                             f"{int(self.policy['max_threshold'] * 100)}%")
        data = dict(self._prefs())
        data["thresholds"] = {"warn": warn, "discretionary_stop": discretionary_stop, "hard_stop": hard_stop}
        self.prefs.set("quota_cloudflare", data)
        return self.thresholds()

    def plan(self, account: str) -> dict:
        return (self._prefs().get("accounts", {}) or {}).get(account, {})

    def confirm_plan(self, free: bool, allocation: float | None = None) -> dict:
        """L'utente dichiara che l'account è nel piano Free (l'applicazione non può verificarlo con il token Workers AI).
        L'allocazione può essere solo ABBASSATA: oltre i Neurons gratuiti si pagherebbe."""
        account = account_fingerprint(self.account_id())
        data = dict(self._prefs())
        accounts = dict(data.get("accounts", {}))
        entry = {"plan": "free" if free else "unconfirmed", "confirmed_at": time.time() if free else None}
        if allocation is not None:
            if not 0 < allocation <= self.base_allocation:
                raise ValueError(f"Allocation must be between 1 and {int(self.base_allocation)} Neurons per day")
            entry["allocation"] = float(allocation)
        accounts[account] = entry
        data["accounts"] = accounts
        self.prefs.set("quota_cloudflare", data)
        return self.plan(account)

    def allocation(self, account: str | None = None) -> float:
        account = account or account_fingerprint(self.account_id())
        custom = self.plan(account).get("allocation")
        return min(self.base_allocation, float(custom)) if custom else self.base_allocation

    # ------------------------------------------------------------ stime
    def estimate(self, stage: str, mcfg: dict, size: float, out_tokens: float = 0.0) -> tuple[float, str]:
        c = mcfg.get("cost") or {}
        margin = float(self.policy["estimate_margin"])
        if stage == "stt" and "neurons_per_audio_min" in c and size > 0:
            return size / 60.0 * c["neurons_per_audio_min"] * margin, "audio_seconds"
        if "neurons_per_m_in" in c and stage != "stt":
            return (size / 1e6 * c["neurons_per_m_in"] + out_tokens / 1e6 * c.get("neurons_per_m_out", 0.0)) * margin, \
                "tokens_estimated"
        return float(self.policy["unknown_estimate_neurons"]), "fallback_unknown_cost"

    def tokens_cost(self, mcfg: dict, tokens_in: float, tokens_out: float) -> float | None:
        c = mcfg.get("cost") or {}
        if "neurons_per_m_in" not in c:
            return None
        return (tokens_in / 1e6 * c["neurons_per_m_in"] + tokens_out / 1e6 * c.get("neurons_per_m_out", 0.0)) \
            * float(self.policy["estimate_margin"])

    # ------------------------------------------------------------ lettura
    def _sums(self, conn, account: str, day: str, now: float) -> dict:
        """Totali del giorno. `measured`/`estimated` comprendono TUTTO il registro dell'app (anche l'importazione storica dei
        benchmark, mostrata a parte in `imported_*`); `external` è il consumo della dashboard che l'app non ha generato."""
        out = {"measured": 0.0, "estimated": 0.0, "unknown_calls": 0, "reserved": 0.0, "imported_measured": 0.0,
               "imported_estimated": 0.0, "external": 0.0}
        for r in conn.execute("SELECT source, origin, SUM(amount) a, COUNT(*) n FROM usage_ledger WHERE provider=? AND account=?"
                              " AND day=? AND superseded=0 GROUP BY source, origin", (self.provider, account, day)):
            if r["source"] == "unknown":
                out["unknown_calls"] += r["n"]
            else:
                out[r["source"]] += r["a"] or 0.0
                if r["origin"] != "app":
                    out["imported_" + r["source"]] += r["a"] or 0.0
        out["reserved"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM usage_reservations WHERE provider=? AND"
                                       " account=? AND day=? AND expires_at>?", (self.provider, account, day, now)).fetchone()[0]
        b = self._baseline_row(conn, account, day)
        out["external"] = float(b["external"]) if b else 0.0
        out["used"] = out["measured"] + out["estimated"] + out["external"]
        return out

    # ------------------------------------------------------------ baseline esterna (dashboard)
    @staticmethod
    def _baseline_row(conn, account: str, day: str, provider: str = PROVIDER):
        return conn.execute("SELECT * FROM quota_baselines WHERE provider=? AND account=? AND day=? AND superseded=0"
                            " ORDER BY id DESC LIMIT 1", (provider, account, day)).fetchone()

    def set_baseline(self, dashboard_total: float, note: str | None = None) -> dict:
        """L'utente legge sulla dashboard Cloudflare il consumo di OGGI (UTC) e lo inserisce. La dashboard è la fonte
        autorevole: `external = dashboard - quanto l'app ha già registrato oggi` (>= 0), così nulla viene contato due volte
        e il consumo non generato dall'app (altri strumenti, benchmark non registrati) non viene mai ignorato."""
        total = float(dashboard_total)
        if not (0 <= total <= 1_000_000):
            raise ValueError("The dashboard value must be a number of Neurons between 0 and 1,000,000")
        if not self.account_id():
            raise ValueError("No Cloudflare account is configured")
        now = self.clock()
        day, account = utc_day(now), account_fingerprint(self.account_id())
        with self.db.tx() as conn:
            s = self._sums(conn, account, day, now)
            app = s["measured"] + s["estimated"]
            external = max(0.0, total - app)
            conn.execute("UPDATE quota_baselines SET superseded=1 WHERE provider=? AND account=? AND day=? AND superseded=0",
                         (self.provider, account, day))
            conn.execute("INSERT INTO quota_baselines(provider,account,day,dashboard_total,app_recorded,external,entered_at,note)"
                         " VALUES(?,?,?,?,?,?,?,?)", (self.provider, account, day, total, app, external, now, (note or "")[:200]))
        return {"dashboard_total": total, "app_recorded": round(app, 1), "external": round(external, 1),
                "dashboard_below_ledger": total < app}

    def agent_class(self, stage: str, agent: str | None) -> str:
        agent = agent or STAGE_AGENT.get(stage, stage)
        return "discretionary" if agent in self.policy["discretionary_agents"] else "essential"

    # ------------------------------------------------------------ prenotazione
    def reserve(self, *, stage: str, model: str, amount: float, basis: str, agent: str | None = None,
                session_id: str | None = None, task_id: int | None = None, attempt: int | None = None,
                seq: int | None = None, ceiling: float | None = None) -> Reservation:
        now = self.clock()
        day = utc_day(now)
        account = account_fingerprint(self.account_id())
        th = self.thresholds()
        cls = self.agent_class(stage, agent)
        frac = th["discretionary_stop"] if cls == "discretionary" else th["hard_stop"]
        if ceiling is not None:
            frac = min(frac, ceiling)
        alloc = self.allocation(account)
        # chiave unica di QUESTA chiamata (task e tentativo restano colonne a parte): scrivere due volte lo stesso esito non
        # raddoppia il conto, e due chiamate diverse dello stesso tentativo non si fondono mai (un task rimandato può
        # ripartire dallo stesso numero di tentativo).
        call_key = f"c{uuid.uuid4().hex}"
        with self.db.tx() as conn:
            s = self._sums(conn, account, day, now)
            used = s["used"]
            if used + s["reserved"] + amount > alloc * frac:
                hard_wait = used + amount > alloc * frac       # bloccata anche senza le richieste in corso
                what = ("optional work" if cls == "discretionary" else "any request") + f" above {int(frac * 100)}%"
                raise QuotaBlocked(
                    f"Waiting for provider quota: {used + s['reserved']:.0f}+{amount:.0f} of {alloc:.0f} Neurons would "
                    f"pass the stop for {what}", seconds_to_utc_midnight(now) + 5 if hard_wait else 20.0, hard_wait)
            sid, tid = self.db.known_refs(conn, session_id, task_id)
            rid = conn.execute(
                "INSERT INTO usage_reservations(provider,account,day,amount,created_at,expires_at,stage,agent,model,"
                "session_id,task_id,attempt,call_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.provider, account, day, amount, now, now + float(self.policy["reservation_ttl_s"]), stage, agent,
                 model, sid, tid, attempt, call_key)).lastrowid
        return Reservation(rid, account, day, amount, basis, call_key, stage, agent, model, session_id, task_id, attempt)

    # ------------------------------------------------------------ esito
    def _write(self, conn, r: Reservation, amount: float, source: str, basis: str, ok: bool) -> None:
        conn.execute("DELETE FROM usage_reservations WHERE id=?", (r.id,))
        sid, tid = self.db.known_refs(conn, r.session_id, r.task_id)
        conn.execute("INSERT OR IGNORE INTO usage_ledger(provider,account,day,ts,model,agent,session_id,task_id,attempt,"
                     "unit,amount,source,basis,ok,call_key) VALUES(?,?,?,?,?,?,?,?,?,'neurons',?,?,?,?,?)",
                     (self.provider, r.account, r.day, self.clock(), r.model, r.agent, sid, tid, r.attempt,
                      float(amount), source, basis, int(ok), r.call_key))

    def commit(self, r: Reservation, *, measured: float | None, tokens: tuple[float, float] | None = None,
               mcfg: dict | None = None) -> dict:
        """Risposta ricevuta: valore misurato se il provider lo ha restituito, altrimenti stima prudente."""
        if isinstance(measured, (int, float)) and measured >= 0:
            amount, source, basis = float(measured), "measured", "usage.neurons"
        else:
            by_tokens = self.tokens_cost(mcfg or {}, *tokens) if tokens and any(tokens) else None
            if by_tokens is not None:
                amount, source, basis = by_tokens, "estimated", "tokens_reported"
            else:
                amount, source, basis = r.amount, "estimated", r.basis
        with self.db.tx() as conn:
            self._write(conn, r, amount, source, basis, True)
            if r.task_id is not None and r.attempt is not None:
                # il task è riuscito: i tentativi precedenti falliti senza esito certo non si contano due volte
                # (stesso task, stesso modello, tentativi precedenti; modelli diversi restano contati entrambi)
                conn.execute("UPDATE usage_ledger SET superseded=1 WHERE task_id=? AND model=? AND ok=0 AND superseded=0 AND"
                             " basis IN ('unconfirmed_failure','interrupted') AND attempt IS NOT NULL AND attempt<?",
                             (r.task_id, r.model, r.attempt))
        return {"amount": amount, "source": source, "basis": basis}

    def fail(self, r: Reservation, kind: str, measured: float | None = None) -> dict:
        """kind: 'rejected' (non eseguita: 0, consumo 'unknown'), 'unconfirmed' (potrebbe aver consumato: stima prudente),
        'exhausted' (il provider dice che l'allocazione è finita: il conteggio viene portato al 100%)."""
        with self.db.tx() as conn:
            if isinstance(measured, (int, float)) and measured >= 0:       # risposta con consumo, anche se inutilizzabile
                self._write(conn, r, float(measured), "measured", "usage.neurons", False)
                res = {"amount": float(measured), "source": "measured", "basis": "usage.neurons"}
            elif kind == "unconfirmed":
                self._write(conn, r, r.amount, "estimated", "unconfirmed_failure", False)
                res = {"amount": r.amount, "source": "estimated", "basis": "unconfirmed_failure"}
            else:
                self._write(conn, r, 0.0, "unknown", "rejected_before_execution", False)
                res = {"amount": 0.0, "source": "unknown", "basis": "rejected_before_execution"}
            if kind == "exhausted":
                s = self._sums(conn, r.account, r.day, self.clock())
                gap = self.allocation(r.account) - s["used"]
                if gap > 0:
                    conn.execute("INSERT OR IGNORE INTO usage_ledger(provider,account,day,ts,model,unit,amount,source,basis,"
                                 "ok,call_key) VALUES(?,?,?,?,?,'neurons',?,'estimated','provider_reported_exhaustion',1,?)",
                                 (self.provider, r.account, r.day, self.clock(), r.model, gap,
                                  f"exhausted:{r.account}:{r.day}"))
        return res

    def release(self, r: Reservation) -> None:
        """Nessuna richiesta è partita (errore interno prima dell'invio): la prenotazione sparisce senza traccia di consumo."""
        self.db.execute("DELETE FROM usage_reservations WHERE id=?", (r.id,))

    def recover(self) -> int:
        """Avvio: prenotazioni rimaste da un arresto brusco = richieste forse in volo. Diventano stime prudenti
        (`interrupted`), annullate se il task poi riesce (stesso task, tentativo successivo)."""
        n = 0
        with self.db.tx() as conn:
            for row in conn.execute("SELECT * FROM usage_reservations WHERE provider=?", (self.provider,)).fetchall():
                r = Reservation(row["id"], row["account"], row["day"], row["amount"], "interrupted", row["call_key"],
                                row["stage"], row["agent"], row["model"], row["session_id"], row["task_id"], row["attempt"])
                self._write(conn, r, row["amount"], "estimated", "interrupted", False)
                n += 1
        return n

    # ------------------------------------------------------------ stato per l'interfaccia
    def snapshot(self) -> dict:
        now = self.clock()
        day = utc_day(now)
        acct_id = self.account_id()
        account = account_fingerprint(acct_id)
        alloc = self.allocation(account)
        th = self.thresholds()
        with self.db.tx() as conn:       # lettura coerente
            s = self._sums(conn, account, day, now)
            exhausted = conn.execute("SELECT 1 FROM usage_ledger WHERE provider=? AND account=? AND day=? AND"
                                     " basis='provider_reported_exhaustion'", (self.provider, account, day)).fetchone()
            by_agent = {(r["agent"] or "other"): round(r["a"], 1) for r in conn.execute(
                "SELECT agent, SUM(amount) a FROM usage_ledger WHERE provider=? AND account=? AND day=? AND superseded=0"
                " GROUP BY agent", (self.provider, account, day))}
            by_source = {r["source"]: r["n"] for r in conn.execute(
                "SELECT source, COUNT(*) n FROM usage_ledger WHERE provider=? AND account=? AND day=? AND superseded=0"
                " GROUP BY source", (self.provider, account, day))}
            base = self._baseline_row(conn, account, day, self.provider)
            last = conn.execute("SELECT * FROM quota_baselines WHERE provider=? AND account=? ORDER BY id DESC LIMIT 1",
                                (self.provider, account)).fetchone()
        used = s["used"]
        frac = (used + s["reserved"]) / alloc if alloc else 1.0
        if not acct_id:
            status, label = "no_account", "No Cloudflare account configured"
        elif exhausted:
            status, label = "exhausted", "Waiting for provider quota (today's allocation is used up)"
        elif frac >= th["hard_stop"]:
            status, label = "blocked", "Waiting for provider quota (safety limit reached)"
        elif frac >= th["discretionary_stop"]:
            status, label = "discretionary_stopped", "Reviews and optional processing paused"
        elif frac >= th["warn"]:
            status, label = "warning", "Quota warning"
        else:
            status, label = "ok", "Within quota"
        reset = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        plan = self.plan(account)
        return {"provider": self.provider, "unit": "neurons", "account": account, "account_label":
                ("…" + acct_id[-4:]) if acct_id else None,
                "plan": "free (confirmed by you)" if plan.get("plan") == "free" else "not confirmed – the Free allocation is used as a hard ceiling",
                "plan_confirmed": plan.get("plan") == "free",
                "day": day, "timezone": "UTC", "resets_at": reset.isoformat(), "resets_in_s": round(seconds_to_utc_midnight(now)),
                "allocation": alloc, "measured": round(s["measured"], 1), "estimated": round(s["estimated"], 1),
                "imported_measured": round(s["imported_measured"], 1), "imported_estimated": round(s["imported_estimated"], 1),
                "external": round(s["external"], 1),
                "reconciled": base is not None,
                "baseline": ({"dashboard_total": base["dashboard_total"], "app_recorded": round(base["app_recorded"], 1),
                              "external": round(base["external"], 1), "entered_at": base["entered_at"], "day": base["day"],
                              "note": base["note"]} if base else None),
                "last_reconciled_at": last["entered_at"] if last else None, "last_reconciled_day": last["day"] if last else None,
                "reserved": round(s["reserved"], 1), "unknown_calls": s["unknown_calls"], "used": round(used, 1),
                "remaining": round(max(0.0, alloc - used - s["reserved"]), 1),
                "remaining_before_stop": round(max(0.0, alloc * th["hard_stop"] - used - s["reserved"]), 1),
                "percent": round(100 * used / alloc, 1) if alloc else 0.0, "status": status, "status_label": label,
                "thresholds": th, "discretionary_agents": self.policy["discretionary_agents"],
                "by_agent": by_agent, "calls_by_source": by_source,
                "note": "Measured = reported by Cloudflare in the response. Estimated = computed from official prices "
                        f"(+{int((self.policy['estimate_margin'] - 1) * 100)}% margin). Unknown = rejected requests, "
                        "counted as 0 but not verified. External = consumption on the Cloudflare dashboard that this "
                        "application did not record (entered by you)."}
