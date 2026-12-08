"""Gateway dei provider e Model Router: allowlist, esito dei test reali, modalità, modalità dati, quote del provider e
limiti per modello (RPM/TPM/RPD), circuit breaker, registro delle chiamate con task e agente.

È l'unico punto da cui l'applicazione parla con i provider. Non esiste fallback verso servizi non in elenco, non
testati o a pagamento; quando l'ordine del profilo porta a un modello di riserva, il cambio viene registrato come evento.
"""
from __future__ import annotations

import contextvars
import json
import os
import random
import re
import threading
import time
from collections import deque
from typing import Callable

from . import profiles
from .config import Settings
from .neurons import NeuronQuota, QuotaBlocked
from .providers import gate
from .providers.base import NetworkBlocked, ProviderError, QuotaExhausted
from .providers.http import CloudflareStt, GeminiChat, GeminiStt, OpenAICompatChat, OpenAICompatStt
from .providers.mock import MockChat, MockStt
from .quota import Quota, QuotaExceeded
from .registry import AGENT_BY_KIND, ModelRegistry
from .usage import day_of, day_start
from .usage import seconds_to_reset as usage_seconds_to_reset
from .secrets_store import redact

# Task in esecuzione nel thread corrente (impostato dall'orchestratore): serve a collegare ogni chiamata al suo task.
CURRENT_TASK: contextvars.ContextVar[dict | None] = contextvars.ContextVar("ua_current_task", default=None)
# Agente per conto del quale si sta chiamando il modello. Il task in esecuzione non basta: i giri di scrittura finali girano DENTRO
# il task 'finalize' (agente "finalizer", senza modello) ma sono del Writing Agent: scelta del modello, limiti e registro devono
# seguire l'agente che lavora davvero, non il task che lo ospita.
ACTING_AGENT: contextvars.ContextVar[str | None] = contextvars.ContextVar("ua_acting_agent", default=None)


def effective_agent(cur: dict | None = None) -> str | None:
    return ACTING_AGENT.get() or (cur if cur is not None else (CURRENT_TASK.get() or {})).get("agent")
MODEL_SAFETY = 0.8     # per i limiti per modello (RPM/TPM/RPD) si usa al massimo l'80%
MAX_QUOTA_DEFER_S = 900.0   # un task bloccato dalla quota si ricontrolla almeno ogni 15 minuti (soglie cambiate, nuovo giorno)
GATED_PROVIDERS = {"gemini"}   # provider dietro il cancello di fatturazione (providers/gate.py)
MAX_FAILS_PER_MODEL_PER_TASK = 2   # un task non ritenta lo stesso modello oltre 2 volte (tutti i suoi tentativi insieme)
BREAKER_WINDOW_S = 1200.0       # interruttore del modello: finestra in cui si contano i fallimenti lato provider
BREAKER_MIN_FAILS = 3           # almeno 3 fallimenti nella finestra...
BREAKER_FAIL_RATE = 0.5         # ...e almeno la metà delle richieste fallite: il modello è "instabile" e si mette in pausa
BREAKER_BASE_S = 300.0          # prima pausa 5 minuti, poi raddoppia (con jitter) fino a BREAKER_MAX_S
BREAKER_MAX_S = 1800.0
JITTER = (0.85, 1.15)           # le attese di backoff sono moltiplicate per un fattore casuale (niente richieste sincronizzate)


class Deferred(Exception):
    """Nessun provider utilizzabile ora: il task va rimandato (non è un errore).
    code: 'quota' (Waiting for provider quota) | 'provider' (Waiting for provider)."""

    def __init__(self, retry_in: float, reason: str, code: str = "provider"):
        super().__init__(reason)
        self.retry_in, self.reason, self.code = retry_in, reason, code


def error_code(exc: Exception) -> str:
    if isinstance(exc, NetworkBlocked):
        return "network_blocked"
    if isinstance(exc, QuotaExhausted):
        return "quota_exhausted"
    msg = str(exc)
    for code in ("429", "402", "401", "403", "500", "502", "503", "504"):
        if f"HTTP {code}" in msg:
            return f"http_{code}"
    if msg.startswith("rete"):
        return "network"
    return "provider_error"


# Cause di un fallimento, distinte dallo stato HTTP: un 503 "high demand" non è una quota esaurita, un 429 al minuto non è un
# limite giornaliero, un timeout non è un rifiuto. Registrate in provider_calls.error_class e mostrate nel cruscotto.
TRANSIENT_CLASSES = ("provider_unavailable", "timeout", "network")      # lato provider/rete: contano per l'interruttore del modello
TASK_FAIL_CLASSES = TRANSIENT_CLASSES + ("provider_error", "invalid_output", "invalid_request")


def http_status_of(exc: Exception) -> int | None:
    http = getattr(exc, "http_status", None)
    if http is None:
        m = re.search(r"HTTP (\d{3})", str(exc))
        http = int(m.group(1)) if m else None
    return http


def classify_error(exc: Exception) -> str:
    if getattr(exc, "error_class", None):
        return exc.error_class
    if isinstance(exc, NetworkBlocked):
        return "network_blocked"
    if isinstance(exc, QuotaExhausted):
        return "quota_exhausted"
    if isinstance(exc, gate.BillingGateClosed):
        return "gate_closed"
    http = http_status_of(exc)
    status = str(getattr(exc, "api_status", "") or "").upper()
    if http == 429 or status == "RESOURCE_EXHAUSTED":
        return "quota_exhausted" if getattr(exc, "quota_scope", None) == "day" else "rate_limited"
    if http in (502, 503) or status == "UNAVAILABLE":
        return "provider_unavailable"
    if http == 504 or status == "DEADLINE_EXCEEDED":
        return "timeout"
    if http in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
        return "auth"
    if http == 402:
        return "payment_required"
    if http in (400, 404, 413, 422) or status in ("INVALID_ARGUMENT", "NOT_FOUND", "FAILED_PRECONDITION"):
        return "invalid_request"
    if str(exc).startswith("rete"):
        return "timeout" if "Timeout" in str(exc) else "network"
    return "provider_error"


