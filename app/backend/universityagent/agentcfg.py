"""Configurazione scelta dall'utente: quali agenti sono attivi, quale modello usa ciascuno e in che ordine si ripiega.

Regole (le stesse del router, ma qui con messaggi per l'utente):
- Il profilo 'custom' sta nelle preferenze locali (`custom_routing`); i profili predefiniti (best, recommended, cloudflare_only)
  stanno in config/app_providers.json e non si modificano mai. Si parte da uno di essi e si salva come Custom.
- Si offrono solo modelli che supportano la modalità dell'agente (audio / immagine / testo), non deprecati e non "bocciati"
  nel test reale per quel compito. "Non valutato" è ammesso con un avviso; "bocciato" no.
- Nessuna sostituzione silenziosa: la catena eseguita è esattamente quella salvata (più il provider finto SOLO con UA_ALLOW_MOCK=1).
- Orchestrator, Context Manager e Note Applier sono componenti di sistema: non si spengono. Audio e Writing sono necessari per
  produrre appunti: si può scegliere il modello, non spegnerli.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from . import profiles
from .providers import gate
from .registry import AGENTS, ModelRegistry
from .taskqueue import PRIORITY

MAX_CHAIN = 4
SYSTEM_COMPONENTS = [
    {"id": "orchestrator", "label": "Orchestrator", "reason": "Required. It creates every task, decides what runs next and keeps recording independent of any provider."},
    {"id": "context", "label": "Context Manager", "reason": "Required. It builds the text every model reads. Deterministic code, no AI model."},
    {"id": "applier", "label": "Note Applier", "reason": "Required. It is the only component that writes notes: it checks versions and sources before changing anything."},
]


@dataclass(frozen=True)
class AgentUi:
    id: str
    label: str
    stage: str | None          # stadio del router (None = nessun modello)
    need: str | None           # modalità richiesta al modello
    required: bool
    why_required: str = ""
    effect_off: str = ""       # che cosa succede se si spegne


AGENT_UI: list[AgentUi] = [
    AgentUi("audio", "Audio", "stt", "audio", True, "Without transcription there is nothing to write notes from. You can change its model, not turn it off."),
    AgentUi("writing", "Writing", "notes", "text", True, "It is the only agent that writes notes. You can change its model, not turn it off."),
    AgentUi("vision", "Vision", "vision", "image", False, effect_off="Photos are stored on this computer but not read automatically."),
    AgentUi("quality", "Quality", "quality", "text", False, effect_off="Automatic review of the notes is skipped, and so are the corrections that follow from it."),
    AgentUi("correction", "Correction", "notes", "text", False, effect_off="The Quality agent still reports problems, but no correction is proposed automatically."),
    AgentUi("assistant", "Assistant", "notes", "text", False, effect_off="The chat in the lesson will not answer."),
    AgentUi("document", "Document", None, None, False, effect_off="Imported images are stored but not interpreted. Text of PDF and PowerPoint files is still extracted."),
]
UI_BY_ID = {a.id: a for a in AGENT_UI}


def _availability_ratio(info) -> tuple[float | None, str]:
    text = str((info.scores or {}).get("availability") or "")
    m = re.match(r"\s*(\d+)\s*/\s*(\d+)", text)
    return (int(m.group(1)) / int(m.group(2)) if m and int(m.group(2)) else None), text


def benchmark_state(info, stage: str | None, trial: bool = False) -> dict:
    """Stato del test reale per questo compito (dal benchmark del 2026-12-02), senza ammorbidire: non provato resta non provato.
    trial=True: il profilo Best usa il modello come predefinito pur senza test reale ("in valutazione"); non diventa mai 'passed'."""
    ratio, text = _availability_ratio(info)
    unstable = ratio is not None and ratio < 0.5
    if info.status == "deprecated":
        state, label = "deprecated", "Deprecated"
    else:
        test = info.tests.get(stage or "", "untested")
        if test == "passed":
            state, label = "passed", "Passed"
        elif test == "failed":
            state, label = "failed", "Failed the real test for this task"
        elif trial:
            state, label = "trial", "Default under evaluation (not benchmarked yet)"
        elif any(v == "passed" for v in info.tests.values()):
            state, label = "partial", "Partially evaluated (not tested for this task)"
        else:
            state, label = "not_evaluated", "Not evaluated"
    secs = ((info.scores or {}).get(stage or "") or {}).get("seconds") if stage else None
    return {"state": state, "label": label, "unstable": unstable, "availability": text, "latency_s": secs}


def model_options(gw, agent_id: str) -> list[dict]:
    """Modelli che l'utente può scegliere per questo agente, con tutto ciò che serve a decidere."""
    ui = UI_BY_ID[agent_id]
    if ui.stage is None or ui.need is None:
        return []
    reg = ModelRegistry(gw.cfg, "best")
    out = []
    for pname, pc in gw.cfg["providers"].items():
        if pc.get("kind") != "real":
            continue
        for mid in pc["models"]:
            info = reg.model(pname, mid)
            if info is None or ui.need not in info.modalities:
                continue
            bench = benchmark_state(info, ui.stage, reg.is_trial(pname, mid) and ui.stage in info.stages)
            reason = gw.why_unusable(pname, mid, ui.stage, ui.need, agent_id, pin=True)
            blocked = {"failed": "It failed the real test for this task.", "deprecated": "This model is deprecated."}.get(bench["state"])
            if blocked is None and info.free_tier not in ("yes", "account"):
                blocked = "Not verified as free: paid models are never used."
            out.append({"provider": pname, "model": mid, "key": f"{pname}:{mid}", "display": info.display,
                        "free_tier": info.free_tier in ("yes", "account"), "free_tier_basis": "account" if info.free_tier == "account" else "verified",
                        "limits": gw.limits(pname, mid), "benchmark": bench,
                        "notes": info.notes, "selectable": blocked is None, "blocked_reason": blocked,
                        "usable_now": reason is None, "unavailable_reason": reason})
    order = {"passed": 0, "trial": 1, "partial": 2, "not_evaluated": 3, "failed": 4, "deprecated": 5}
    out.sort(key=lambda o: (order[o["benchmark"]["state"]], o["provider"], o["display"]))
    return out


