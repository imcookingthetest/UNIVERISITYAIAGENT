"""Profili dell'utente: ognuno ha un nome, gli agenti accesi con le loro catene di modelli e le impostazioni dell'orchestratore.

- I profili predefiniti (best, recommended, cloudflare_only) stanno in config/app_providers.json e non si modificano mai.
- I profili dell'utente stanno nelle preferenze locali (`prefs.json`). Lo slot storico `custom_routing` resta valido e vale come
  un profilo dell'utente con chiave "custom"; gli altri hanno chiave "user:<id>" e stanno in `user_profiles`.
- Cambiare profilo non cancella nessun altro profilo. Un profilo cancellato sparisce solo per scelta esplicita dell'utente.
- L'Orchestrator resta deterministico (nessun modello AI): di un profilo si sceglie COME lavora (ogni quanto aggiorna gli appunti,
  quanti worker, ogni quanti giri revisiona, quante correzioni, quanto contesto), non quale modello è.
"""
from __future__ import annotations

import re
import secrets
import time

LEGACY = "custom"              # slot storico: preferenza `custom_routing`
PREFIX = "user:"
LIST_KEY = "user_profiles"
MAX_PROFILES = 12
NAME_MAX = 40

# Impostazioni dell'orchestratore che l'utente può scegliere per profilo. Valori predefiniti = quelli di `config.Settings`.
# Ognuna è letta dall'orchestratore a ogni uso, quindi un cambio di profilo vale subito, senza riavvio.
ORCH_KNOBS: list[dict] = [
    {"id": "notes_interval_s", "label": "Notes update interval", "unit": "seconds", "min": 120, "max": 1800, "integer": False,
     "help": "How often the Writing agent updates the notes while you record, when there is new transcript."},
    {"id": "notes_early_min_s", "label": "Shortest gap for an early update", "unit": "seconds", "min": 60, "max": 600, "integer": False,
     "help": "When the lecturer says something important the notes may update early, but never sooner than this after the previous update."},
    {"id": "quality_every_rounds", "label": "Live review every", "unit": "note updates", "min": 0, "max": 10, "integer": True,
     "help": "The Quality agent reviews the recent blocks every N note updates during the lesson. 0 means only at the end."},
    {"id": "max_corrections", "label": "Corrections per review", "unit": "corrections", "min": 0, "max": 10, "integer": True,
     "help": "At most this many targeted corrections after each review. 0 means problems are reported but nothing is corrected automatically."},
    {"id": "workers", "label": "Parallel workers", "unit": "workers", "min": 1, "max": 6, "integer": True,
     "help": "How many tasks the orchestrator runs at once (for example transcription while a photo is analysed). Each agent keeps its own limit."},
    {"id": "context_chars", "label": "Context sent to the Writing agent", "unit": "characters", "min": 8000, "max": 48000, "integer": True,
     "help": "Size budget of the text the Writing agent reads on each update. Bigger means more tokens per request."},
]
KNOB_BY_ID = {k["id"]: k for k in ORCH_KNOBS}


def is_user_key(key) -> bool:
    return key == LEGACY or (isinstance(key, str) and key.startswith(PREFIX) and len(key) > len(PREFIX))


# ------------------------------------------------------------------ archivio
def _all(prefs) -> dict:
    mine = prefs.get(LIST_KEY) or {}
    return mine if isinstance(mine, dict) else {}


def get(prefs, key: str) -> dict | None:
    if key == LEGACY:
        data = prefs.get("custom_routing")
    elif is_user_key(key):
        data = _all(prefs).get(key[len(PREFIX):])
    else:
        return None
    return data if isinstance(data, dict) else None


def put(prefs, key: str, data: dict) -> None:
    if key == LEGACY:
        prefs.set("custom_routing", data)
        return
    mine = _all(prefs)
    mine[key[len(PREFIX):]] = data
    prefs.set(LIST_KEY, mine)


def drop(prefs, key: str) -> bool:
    if key == LEGACY:
        had = prefs.get("custom_routing") is not None
        prefs.set("custom_routing", None)
        return had
    mine = _all(prefs)
    had = mine.pop(key[len(PREFIX):], None) is not None
    prefs.set(LIST_KEY, mine)
    return had