class Gateway:
    def __init__(self, cfg: dict, db, settings: Settings, quota: Quota, secrets: Callable[[str], str | None],
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 overrides: dict | None = None, profile: str | None = None,
                 metered: dict[str, NeuronQuota] | None = None, prefs=None, guards: dict | None = None):
        self.cfg, self.db, self.s, self.quota, self.secrets = cfg, db, settings, quota, secrets
        self.metered = metered or {}              # provider -> gestore dei Neurons (registro, prenotazioni, soglie)
        self.guards = guards or {}                # provider -> guardia di fatturazione/quota condivisa (oggi solo Router9: router9.py)
        self.clock, self.sleep = clock, sleep
        self.overrides = overrides or {}          # {(provider, model): adapter}  (test e mock condivisi)
        self.prefs = prefs                        # preferenze locali: profilo Custom, interruttori provider, limiti modificati
        self._profile = profile
        self.model_safety = MODEL_SAFETY
        self._last_call: dict[tuple, float] = {}
        self._circuit: dict[str, float] = {}
        self._fail_streak: dict[str, int] = {}
        self._cool: dict[tuple, dict] = {}        # (provider, model) -> attesa dopo 429/503 (solo quel modello, mai tutto il provider)
        self._window: dict[tuple, deque] = {}     # (provider, model) -> deque[[ts, tokens, stimato?]] ultimi 60 s
        self._health: dict[tuple, deque] = {}     # (provider, model) -> deque[(ts, ok)] ultimi esiti, per l'interruttore del modello
        self._breaker: dict[tuple, dict] = {}     # (provider, model) -> {'until', 'trips', 'fails', 'total'}: pausa per instabilità
        self._tl = threading.local()              # id dell'ultima riga di provider_calls scritta da questo thread
        self.rng = random.Random()                # jitter dei backoff (iniettabile nei test)
        self._lock = threading.Lock()

    # ---------- preferenze dell'utente ----------
    def _pref(self, key: str, default=None):
        return self.prefs.get(key, default) if self.prefs is not None else default

    @property
    def registry(self) -> ModelRegistry:
        """Profilo attivo; un profilo dell'utente si rilegge dalle preferenze a ogni uso, così una modifica vale subito."""
        if self.prefs is None:
            return ModelRegistry(self.cfg, self._profile)
        mine = profiles.get(self.prefs, self._profile) if profiles.is_user_key(self._profile) else None
        return ModelRegistry(self.cfg, self._profile, mine, lambda: profiles.listing(self.prefs))

    def set_profile(self, profile: str | None) -> None:
        self._profile = profile

    def orchestrator_options(self) -> dict:
        """Impostazioni dell'orchestratore in uso: quelle del profilo attivo dell'utente, altrimenti i valori predefiniti di Settings.
        Sempre valide e nei limiti: un valore salvato fuori limite viene ignorato."""
        reg = self.registry
        return profiles.effective(self.s, (reg.custom or {}).get("orchestrator") if reg.is_custom else None)

    def provider_enabled(self, pname: str) -> bool:
        """Interruttore dell'utente (Settings) sopra il valore di configurazione. Spegnere un provider NON cancella la
        credenziale; accenderlo NON apre il cancello di fatturazione (controllato a parte, sempre)."""
        switch = self._pref("provider_switch", {}) or {}
        if pname in switch and self.cfg["providers"].get(pname, {}).get("kind") != "mock":
            return bool(switch[pname])
        return bool(self.cfg["providers"].get(pname, {}).get("enabled"))

    def limits(self, pname: str, model: str) -> dict:
        """RPM/TPM/RPD del modello: valori del registro, sostituiti da quelli che l'utente ha letto in AI Studio."""
        base = dict((self.cfg["providers"].get(pname, {}).get("models", {}).get(model) or {}).get("limits") or {})
        mine = ((self._pref("model_limits", {}) or {}).get(f"{pname}:{model}")) or {}
        merged = {k: mine[k] if isinstance(mine.get(k), int) and mine[k] > 0 else base.get(k) for k in ("rpm", "tpm", "rpd")}
        merged = {k: v for k, v in merged.items() if v}
        return {**merged, "source": "user" if any(k in mine for k in ("rpm", "tpm", "rpd")) else "registry"} if merged or mine else {}

    def agent_enabled(self, agent: str) -> bool:
        return self.registry.agent_enabled(agent)

    def kind_enabled(self, kind: str) -> bool:
        """Un task di questo tipo può entrare in coda? (agente opzionale spento = nessun task)."""
        spec = AGENT_BY_KIND.get(kind)
        return True if spec is None else self.agent_enabled(spec.id)

    def jitter(self) -> float:
        return self.rng.uniform(*JITTER)

    def cooldown(self, pname: str, model: str, now: float | None = None) -> dict | None:
        """Pausa attiva del modello: dopo 429/503 (attesa indicata dal provider o backoff) oppure interruttore aperto per
        instabilità (molti fallimenti lato provider in poco tempo). Vale la più lunga."""
        now = self.clock() if now is None else now
        rec = self._cool.get((pname, model))
        out = None
        if rec and rec["until"] > now:
            out = {"until": rec["until"], "seconds_left": rec["until"] - now, "label": rec["label"], "code": rec["code"],
                   "streak": rec["streak"]}
        br = self._breaker.get((pname, model))
        if br and br["until"] > now and (out is None or br["until"] > out["until"]):
            out = {"until": br["until"], "seconds_left": br["until"] - now, "code": "breaker", "streak": br["trips"],
                   "label": f"Paused after repeated failures ({br['fails']} of the last {br['total']} requests)"}
        return out

    def _record_health(self, pname: str, model: str, ok: bool, error_class: str | None = None) -> None:
        """Interruttore del modello (circuit breaker). Contano solo i fallimenti lato provider o di rete: 503, timeout, rete.
        Con >= BREAKER_MIN_FAILS fallimenti, almeno la metà delle richieste, negli ultimi BREAKER_WINDOW_S secondi, il modello
        va in pausa 5 minuti (poi 10, 20, 30 al massimo, con jitter). Passata la pausa si prova UNA richiesta: se riesce
        l'interruttore si chiude e lo storico riparte da zero; se fallisce la pausa raddoppia."""
        now, key = self.clock(), (pname, model)
        with self._lock:
            hist = self._health.setdefault(key, deque(maxlen=16))
            br = self._breaker.get(key)
            if ok:
                hist.append((now, True))
                if br and br["until"] <= now:          # richiesta di prova riuscita: interruttore chiuso
                    self._breaker.pop(key, None)
                    hist.clear()
                return
            if error_class not in TRANSIENT_CLASSES:
                return                                 # 429, quota, 400, 401...: hanno la loro gestione, non rendono "instabile" il modello
            hist.append((now, False))
            recent = [x for x in hist if now - x[0] <= BREAKER_WINDOW_S]
            fails = sum(1 for x in recent if not x[1])
            probing = bool(br and br["until"] <= now)
            if probing or (fails >= BREAKER_MIN_FAILS and fails / len(recent) >= BREAKER_FAIL_RATE):
                trips = (br["trips"] if br else 0) + 1
                wait = min(BREAKER_MAX_S, BREAKER_BASE_S * 2 ** (trips - 1)) * self.jitter()
                self._breaker[key] = {"until": now + wait, "trips": trips, "fails": fails, "total": len(recent)}

    def window_snapshot(self, pname: str, model: str, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        with self._lock:
            win = [w for w in self._window.get((pname, model), ()) if now - w[0] < 60]
        return {"requests": len(win), "tokens": int(sum(w[1] for w in win)), "estimated": any(w[2] for w in win)}

    def _cool_down(self, pname: str, model: str, code: int, exc: ProviderError) -> float:
        """429/503: attesa limitata solo per quel modello. 429 = si rispetta Retry-After (o il 'retryDelay' del corpo); senza
        indicazione, e a ogni ripetizione, backoff esponenziale con tetto. Un limite GIORNALIERO attende il reset."""
        now = self.clock()
        n = (self._cool.get((pname, model)) or {}).get("streak", 0) + 1
        if code == 429:
            if getattr(exc, "quota_scope", None) == "day":
                wait = usage_seconds_to_reset(pname, now)
                label = "Daily limit reached (429)"
            else:
                given = exc.retry_after if getattr(exc, "retry_after_given", False) else None
                backoff = min(MAX_QUOTA_DEFER_S, 60.0 * 2 ** (n - 1)) * self.jitter() if n > 1 else 0.0
                wait = max(given or 60.0, backoff)           # l'attesa indicata dal provider si rispetta senza jitter
                label = "Rate limited by the provider (429)"
        else:
            wait = min(600.0, 30.0 * 2 ** (n - 1)) * self.jitter()
            label = "Temporarily unavailable (503)"
        if getattr(exc, "quota_scope", None) not in ("day", "window"):      # 'window' = finestra di 4 ore di Router9: si aspetta quanto dice il provider
            wait = min(wait, MAX_QUOTA_DEFER_S)
        self._cool[(pname, model)] = {"until": now + wait, "label": label, "streak": n, "code": code}
        return wait

    # ---------- guardia di fatturazione (Router9) ----------
    def access_test(self, pname: str, model: str) -> dict:
        """Prova di accesso ESPLICITA (azione dell'utente in Settings): UNA richiesta minima (max 64 token) per confermare che questo
        account può chiamare il modello nel piano Free. Passa dalla stessa guardia di ogni altra richiesta: con piano a pagamento, saldo
        prepagato, crediti sotto il margine o finestra di 4 ore piena non parte nulla. È l'unica richiesta che parte senza che un task la
        chieda, e la riga finisce in provider_calls come ogni altra (nessun agente)."""
        guard = self.guards.get(pname)
        m = self.cfg["providers"].get(pname, {}).get("models", {}).get(model)
        if guard is None or m is None:
            raise KeyError(f"{pname}:{model}")
        guard.verify(models=False)
        v = guard.verdict(model, needs_access=False, now=self.clock())
        if not v["allowed"]:
            return {"ok": False, "sent": False, "blocked": v, "account": guard.snapshot(self.clock())}
        adapter = self._adapter(pname, model, 90.0)
        self._reset_diagnostics(adapter)
        cost, started = {"requests": 1.0}, self.clock()
        guard.note_sent()
        try:
            res = adapter.chat([{"role": "user", "content": "Reply with the single word OK."}], json_mode=False, max_tokens=64)
        except ProviderError as exc:
            self._guard_after(pname, model, adapter, exc)
            eclass, http = classify_error(exc), http_status_of(exc)
            if http == 200 and eclass == "invalid_output":
                guard.record_outcome(model, ok=True)      # HTTP 200: l'account può chiamare il modello (la risposta era vuota, i token sono contati)
            if http == 401:
                gate.mark_rejected(pname, self.secrets(self.cfg["providers"][pname]["credential"]))
            self._log(None, pname, model, "notes", False, started, cost, adapter, exc)
            return {"ok": http == 200 and eclass == "invalid_output", "sent": True, "http": http, "error_class": eclass,
                    "message": (redact(str(exc)) or "")[:240], "account": guard.snapshot(self.clock())}
        self._guard_after(pname, model, adapter, None)
        self._log(None, pname, model, "notes", True, started, cost, adapter, None)
        return {"ok": True, "sent": True, "http": 200, "text": res.text.strip()[:60], "in_tokens": res.in_tokens, "out_tokens": res.out_tokens,
                "latency_s": round(self.clock() - started, 2), "account": guard.snapshot(self.clock())}

    def _guard_verdict(self, pname: str, model: str) -> dict | None:
        """Verdetto della guardia del provider (None = il provider non ne ha una). Solo stato già noto: nessuna rete."""
        guard = self.guards.get(pname)
        if guard is None:
            return None
        m = self.cfg["providers"].get(pname, {}).get("models", {}).get(model) or {}
        return guard.verdict(model, needs_access=(m.get("free_tier") == "account"), now=self.clock())

    def _guard_after(self, pname: str, model: str, adapter, exc: BaseException | None) -> None:
        """Dopo una richiesta: intestazioni (crediti e finestra di 4 ore condivisi con l'account) ed esito per modello."""
        guard = self.guards.get(pname)
        if guard is None:
            return
        try:
            last = getattr(adapter, "last", None) or {}
            guard.record_response(last.get("headers"))
            u = last.get("usage") or {}       # token veri della risposta, quando il provider li riporta (mai stimati): la guardia di BlazeAPI li somma
            tokens = int((u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0)) or None
            if exc is None:
                guard.record_outcome(model, ok=True, tokens=tokens)
            else:
                guard.record_outcome(model, ok=False, http=http_status_of(exc), error_class=classify_error(exc),
                                     quota_exhausted=isinstance(exc, QuotaExhausted), retry_after=getattr(exc, "retry_after", None),
                                     tokens=tokens, quota_scope=getattr(exc, "quota_scope", None))
        except Exception:      # la contabilità della guardia non deve mai far fallire una richiesta già eseguita
            pass

    # ---------- elenco e stato ----------
    def chain(self, stage: str, agent: str | None = None) -> list[tuple[str, str]]:
        """Catena scelta (profilo o Custom), senza modelli finti."""
        return self.registry.chain(stage, agent)

    def exec_chain(self, stage: str, agent: str | None) -> list[tuple[str, str]]:
        """Catena da eseguire. Solo in sviluppo (UA_ALLOW_MOCK=1) in coda c'è il provider finto: mai in produzione."""
        chain = self.chain(stage, agent)
        if self.s.allow_mock and self.registry.per_agent_chain(agent) and not any(p == "mock" for p, _ in chain):
            chain = chain + [("mock", "mock-stt" if stage == "stt" else "mock-chat")]
        return chain

    def why_unusable(self, pname: str, model: str, stage: str, need: str | None = None, agent: str | None = None,
                     pin: bool | None = None) -> str | None:
        """None = utilizzabile ora. pin=True: valuta il modello come scelta dell'utente (anche se il profilo attivo non è Custom)."""
        p = self.cfg["providers"].get(pname)
        m = p["models"].get(model) if p else None
        reg = self.registry
        pinned = pin if pin is not None else (bool(agent) and reg.is_custom)   # scelto dall'utente: "non valutato" sì, "bocciato" no
        if not p or not m or (stage not in m.get("stages", []) and not pinned):
            return "not on the allowlist"
        if not self.provider_enabled(pname):
            return "turned off in Settings (the saved key is kept)"
        if pname in GATED_PROVIDERS and not gate.is_open():     # cancello di fatturazione: fail-closed, vale per tutti
            return gate.MESSAGE
        if p["kind"] == "mock" and not self.s.allow_mock:
            return "mock providers not enabled"
        if self.s.data_mode == "real" and not p.get("real_data_allowed"):
            return "not authorised for real data"
        if (pname, model) not in self.overrides:      # gli adapter iniettati dai test non hanno esiti di test reali
            why = reg.why_not_routable(pname, model, stage, need, mock_ok=self.s.allow_mock, pinned=pinned)
            if why:
                return why
        elif need == "image" and not m.get("vision") and "image" not in m.get("modalities", []):
            return "modality 'image' not supported"
        if p.get("credential"):
            cred = self.secrets(p["credential"])
            if not cred and (pname, model) not in self.overrides:
                return "credential missing"
            if cred and gate.is_rejected(pname, cred):   # revocata o non valida: nessuna richiesta finché non viene sostituita
                return "credential rejected by the provider – replace it in Settings"
        gv = self._guard_verdict(pname, model)           # piano Free, saldo prepagato a zero, crediti e finestra: fail-closed (router9.py)
        if gv is not None and not gv["allowed"]:
            return gv["reason"] + (f" – retry in {int(gv['wait_s'])} s" if gv.get("wait_s") else "")
        if self._circuit.get(pname, 0) > self.clock():
            return "provider paused after errors"
        cd = self.cooldown(pname, model)
        if cd:
            return f"{cd['label'].lower()} – retry in {int(cd['seconds_left'])} s"
        return None

    def status(self) -> list[dict]:
        out = []
        reg = self.registry
        for pname, p in self.cfg["providers"].items():
            for model, m in p["models"].items():
                stage = (m["stages"] or [next(iter(m.get("tests") or {"notes": 0}))])[0]
                why = self.why_unusable(pname, model, stage) if m["stages"] else (
                    "turned off in Settings (the saved key is kept)" if not self.provider_enabled(pname) else (gate.MESSAGE if pname in GATED_PROVIDERS and not gate.is_open()
                                                                          else "not selected in any profile (add it to your own profile in Settings)"))
                out.append({"provider": pname, "model": model, "display": m.get("display", model), "stages": m["stages"],
                            "kind": p["kind"], "usable": why is None, "reason": why, "status": p.get("status", ""),
                            "tests": m.get("tests", {}), "limits": self.limits(pname, model), "free_tier": m.get("free_tier"),
                            "deprecated": m.get("status") == "deprecated", "trial": reg.is_trial(pname, model),
                            "modalities": m.get("modalities") or (["text", "image"] if m.get("vision") else ["text"])})
        return out

    STAGE_AGENT = {"stt": "audio", "notes": "writing", "vision": "vision", "quality": "quality"}

    def routing(self) -> dict:
        """Per ogni stadio e per ogni agente: la catena attiva con il motivo per cui ogni modello è o non è utilizzabile."""
        def row(p, m, stage, need, agent):
            return {"provider": p, "model": m, "display": self.cfg["providers"].get(p, {}).get("models", {}).get(m, {}).get("display", m),
                    "reason": self.why_unusable(p, m, stage, need, agent)}
        out, by_agent = {}, {}
        for stage, agent in self.STAGE_AGENT.items():
            need = {"stt": "audio", "vision": "image"}.get(stage)
            out[stage] = [row(p, m, stage, need, agent) for p, m in self.exec_chain(stage, agent)]
        for agent, (stage, need) in {"audio": ("stt", "audio"), "writing": ("notes", "text"), "vision": ("vision", "image"),
                                     "quality": ("quality", "text"), "correction": ("notes", "text"), "assistant": ("notes", "text")}.items():
            by_agent[agent] = {"enabled": self.agent_enabled(agent), "chain": [row(p, m, stage, need, agent) for p, m in self.exec_chain(stage, agent)]}
        by_agent["document"] = {"enabled": self.agent_enabled("document"), "chain": []}      # deterministic: no model, but it can be turned off
        reg = self.registry
        return {"profile": reg.profile, "profiles": reg.profiles(), "stages": out, "agents_chains": by_agent,
                "gates": {"gemini": gate.status(), **{p: g.snapshot(self.clock()) for p, g in self.guards.items()}},
                "quota": {p: m.snapshot() for p, m in self.metered.items()}}

    # ---------- costi ----------
    @staticmethod
    def _cost(stage: str, mcfg: dict, size: float, out_tokens: float = 0.0) -> dict[str, float]:
        c = mcfg.get("cost", {})
        cost = {"requests": 1.0}
        if stage == "stt" and "neurons_per_audio_min" in c:
            cost["neurons"] = size / 60.0 * c["neurons_per_audio_min"]
        elif "neurons_per_m_in" in c:
            cost["neurons"] = size / 1e6 * c["neurons_per_m_in"] + out_tokens / 1e6 * c.get("neurons_per_m_out", 0)
        return cost

    # ---------- limiti per modello ----------
    def _model_wait(self, pname: str, model: str, mcfg: dict, tokens: float) -> float:
        """0 se la chiamata rientra nell'80% di RPM/TPM/RPD del modello; altrimenti i secondi da aspettare."""
        lim = self.limits(pname, model)
        if not lim:
            return 0.0
        now = self.clock()
        rpd = lim.get("rpd")
        if rpd:
            row = self.db.one("SELECT requests FROM model_usage WHERE day=? AND provider=? AND model=?",
                              (day_of(pname, now), pname, model))
            if (row["requests"] if row else 0) + 1 > max(1, int(rpd * self.model_safety)):
                return usage_seconds_to_reset(pname, now)       # Gemini: il giorno finisce a mezzanotte del Pacifico
        with self._lock:
            win = self._window.setdefault((pname, model), deque())
            while win and now - win[0][0] >= 60:
                win.popleft()
            wait = 0.0
            rpm = lim.get("rpm")
            if rpm and len(win) + 1 > max(1, int(rpm * self.model_safety)):
                wait = max(wait, 60 - (now - win[0][0]))
            tpm = lim.get("tpm")
            if tpm and win and sum(w[1] for w in win) + tokens > tpm * self.model_safety:
                wait = max(wait, 60 - (now - win[0][0]))
            return wait

    def _model_spend(self, pname: str, model: str, tokens: float) -> list:
        """Prenota la richiesta nei contatori del modello PRIMA di inviarla (ogni tentativo conta, anche i ritentativi)."""
        now = self.clock()
        entry = [now, float(tokens), True]            # [ts, token, stimato?]: dopo la risposta si sostituisce con il valore misurato
        with self._lock:
            self._window.setdefault((pname, model), deque()).append(entry)
        self.db.execute("INSERT INTO model_usage(day,provider,model,requests,tokens) VALUES(?,?,?,1,?)"
                        " ON CONFLICT(day,provider,model) DO UPDATE SET requests=requests+1, tokens=tokens+excluded.tokens",
                        (day_of(pname, now), pname, model, int(tokens)))
        return entry

    def _model_settle(self, pname: str, model: str, entry: list, measured_tokens: int | None) -> None:
        """Il provider ha restituito i token veri: il contatore TPM usa quelli, non la stima."""
        if measured_tokens is None:
            return
        diff = measured_tokens - entry[1]
        with self._lock:
            entry[1], entry[2] = float(measured_tokens), False
        if diff:
            self.db.execute("UPDATE model_usage SET tokens=MAX(0,tokens+?) WHERE day=? AND provider=? AND model=?",
                            (int(diff), day_of(pname, entry[0]), pname, model))

    # ---------- adattatori ----------
    def _adapter(self, pname: str, model: str, timeout: float | None = None):
        if pname in GATED_PROVIDERS:
            gate.assert_gemini_allowed()          # secondo controllo, indipendente dal router (anche per adapter iniettati)
        if (pname, model) in self.overrides:
            return self.overrides[(pname, model)]
        p, m = self.cfg["providers"][pname], self.cfg["providers"][pname]["models"][model]
        cred = (lambda: self.secrets(p["credential"])) if p.get("credential") else None
        kind = m["adapter"]
        kw = {"timeout": timeout} if timeout else {}
        if kind == "openai_stt":
            return OpenAICompatStt(m["base_url"], model, cred, **kw)
        if kind == "cloudflare_stt":
            return CloudflareStt(cred, model, **kw)
        if kind == "cloudflare_chat":
            account = lambda: (self.secrets(p["credential"]) or ":").split(":", 1)[0]
            token = lambda: (self.secrets(p["credential"]) or ":").split(":", 1)[-1]
            base = lambda: f"https://api.cloudflare.com/client/v4/accounts/{account()}/ai/v1"
            adapter = OpenAICompatChat("", model, token, vision=m.get("vision", False), extra_body=m.get("request_extra"), **kw)
            adapter.base = None
            adapter._base_fn = base
            return _LazyBase(adapter)
        if kind == "openai_chat":              # provider OpenAI-compatibile con URL e chiave propri (BazaarLink, BlazeAPI, ...)
            base = m.get("base_url") or p.get("base_url")
            if not base:
                raise ProviderError("this model has no endpoint configured", retryable=False)
            adapter = OpenAICompatChat(base, model, cred, vision=m.get("vision", False), extra_body=m.get("request_extra"), **kw)
            adapter.json_ok = bool(m.get("json_mode", False))     # response_format solo se il modello lo supporta davvero (verificato)
            return adapter
        if kind == "gemini_chat":
            return GeminiChat(model, cred, json_ok=bool(m.get("json_mode", True)), **kw)
        if kind == "gemini_stt":
            return GeminiStt(model, cred, **kw)
        if kind == "mock_stt":
            return MockStt(os.environ.get("UA_MOCK_TEXT", ""))      # solo sviluppo: testo finto da "trascrivere"
        if kind == "mock_chat":
            return MockChat()
        raise KeyError(kind)

    # ---------- chiamata ----------
    def _run(self, stage: str, size: float, invoke: Callable, session_id: str | None, out_tokens: float = 800.0,
             need: str | None = None, timeout: float | None = None, ceiling: float | None = None,
             request_chars: int | None = None):
        retry_hints: list[float] = []
        last_error: Exception | None = None
        tried, skipped, gated, capped, oversized = False, [], [], [], []
        capped_last, capped_class = None, None
        quota_blocks, quota_reasons = 0, []
        cur = CURRENT_TASK.get() or {}
        agent = effective_agent(cur)
        ceiling = ceiling if ceiling is not None else self.cfg.get("stage_quota_ceiling", {}).get(stage)
        mine = self.registry
        if mine.is_custom and agent:                     # limiti per agente scelti dall'utente (Custom)
            c = mine.agent_setting(agent, "ceiling")
            ceiling = float(c) if isinstance(c, (int, float)) and 0 < c <= 1 else ceiling
            cap = mine.agent_setting(agent, "max_requests_day")
            if isinstance(cap, int) and cap > 0:
                start = day_start("cloudflare", self.clock())      # giorno UTC; i tentativi falliti contano
                used = self.db.one("SELECT COUNT(*) n FROM provider_calls WHERE agent=? AND is_mock=0 AND ts>=?", (agent, start))["n"]
                if used >= cap:
                    raise Deferred(min(MAX_QUOTA_DEFER_S, usage_seconds_to_reset("cloudflare", self.clock())),
                                   f"Waiting: the {agent} agent reached its daily request limit ({cap}) set in Settings", code="quota")
        for pname, model in self.exec_chain(stage, agent):
            guard = self.guards.get(pname)
            if guard is not None and self.provider_enabled(pname) and self.cfg["providers"].get(pname, {}).get("credential") \
                    and self.secrets(self.cfg["providers"][pname]["credential"]):
                guard.ensure_fresh()             # rilegge piano e saldo prepagato (nessuna inferenza) se lo stato è vecchio
            why = self.why_unusable(pname, model, stage, need, agent)
            if why:
                if why == gate.MESSAGE:          # cancello di fatturazione chiuso: non è un "fallback", è fuori gioco
                    gated.append(f"{pname}:{model}")
                else:
                    skipped.append(f"{pname}:{model} ({why})")
                    cd = self.cooldown(pname, model)
                    if cd:
                        retry_hints.append(cd["seconds_left"])
                    gv = self._guard_verdict(pname, model)
                    if gv is not None and not gv["allowed"] and gv.get("wait_s"):
                        retry_hints.append(gv["wait_s"])
                continue
            p, m = self.cfg["providers"][pname], self.cfg["providers"][pname]["models"][model]
            if cur.get("task_id"):          # limite di tentativi: uno stesso task non rimanda la richiesta allo stesso modello all'infinito
                marks = ",".join("?" * len(TASK_FAIL_CLASSES))
                nfail = self.db.one("SELECT COUNT(*) n FROM provider_calls WHERE task_id=? AND provider=? AND model=? AND ok=0"
                                    f" AND error_class IN ({marks})", (cur["task_id"], pname, model, *TASK_FAIL_CLASSES))["n"]
                if nfail >= MAX_FAILS_PER_MODEL_PER_TASK:
                    lastrow = self.db.one("SELECT error,error_class FROM provider_calls WHERE task_id=? AND provider=? AND model=? AND ok=0"
                                          " ORDER BY id DESC LIMIT 1", (cur["task_id"], pname, model))
                    capped.append(f"{pname}:{model}")
                    capped_last = capped_last or (lastrow["error"] if lastrow else None)
                    capped_class = capped_class or (lastrow["error_class"] if lastrow else None)
                    skipped.append(f"{pname}:{model} (already failed {nfail} times for this task)")
                    continue
            tpm_limit = self.limits(pname, model).get("tpm")
            if tpm_limit and (size if stage != "stt" else size * 32) > tpm_limit * self.model_safety:   # non entrerà mai nel limite al minuto
                oversized.append(f"{pname}:{model}")
                skipped.append(f"{pname}:{model} (request larger than the per-minute token limit)")
                continue
            meter = self.metered.get(pname)
            cost = self._cost(stage, m, size, out_tokens)
            if not meter:
                try:
                    self.quota.check(pname, cost, ceiling)
                except QuotaExceeded as exc:
                    retry_hints.append(min(exc.wait_s, MAX_QUOTA_DEFER_S))
                    skipped.append(f"{pname}:{model} (quota)")
                    quota_blocks += 1
                    continue
            tokens = size if stage != "stt" else size * 32        # stima: ~32 token/s di audio
            mwait = self._model_wait(pname, model, m, tokens)
            if mwait > 20:
                retry_hints.append(mwait)
                skipped.append(f"{pname}:{model} (limite del modello)")
                continue
            wait = max(self._rate_wait(pname, model, p), mwait)
            if wait > 90:
                retry_hints.append(wait)
                skipped.append(f"{pname}:{model} (frequenza)")
                continue
            resv = None
            if meter:       # prenotazione dei Neurons PRIMA di inviare: uso + prenotazioni + costo stimato sotto il limite
                amount, basis = meter.estimate(stage, m, size, out_tokens)
                cur["seq"] = cur.get("seq", 0) + 1       # numero della chiamata nel task: chiave di idempotenza
                try:
                    resv = meter.reserve(stage=stage, model=model, amount=amount, basis=basis, agent=agent,
                                         session_id=session_id, task_id=cur.get("task_id"), attempt=cur.get("attempt"),
                                         seq=cur.get("seq"), ceiling=ceiling)
                except QuotaBlocked as qb:
                    retry_hints.append(min(qb.wait_s, MAX_QUOTA_DEFER_S))
                    quota_reasons.append(qb.reason)
                    skipped.append(f"{pname}:{model} (quota)")
                    quota_blocks += 1
                    continue
                cost = {**cost, "neurons": amount}
            if wait > 0:
                self.sleep(wait)
            started = self.clock()
            try:
                adapter = self._adapter(pname, model, timeout)
            except gate.BillingGateClosed:
                if resv:
                    meter.release(resv)
                gated.append(f"{pname}:{model}")
                continue
            except BaseException:
                if resv:
                    meter.release(resv)         # nessuna richiesta è partita
                raise
            tried = True
            self._last_call[(pname, model)] = started
            self._reset_diagnostics(adapter)    # niente diagnostica residua di una chiamata precedente
            spent = self._model_spend(pname, model, tokens)
            fallback_from = skipped[0] if skipped else None
            if pname in self.guards:
                self.guards[pname].note_sent()   # contatore locale della finestra di 4 ore: conta ogni tentativo, anche se poi fallisce
            try:
                result = invoke(adapter)
            except ProviderError as exc:
                if resv:
                    self._settle_failure(meter, resv, adapter, exc)
                if isinstance(exc, gate.BillingGateClosed):
                    gated.append(f"{pname}:{model}")
                    continue
                self._guard_after(pname, model, adapter, exc)
                waits_for_quota = False
                if isinstance(exc, NetworkBlocked):
                    self._open_circuit(pname, 86400.0)
                    note = "rete bloccata"
                elif isinstance(exc, QuotaExhausted):
                    if meter:       # il registro è stato portato al 100%: il task aspetta la quota, non fallisce
                        quota_blocks += 1
                        quota_reasons.append("Waiting for provider quota: the provider reports today's allocation is used up")
                        waits_for_quota = True
                    else:
                        self._open_circuit(pname, exc.retry_after or 3600.0)
                    note = "quota esaurita"
                else:
                    note = error_code(exc)
                    if classify_error(exc) == "plan_required":
                        # 403 model_requires_upgrade (Router9 Free): il modello non è gratuito per questo account. Non è una credenziale
                        # rifiutata e non conta per il circuito del provider; il modello resta fermo 24 ore (la guardia lo ricorda).
                        until = self.clock() + 86400.0 * self.jitter()
                        self._cool[(pname, model)] = {"until": until, "label": "Not available on the Free plan (HTTP 403)", "streak": 1, "code": 403}
                        retry_hints.append(until - self.clock())
                    elif note in ("http_429", "http_503", "http_502", "http_504"):   # pausa del SOLO modello (con Retry-After), non del provider
                        retry_hints.append(self._cool_down(pname, model, int(note[-3:]), exc))
                    elif classify_error(exc) == "invalid_request":
                        # richiesta rifiutata (400/413/422...): è colpa della richiesta, non del provider né del modello, quindi
                        # nessuna pausa e nessun conteggio per il circuito del provider; la ripetizione dello stesso task è limitata
                        # da MAX_FAILS_PER_MODEL_PER_TASK. Solo 404 (modello inesistente o ritirato) mette in pausa quel modello.
                        if http_status_of(exc) == 404 or str(getattr(exc, "api_status", "")).upper() == "NOT_FOUND":
                            until = self.clock() + 3600.0 * self.jitter()
                            self._cool[(pname, model)] = {"until": until, "label": "Model not found (HTTP 404)", "streak": 1, "code": 404}
                            retry_hints.append(until - self.clock())
                    else:
                        streak = self._fail_streak[pname] = self._fail_streak.get(pname, 0) + 1
                        if streak >= 3:
                            self._open_circuit(pname, 300.0)
                        retry_hints.append(exc.retry_after or 30.0)
                    if (note == "http_401" or (note == "http_403" and classify_error(exc) == "auth")) and p.get("credential"):
                        gate.mark_rejected(pname, self.secrets(p["credential"]))   # non si ripete con la stessa credenziale
                eclass = classify_error(exc)
                self._record_health(pname, model, False, eclass)
                self._log(session_id, pname, model, stage, False, started, cost, adapter, exc, fallback_from, request_chars)
                if not waits_for_quota:
                    last_error = exc
                skipped.append(f"{pname}:{model} ({note})")
                continue
            except BaseException as exc:         # errore imprevisto dopo l'invio: il consumo non è certo, si conta la stima
                if resv:
                    self._settle_failure(meter, resv, adapter, exc, unexpected=True)
                raise
            self._fail_streak[pname] = 0
            self._cool.pop((pname, model), None)             # il modello ha risposto: finisce la pausa
            self._record_health(pname, model, True)
            self._guard_after(pname, model, adapter, None)
            last = getattr(adapter, "last", None) or {}
            u0 = last.get("usage") or {}
            real = u0.get("totalTokenCount") or ((u0.get("prompt_tokens") or u0.get("promptTokenCount") or 0)
                                                  + (u0.get("completion_tokens") or u0.get("candidatesTokenCount") or 0))
            self._model_settle(pname, model, spent, int(real) if real else None)   # TPM: token veri al posto della stima
            reported = (last.get("usage") or {}).get("neurons")
            if meter:
                u = last.get("usage") or {}
                rec = meter.commit(resv, measured=reported, mcfg=m,
                                   tokens=(float(u.get("prompt_tokens") or 0), float(u.get("completion_tokens") or 0)))
                cost = {**cost, "neurons": rec["amount"], "neurons_source": rec["source"]}
            else:
                if "neurons" in cost and isinstance(reported, (int, float)):
                    cost = {**cost, "neurons": float(reported)}      # consumo reale restituito dal provider
                self.quota.spend(pname, cost)
            self._log(session_id, pname, model, stage, True, started, cost, adapter, None, fallback_from, request_chars)
            if fallback_from and session_id:
                self.db.event(session_id, "info", f"{stage}: used {pname}:{model}; skipped {', '.join(skipped)}")
            return result, pname, model, bool(getattr(adapter, "is_mock", False))
        if tried and last_error:
            raise last_error
        if oversized and not (quota_blocks or retry_hints):
            raise ProviderError("The request is larger than the per-minute token limit of every model that could take it: "
                                + ", ".join(oversized), retryable=False, error_class="invalid_request")
        if capped and not (quota_blocks or retry_hints):      # tetto di tentativi per task raggiunto su ogni modello utilizzabile
            raise ProviderError(f"Every usable model already failed {MAX_FAILS_PER_MODEL_PER_TASK} times for this task: "
                                + ", ".join(capped) + (f". Last error: {capped_last}" if capped_last else ""),
                                retryable=True, error_class=capped_class or "provider_unavailable")
        if quota_blocks:
            reason = quota_reasons[0] if quota_reasons else "Waiting for provider quota: " + "; ".join(skipped)
            raise Deferred(min(retry_hints) if retry_hints else MAX_QUOTA_DEFER_S, reason, code="quota")
        detail = skipped or [f"{g} ({gate.MESSAGE})" for g in gated]
        raise Deferred(min(retry_hints) if retry_hints else 300.0,
                       f"nessun provider utilizzabile per '{stage}'" + (f": {'; '.join(detail)}" if detail else ""),
                       code="provider")

    @staticmethod
    def _reset_diagnostics(adapter) -> None:
        for target in (adapter, getattr(adapter, "a", None)):
            if target is not None and hasattr(target, "last"):
                try:
                    target.last = {}
                    return
                except AttributeError:
                    continue

    @staticmethod
    def _settle_failure(meter: NeuronQuota, resv, adapter, exc: BaseException, unexpected: bool = False) -> None:
        """Classifica una chiamata fallita per il registro dei Neurons (vedi neurons.NeuronQuota.fail)."""
        last = getattr(adapter, "last", None) or {}
        usage = last.get("usage") or {}
        measured = usage.get("neurons") if isinstance(usage.get("neurons"), (int, float)) else None
        http = last.get("http")
        if isinstance(exc, QuotaExhausted):
            kind = "exhausted"
        elif isinstance(exc, (NetworkBlocked, gate.BillingGateClosed)):
            kind = "rejected"                     # la richiesta non ha mai raggiunto il provider
        elif unexpected:
            kind = "unconfirmed"
        elif http is not None and 400 <= http < 500:
            kind = "rejected"                     # rifiutata (429, 400, 401...): non eseguita
        elif not last:
            kind = "rejected"                     # fallita prima dell'invio (credenziale o file mancante)
        else:
            kind = "unconfirmed"                  # rete interrotta, timeout, 5xx, risposta inutilizzabile: forse consumata
        meter.fail(resv, kind, measured)

    def _rate_wait(self, pname: str, model: str, p: dict) -> float:
        gap = p.get("rate", {}).get("min_interval_s", 0)
        last = self._last_call.get((pname, model))
        return max(0.0, gap - (self.clock() - last)) if last and gap else 0.0

    def _open_circuit(self, pname: str, seconds: float) -> None:
        self._circuit[pname] = self.clock() + seconds

    def _log(self, session_id, pname, model, stage, ok, started, cost, adapter, exc, fallback_from=None, request_chars=None) -> None:
        diag = getattr(adapter, "last", None) or {}
        usage = diag.get("usage") or {}
        cur = CURRENT_TASK.get() or {}
        tin = usage.get("prompt_tokens") if usage.get("prompt_tokens") is not None else usage.get("promptTokenCount")
        tout = usage.get("completion_tokens") if usage.get("completion_tokens") is not None else usage.get("candidatesTokenCount")
        if usage.get("thoughtsTokenCount"):        # Google: i token di ragionamento sono fatturati ma stanno fuori da candidatesTokenCount
            tout = int(tout or 0) + int(usage["thoughtsTokenCount"])
        measured = tin is not None or tout is not None            # token restituiti dal provider; altrimenti MAI inventati
        total = usage.get("totalTokenCount") or ((tin or 0) + (tout or 0) if measured else None)
        http = diag.get("http") if isinstance(diag.get("http"), int) else None
        with self.db.tx() as conn:
            sid, tid = self.db.known_refs(conn, session_id, cur.get("task_id"))
            rid = conn.execute("INSERT INTO provider_calls(ts,session_id,provider,model,stage,ok,seconds,cost_json,is_mock,error,"
                         "task_id,agent,error_code,in_tokens,out_tokens,fallback_from,attempt,seq,http_status,usage_source,"
                         "total_tokens,retry_after,error_class,request_chars) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (started, sid, pname, model, stage, int(ok), self.clock() - started,
                          json.dumps({**cost, "diag": {k: v for k, v in diag.items() if k in ("http", "seconds", "usage", "finish")}},
                                     default=str),
                          int(bool(getattr(adapter, "is_mock", False))), redact(str(exc)) if exc else None,
                          tid, effective_agent(cur), error_code(exc) if exc else None, tin, tout, fallback_from,
                          cur.get("attempt"), cur.get("seq"), http, "measured" if measured else "none", total,
                          getattr(exc, "retry_after", None) if exc else None, classify_error(exc) if exc else None, request_chars))
            self._tl.last_call_id = rid.lastrowid
        if cur.get("task_id") and ok:
            self.db.execute("UPDATE tasks SET model=?, usage_json=? WHERE id=?",
                            (f"{pname}:{model}", json.dumps({k: v for k, v in cost.items() if k != "diag"}),
                             cur["task_id"]))

    # ---------- API per gli agenti ----------
    @staticmethod
    def _acting(agent: str | None, fn):
        if not agent:
            return fn()
        token = ACTING_AGENT.set(agent)
        try:
            return fn()
        finally:
            ACTING_AGENT.reset(token)

    def transcribe(self, wav_path: str, *, duration_s: float, start_s: float, language: str, prompt: str | None,
                   session_id: str | None, timeout: float | None = None, agent: str | None = None):
        return self._acting(agent, lambda: self._run(
            "stt", duration_s, lambda a: a.transcribe(wav_path, language=language, prompt=prompt, start_s=start_s,
                                                       duration_s=duration_s),
            session_id, need="audio", timeout=timeout))

    def chat(self, stage: str, messages: list[dict], *, session_id: str | None, json_mode: bool = True,
             images: list[bytes] | None = None, max_tokens: int = 3000, timeout: float | None = None,
             ceiling: float | None = None, agent: str | None = None):
        """agent: l'agente per conto del quale si chiama il modello (vedi ACTING_AGENT); senza, vale quello del task in corso."""
        chars = sum(len(m["content"]) for m in messages)
        size = chars / 4.0 + 1500 * len(images or [])
        return self._acting(agent, lambda: self._run(
            stage, size, lambda a: a.chat(messages, json_mode=json_mode, max_tokens=max_tokens, images=images), session_id,
            out_tokens=max_tokens, need="image" if images else "text", timeout=timeout, ceiling=ceiling, request_chars=chars))

    def mark_invalid_output(self, message: str) -> None:
        """La chiamata è arrivata (HTTP riuscito) ma il contenuto non rispetta il contratto: non è una chiamata riuscita.
        Si corregge l'ultima riga scritta da questo thread (ok=0, error_class='invalid_output'); i token restano contati."""
        rid = getattr(self._tl, "last_call_id", None)
        if rid:
            self.db.execute("UPDATE provider_calls SET ok=0, error_class='invalid_output', error=? WHERE id=? AND ok=1",
                            ((redact(message) or "")[:300], rid))
            self._tl.last_call_id = None


class _LazyBase:
    """Cloudflare chat: l'URL contiene l'ID account, che si legge dal Credential Manager solo al momento della chiamata."""

    def __init__(self, adapter: OpenAICompatChat):
        self.a = adapter
        self.supports_vision = adapter.supports_vision
        self.is_mock = False

    def chat(self, *args, **kw):
        self.a.base = self.a._base_fn()
        return self.a.chat(*args, **kw)

    @property
    def last(self) -> dict:
        return getattr(self.a, "last", {})