def preset_agents(gw, key: str) -> dict:
    """Catene e interruttori di un profilo (predefinito o dell'utente), per partire da lì quando se ne crea o modifica uno."""
    custom = profiles.get(gw.prefs, key) if gw.prefs is not None and profiles.is_user_key(key) else None
    reg = ModelRegistry(gw.cfg, key, custom)
    out = {}
    for ui in AGENT_UI:
        chain = [f"{p}:{m}" for p, m in reg.chain(ui.stage, ui.id)] if ui.stage else []
        item = {"enabled": reg.agent_enabled(ui.id), "chain": [c for c in chain if not c.startswith("mock:")]}
        for k in ("ceiling", "max_requests_day"):
            v = reg.agent_setting(ui.id, k)
            if v is not None:
                item[k] = v
        out[ui.id] = item
    return out


def user_profiles(gw) -> list[dict]:
    """Profili dell'utente con tutto ciò che serve per mostrarli e partire da essi."""
    if gw.prefs is None:
        return []
    out = []
    for p in profiles.listing(gw.prefs):
        eff = profiles.effective(gw.s, p["orchestrator"])
        out.append({**p, "orchestrator_effective": eff, "agents_off": [ui.label for ui in AGENT_UI
                                                                        if not (((profiles.get(gw.prefs, p["key"]) or {}).get("agents") or {}).get(ui.id) or {}).get("enabled", True)]})
    return out


def orchestrator_info(gw) -> dict:
    """Impostazioni dell'orchestratore: elenco con limiti e predefiniti, valori scelti dal profilo attivo e valori in uso."""
    reg = gw.registry
    mine = (reg.custom or {}).get("orchestrator") if reg.is_custom else {}
    return {"knobs": profiles.knobs(gw.s), "values": mine or {}, "effective": gw.orchestrator_options(),
            "note": "The orchestrator has no AI model on purpose: it is plain code that creates and orders the tasks. These settings change how it works."}


def current_agents(gw) -> list[dict]:
    from .usage import agent_stats
    reg = gw.registry
    stats = agent_stats(gw)
    agents = []
    for ui in AGENT_UI:
        spec = AGENTS.get(ui.id)
        chain = []
        if ui.stage:
            for p, m in gw.chain(ui.stage, ui.id):
                if p == "mock":
                    continue
                info = reg.model(p, m)
                chain.append({"key": f"{p}:{m}", "provider": p, "model": m, "display": info.display if info else m,
                              "trial": reg.is_trial(p, m), "reason": gw.why_unusable(p, m, ui.stage, ui.need, ui.id)})
        agents.append({
            "id": ui.id, "label": ui.label, "stage": ui.stage, "need": ui.need, "required": ui.required, "why_required": ui.why_required,
            "effect_off": ui.effect_off, "enabled": gw.agent_enabled(ui.id), "chain": chain,
            "responsibility": spec.responsibility if spec else "", "task": spec.task_kind if spec else None,
            "priority": PRIORITY.get(spec.task_kind) if spec else None,
            "ceiling": reg.agent_setting(ui.id, "ceiling"), "max_requests_day": reg.agent_setting(ui.id, "max_requests_day"),
            "default_ceiling": spec.quota_ceiling if spec else None, "deterministic": bool(spec and spec.deterministic),
            "stats": stats.get(ui.id), "models": model_options(gw, ui.id)})
    return agents


