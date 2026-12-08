"""Registro degli agenti e dei modelli, e router deterministico.

- AGENTS: ogni agente ha una responsabilità stretta, schema di ingresso/uscita, capacità richiesta, timeout, politica
  di retry, budget di quota (frazione massima della quota giornaliera del provider) e concorrenza massima.
- ModelRegistry: legge config/app_providers.json (modelli con ID verificati, modalità, limiti, esito dei test reali per
  stadio) e i profili di instradamento. Il router sceglie SOLO modelli con esito "passed" per quello stadio, che
  supportano la modalità richiesta, di provider abilitati; l'ordine è quello del profilo (nessuna scelta implicita).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .profiles import is_user_key


@dataclass(frozen=True)
class AgentSpec:
    id: str
    task_kind: str               # tipo di task in coda
    stage: str | None            # stadio del router (None = deterministico, nessun modello)
    responsibility: str
    input_schema: str
    output_schema: str
    capability: str              # modalità richiesta al modello: audio | image | text | none
    timeout_s: float
    max_attempts: int
    backoff_base_s: float = 5.0
    backoff_max_s: float = 300.0
    quota_ceiling: float | None = None   # frazione della quota giornaliera del provider usabile da questo agente
    concurrency: int = 1
    deterministic: bool = False


AGENTS: dict[str, AgentSpec] = {a.id: a for a in [
    AgentSpec("audio", "stt", "stt", "Transcribe one audio chunk with timestamps; declare gaps. Never writes notes.",
              "audio_chunks row (session, idx, start/end, wav path)", "contracts.AudioResult", "audio",
              timeout_s=180, max_attempts=5, concurrency=2),
    AgentSpec("vision", "vision", "vision", "Analyse one photo/slide image: text, formulas, diagram, uncertainty.",
              "images row (session, at_s, path)", "contracts.VisualEvidence", "image",
              timeout_s=150, max_attempts=4, quota_ceiling=0.8),
    AgentSpec("document", "document", None, "Extract text of imported PDF/PPTX deterministically with page/slide refs; "
              "images are delegated to the Vision model.", "materials row", "contracts.DocumentEvidence", "none",
              timeout_s=120, max_attempts=3, deterministic=True),
    AgentSpec("writing", "notes", "notes", "Incrementally update structured English notes from transcript, images and "
              "materials; never invent.", "ContextManager.build()", "contracts.NotesPatch", "text",
              timeout_s=300, max_attempts=5, quota_ceiling=0.9),
    AgentSpec("correction", "correction", "notes", "Targeted fix of ONE block flagged by the Quality Agent, only if the "
              "sources support it.", "quality_findings row + block + evidence", "contracts.CorrectionPatch", "text",
              timeout_s=240, max_attempts=3, quota_ceiling=0.75),
    AgentSpec("quality", "quality", "quality", "Review recent note blocks against sources; report findings and suggested "
              "corrections. Never edits notes.", "notes blocks + transcript", "contracts.QualityReport", "text",
              timeout_s=240, max_attempts=3, quota_ceiling=0.6),
    AgentSpec("assistant", "chat", "notes", "Answer a student's question about the current lesson from the notes, transcript and "
              "analysed photos. Never writes notes.", "chat_messages row + lesson context", "plain text answer", "text",
              timeout_s=150, max_attempts=4, quota_ceiling=0.5),
    AgentSpec("finalizer", "finalize", None, "After STOP: wait for audio/vision, final writing rounds, export, then "
              "start the final review.", "session", "session state", "none", timeout_s=60, max_attempts=200,
              backoff_base_s=2.0, backoff_max_s=30.0, deterministic=True),
    AgentSpec("completer", "complete", None, "Close the session after the final review and corrections (or when review "
              "cannot run), re-export notes.", "session", "session state", "none", timeout_s=60, max_attempts=200,
              backoff_base_s=5.0, backoff_max_s=60.0, deterministic=True),
]}
AGENT_BY_KIND = {a.task_kind: a for a in AGENTS.values()}
# Il Context Manager e il Note Applier (NoteStore) sono componenti deterministici, non task: vedi agents.py e notes.py.


@dataclass
class ModelInfo:
    provider: str
    id: str
    display: str
    stages: list[str]
    modalities: list[str]
    tests: dict[str, str]                 # stadio -> passed | failed | untested
    limits: dict = field(default_factory=dict)
    free_tier: str = "unknown"
    status: str = "active"                # active | deprecated
    scores: dict = field(default_factory=dict)
    notes: str = ""


CUSTOM = "custom"      # slot storico del profilo dell'utente (preferenza `custom_routing`); gli altri sono "user:<id>" (vedi profiles.py)


class ModelRegistry:
    def __init__(self, cfg: dict, profile: str | None = None, custom: dict | None = None, users=None):
        """`custom` = dati del profilo dell'utente ATTIVO (se il profilo attivo è uno dei suoi); `users` = funzione che dà l'elenco dei
        profili dell'utente, letta solo quando serve l'elenco (il registro si ricostruisce a ogni richiesta)."""
        self.cfg = cfg
        self.custom = custom if isinstance(custom, dict) else None
        self._users = users
        ok = profile in cfg.get("profiles", {}) or (is_user_key(profile) and self.custom is not None)
        self.profile = profile if ok else cfg.get("default_profile")

    @property
    def is_custom(self) -> bool:
        """Il profilo attivo è uno di quelli dell'utente (qualunque, non solo lo slot storico)."""
        return is_user_key(self.profile) and self.custom is not None

    # ---------- modelli ----------
    def model(self, provider: str, model: str) -> ModelInfo | None:
        p = self.cfg["providers"].get(provider)
        m = p["models"].get(model) if p else None
        if not m:
            return None
        return ModelInfo(provider, model, m.get("display", model), m.get("stages", []),
                         m.get("modalities", ["text"] + (["image"] if m.get("vision") else [])),
                         m.get("tests", {}), m.get("limits", {}), m.get("free_tier", "unknown"),
                         m.get("status", "active"), m.get("scores", {}), m.get("notes", ""))

    def all_models(self) -> list[ModelInfo]:
        return [self.model(p, m) for p, pc in self.cfg["providers"].items() for m in pc["models"]]

    # ---------- profili ----------
    def profiles(self) -> dict:
        """Profili predefiniti (kind 'preset') e profili dell'utente (kind 'user'). Un profilo dell'utente non ancora salvato non compare."""
        out = {k: {"label": v.get("label", k), "description": v.get("description", ""), "kind": "preset"}
               for k, v in self.cfg.get("profiles", {}).items()}
        for u in (self._users() if self._users else []):
            base = self.cfg.get("profiles", {}).get(u.get("base") or "", {}).get("label") or "a ready-made profile"
            out[u["key"]] = {"label": u["name"], "kind": "user",
                             "description": f"Your own choice of agents, models and orchestrator settings, based on {base}."}
        return out

    def base_profile(self) -> dict:
        """Profilo predefinito da cui si leggono le catene: quello attivo, oppure la base del profilo dell'utente."""
        key = self.profile or ""
        if is_user_key(key):
            key = (self.custom or {}).get("base") or self.cfg.get("default_profile") or ""
        return self.cfg.get("profiles", {}).get(key, {})

    def chain(self, stage: str, agent: str | None = None) -> list[tuple[str, str]]:
        """Ordine di prova dei modelli. Precedenza: scelta dell'utente (Custom, per agente) > catena per agente del profilo >
        catena per stadio del profilo > catena per stadio predefinita. Nessuna sostituzione silenziosa."""
        if self.is_custom and agent:
            mine = ((self.custom or {}).get("agents") or {}).get(agent) or {}
            if isinstance(mine.get("chain"), list):
                return [tuple(x.split(":", 1)) for x in mine["chain"] if isinstance(x, str) and ":" in x]
        prof = self.base_profile()
        items = (prof.get("agent_chains") or {}).get(agent) if agent else None
        if items is None:
            items = (prof.get("chains") or {}).get(stage)
        if items is None:
            items = self.cfg.get("stage_chains", {}).get(stage, [])
        return [tuple(x.split(":", 1)) for x in items]

    def trial_keys(self) -> set[str]:
        """Modelli che il profilo usa come predefiniti PUR NON avendo ancora un test reale 'passed' ("in valutazione"). Il profilo
        li dichiara uno per uno (`trial_models`): il router non ammette mai un modello non valutato in altro modo, e il registro
        non li segna mai 'passed' finché il test reale non c'è."""
        return {x for x in (self.base_profile().get("trial_models") or []) if isinstance(x, str)}

    def is_trial(self, provider: str, model: str) -> bool:
        return f"{provider}:{model}" in self.trial_keys()

    def per_agent_chain(self, agent: str | None) -> bool:
        """La catena di questo agente è scelta per agente (Custom o agent_chains del profilo), non per stadio."""
        if not agent:
            return False
        if self.is_custom and isinstance((((self.custom or {}).get("agents") or {}).get(agent) or {}).get("chain"), list):
            return True
        return agent in (self.base_profile().get("agent_chains") or {})

    def agent_enabled(self, agent: str) -> bool:
        if not self.is_custom:
            return True
        mine = ((self.custom or {}).get("agents") or {}).get(agent) or {}
        return bool(mine.get("enabled", True))

    def agent_setting(self, agent: str, key: str):
        return (((self.custom or {}).get("agents") or {}).get(agent) or {}).get(key) if self.is_custom else None

    # ---------- regole del router ----------
    def why_not_routable(self, provider: str, model: str, stage: str, need: str | None, *, mock_ok: bool,
                         pinned: bool = False) -> str | None:
        """pinned=True: il modello è stato scelto dall'utente (Custom). Può essere 'non valutato' per questo compito (con
        avviso in Settings) ma non 'bocciato', deprecato, senza livello gratuito verificato o senza la modalità richiesta."""
        info = self.model(provider, model)
        if info is None or (stage not in info.stages and not pinned):
            return "not on the allowlist"
        pc = self.cfg["providers"][provider]
        if pc.get("kind") == "mock":
            return None if mock_ok else "mock providers not enabled"
        if info.status == "deprecated":
            return "model deprecated"
        # "account": gratuito solo per i piani Free del provider (Router9). Qui passa; la guardia del provider (router9.py) decide per
        # l'account reale: piano Free, saldo prepagato zero e accesso al modello confermato da una richiesta vera.
        if info.free_tier not in ("yes", "free", "account"):
            return "free tier not verified"
        test = info.tests.get(stage, "untested")
        if test != "passed" and not ((pinned or self.is_trial(provider, model)) and test == "untested"):
            return f"real test '{stage}': {test}"           # 'bocciato' non passa mai; 'non valutato' solo se scelto dall'utente o in prova
        if need and need not in info.modalities:
            return f"modality '{need}' not supported"
        return None