def listing(prefs) -> list[dict]:
    """Profili dell'utente in ordine di creazione: {key, name, base, created_at, updated_at, orchestrator}."""
    out = []
    legacy = get(prefs, LEGACY)
    if legacy is not None:
        out.append({"key": LEGACY, "name": str(legacy.get("name") or "Custom"), "base": legacy.get("base"),
                    "created_at": legacy.get("created_at") or legacy.get("updated_at") or 0.0, "updated_at": legacy.get("updated_at"),
                    "orchestrator": legacy.get("orchestrator") or {}})
    for pid, data in _all(prefs).items():
        if isinstance(data, dict):
            out.append({"key": PREFIX + pid, "name": str(data.get("name") or pid), "base": data.get("base"),
                        "created_at": data.get("created_at") or 0.0, "updated_at": data.get("updated_at"),
                        "orchestrator": data.get("orchestrator") or {}})
    return sorted(out, key=lambda p: (p["created_at"], p["key"]))


def new_key(prefs) -> str:
    taken = set(_all(prefs))
    while True:
        pid = secrets.token_hex(4)
        if pid not in taken:
            return PREFIX + pid


# ------------------------------------------------------------------ nomi
def clean_name(raw) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(raw or ""))).strip()


def name_error(prefs, name: str, preset_labels: list[str], exclude: str | None = None) -> str | None:
    if not name:
        return "Give the profile a name."
    if len(name) > NAME_MAX:
        return f"The name can have at most {NAME_MAX} characters."
    low = name.casefold()
    if low in {p.casefold() for p in preset_labels}:
        return "This name belongs to a ready-made profile. Choose another one."
    if any(p["name"].casefold() == low and p["key"] != exclude for p in listing(prefs)):
        return "You already have a profile with this name."
    return None


# ------------------------------------------------------------------ orchestratore
def clean_orchestrator(body) -> dict:
    """Solo le impostazioni note con un valore; `None` significa 'predefinito' e non si salva."""
    out = {}
    for k, v in (body or {}).items() if isinstance(body, dict) else []:
        if k in KNOB_BY_ID and v is not None:
            out[k] = v
    return out


def orchestrator_errors(values: dict) -> list[str]:
    errors = []
    for k, v in (values or {}).items():
        spec = KNOB_BY_ID.get(k)
        if spec is None:
            errors.append(f"Unknown orchestrator setting '{k}'.")
        elif isinstance(v, bool) or not isinstance(v, (int, float)):
            errors.append(f"{spec['label']}: enter a number.")
        elif not (spec["min"] <= v <= spec["max"]):
            errors.append(f"{spec['label']}: choose a value between {spec['min']:,} and {spec['max']:,} {spec['unit']}.")
        elif spec["integer"] and not float(v).is_integer():
            errors.append(f"{spec['label']}: use a whole number.")
    return errors


def orchestrator_warnings(eff: dict, quality_on: bool = True, correction_on: bool = True) -> list[str]:
    out = []
    if eff["notes_interval_s"] < 240:
        out.append("Notes update this often: the Writing model's free daily quota is used up sooner.")
    if eff["notes_early_min_s"] > eff["notes_interval_s"]:
        out.append("The shortest gap for an early update is longer than the regular interval, so early updates never happen.")
    if eff["workers"] > 3:
        out.append("More than 3 parallel workers send requests at the same time and reach per-minute limits sooner. The app still pauses a limited model and never retries in a loop.")
    if eff["workers"] == 1:
        out.append("With one worker, transcription, notes and photos wait for each other.")
    if eff["quality_every_rounds"] == 0 and quality_on:
        out.append("The live review is off: Quality only runs after the lesson.")
    if eff["max_corrections"] == 0 and correction_on and quality_on:
        out.append("No correction is made automatically: the Quality agent only reports problems.")
    if eff["context_chars"] > 32000:
        out.append("A large context means more tokens per request; some models allow only 16,000 tokens per minute.")
    return out


def effective(settings, mine: dict | None) -> dict:
    """Valori in uso: quelli del profilo se validi (un file modificato a mano non può rompere l'orchestratore), altrimenti i predefiniti."""
    out = {}
    for spec in ORCH_KNOBS:
        k = spec["id"]
        value = getattr(settings, k)
        v = (mine or {}).get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and spec["min"] <= v <= spec["max"] and (not spec["integer"] or float(v).is_integer()):
            value = int(v) if spec["integer"] else v
        out[k] = value
    return out


def knobs(settings) -> list[dict]:
    return [{**k, "default": getattr(settings, k["id"])} for k in ORCH_KNOBS]


def stamp(existing: dict | None) -> dict:
    now = time.time()
    return {"created_at": (existing or {}).get("created_at") or now, "updated_at": now}