# ------------------------------------------------------------------ validazione e applicazione
def normalize(body: dict) -> dict:
    out = {}
    for aid, v in (body or {}).items():
        if not isinstance(v, dict):
            continue
        item: dict = {"enabled": bool(v.get("enabled", True))}
        if "chain" in v:
            item["chain"] = [str(x) for x in (v.get("chain") or [])]
        for k in ("ceiling", "max_requests_day"):
            if v.get(k) is not None:
                item[k] = v[k]
        out[aid] = item
    return out


def validate(gw, agents: dict, orchestrator: dict | None = None) -> dict:
    """{errors: [...], warnings: [...], effects: [...]}. Errori = non si può salvare. Avvisi = si salva solo dopo conferma.
    `orchestrator` = impostazioni dell'orchestratore del profilo (opzionali: ciò che manca vale il predefinito)."""
    errors, warnings, effects = [], [], []
    mine = profiles.clean_orchestrator(orchestrator)
    if orchestrator and not isinstance(orchestrator, dict):
        errors.append("The orchestrator settings are not valid.")
    else:                                                  # il controllo guarda anche le voci sconosciute, che `clean_orchestrator` scarterebbe
        errors += profiles.orchestrator_errors({k: v for k, v in (orchestrator or {}).items() if v is not None})
    if not errors:
        warnings += profiles.orchestrator_warnings(
            profiles.effective(gw.s, mine), quality_on=(agents.get("quality") or {}).get("enabled", True),
            correction_on=(agents.get("correction") or {}).get("enabled", True))
    reg = ModelRegistry(gw.cfg, "best")
    for aid, v in agents.items():
        ui = UI_BY_ID.get(aid)
        if ui is None:
            errors.append(f"Unknown agent '{aid}'.")
            continue
        if ui.required and not v.get("enabled", True):
            errors.append(f"{ui.label} is required: {ui.why_required}")
        if not v.get("enabled", True):
            effects.append(f"{ui.label} off: {ui.effect_off}")
            continue
        for key, lo, hi in (("ceiling", 0.05, 1.0), ("max_requests_day", 1, 100000)):
            x = v.get(key)
            if x is not None and not (isinstance(x, (int, float)) and not isinstance(x, bool) and lo <= x <= hi):
                errors.append(f"{ui.label}: '{key}' must be a number between {lo} and {hi}.")
        if "max_requests_day" in v and v["max_requests_day"] is not None and not float(v["max_requests_day"]).is_integer():
            errors.append(f"{ui.label}: the daily request limit must be a whole number.")
        if ui.stage is None:
            continue
        chain = v.get("chain")
        if not chain:
            errors.append(f"{ui.label} needs at least one model.")
            continue
        if len(chain) > MAX_CHAIN:
            errors.append(f"{ui.label}: at most {MAX_CHAIN} models in the fallback order.")
        if len(set(chain)) != len(chain):
            errors.append(f"{ui.label}: the same model appears twice.")
        usable, errors_before = 0, len(errors)
        for pos, key in enumerate(chain):
            provider, _, mid = key.partition(":")
            info = reg.model(provider, mid) if mid else None
            pc = gw.cfg["providers"].get(provider, {})
            if info is None or pc.get("kind") != "real":
                errors.append(f"{ui.label}: '{key}' is not a model this app can use.")
                continue
            if ui.need not in info.modalities:
                errors.append(f"{ui.label} needs a model that accepts {ui.need} input; {info.display} does not.")
                continue
            bench = benchmark_state(info, ui.stage, reg.is_trial(provider, mid) and ui.stage in info.stages)
            if bench["state"] in ("failed", "deprecated"):
                errors.append(f"{ui.label}: {info.display} cannot be used ({bench['label'].lower()}).")
                continue
            if info.free_tier not in ("yes", "account"):
                errors.append(f"{ui.label}: {info.display} is not verified as free. Paid models are never used.")
                continue
            role = "primary" if pos == 0 else "backup"
            if info.free_tier == "account" and provider == "blazeapi":
                warnings.append(f"{ui.label}: {info.display} is free only while BlazeAPI lists it as free at a price of zero and available. Before every request the app "
                                f"reads BlazeAPI's model list and your usage ({role}); with a price above zero, a billing alert, a route that is down or the daily free "
                                "tokens nearly used up, nothing is sent. The app never tops up a balance.")
            elif info.free_tier == "account":
                warnings.append(f"{ui.label}: {info.display} is free only on a Free {provider} account. The app sends nothing until it has read your plan and "
                                f"prepaid balance and you have run the access test in Settings ({role}); with a paid plan or a prepaid balance it stays blocked.")
            if bench["state"] == "trial":
                warnings.append(f"{ui.label}: {info.display} is the default under evaluation: it has not been benchmarked for this task yet ({role}).")
            elif bench["state"] in ("not_evaluated", "partial"):
                warnings.append(f"{ui.label}: {info.display} was not tested for this task, so its quality is unknown ({role}).")
            if bench["unstable"]:
                warnings.append(f"{ui.label}: {info.display} was often unavailable in the benchmark ({bench['availability']}). "
                                "The app pauses it after an error and moves to the next model; it does not retry it in a loop.")
            lim = gw.limits(provider, mid)
            if pos == 0 and lim.get("rpd") and lim["rpd"] <= 25:
                warnings.append(f"{ui.label}: {info.display} allows only {lim['rpd']} requests per day. As primary it stops for the rest of the day when they run out.")
            if lim.get("tpm") and lim["tpm"] <= 16000 and ui.id in ("writing", "quality", "correction"):
                warnings.append(f"{ui.label}: {info.display} allows only {lim['tpm']:,} tokens per minute, which is small for long notes.")
            if gw.why_unusable(provider, mid, ui.stage, ui.need, ui.id, pin=True) is None:
                usable += 1
        if len(chain) == 1:
            warnings.append(f"{ui.label} has no backup model: if it is unavailable, its tasks wait.")
        if usable == 0 and len(errors) == errors_before:
            why = "; ".join(f"{k.split(':', 1)[-1]}: {gw.why_unusable(*k.split(':', 1), ui.stage, ui.need, ui.id, pin=True)}" for k in chain)
            warnings.append(f"{ui.label} has no model that can run right now ({why}). "
                            + ("Recording continues and the audio is kept, but notes cannot be produced until one is available."
                               if ui.required else "Its tasks will wait."))
    return {"errors": errors, "warnings": warnings, "effects": effects}


def preset_labels(gw) -> list[str]:
    return [v.get("label", k) for k, v in gw.cfg.get("profiles", {}).items()]


def profile_name_problem(gw, name: str, exclude: str | None = None) -> str | None:
    return profiles.name_error(gw.prefs, name, preset_labels(gw), exclude)


def apply_custom(gw, queue, body: dict, base: str | None, *, key: str | None = None, name: str | None = None,
                 orchestrator: dict | None = None) -> dict:
    """Salva la configurazione come profilo dell'utente e lo attiva. I task già in coda degli agenti spenti vengono tolti.

    - `key` = profilo dell'utente da aggiornare (resta com'è se non esiste: errore di chi chiama);
    - `name` (senza `key`) = crea un nuovo profilo con questo nome;
    - nessuno dei due = lo slot storico "custom" (compatibilità con chi non conosce i profili con nome).
    `orchestrator` = impostazioni scelte; ciò che manca vale il predefinito."""
    cleaned = normalize(body)
    for ui in AGENT_UI:                                   # ciò che non è indicato resta com'era nel profilo di partenza
        cleaned.setdefault(ui.id, {"enabled": True})
    target = key or (profiles.new_key(gw.prefs) if name is not None else profiles.LEGACY)
    before = profiles.get(gw.prefs, target)
    custom = {"base": base if base in gw.cfg["profiles"] else gw.cfg.get("default_profile"), "agents": cleaned,
              "orchestrator": profiles.clean_orchestrator(orchestrator), **profiles.stamp(before)}
    shown = name if name is not None else (before or {}).get("name")
    if shown:
        custom["name"] = shown
    profiles.put(gw.prefs, target, custom)
    gw.prefs.set("routing_profile", target)
    gw.set_profile(target)
    kinds = tuple(AGENTS[a].task_kind for a, v in cleaned.items()
                  if a in UI_BY_ID and not v.get("enabled", True) and not UI_BY_ID[a].required)
    cancelled = queue.cancel_kinds(kinds, "Agent turned off in Settings") if kinds else 0
    return {"custom": custom, "profile": target, "cancelled_tasks": cancelled}


def remove_profile(gw, key: str) -> dict:
    """Cancella un profilo dell'utente. Se era quello in uso si torna al profilo predefinito dell'app, e lo si dice."""
    if not profiles.is_user_key(key) or not profiles.drop(gw.prefs, key):
        return {"deleted": False}
    switched = None
    if gw._profile == key:
        switched = gw.cfg.get("default_profile")
        gw.prefs.set("routing_profile", switched)
        gw.set_profile(switched)
    return {"deleted": True, "now_using": switched}


def rename_profile(gw, key: str, name: str) -> None:
    data = profiles.get(gw.prefs, key)
    data = {**(data or {}), "name": name, "updated_at": time.time()}
    profiles.put(gw.prefs, key, data)
