"""Assemblaggio dell'applicazione: un'unica funzione costruisce database, code, gateway, agenti e orchestratore."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Settings, data_dir, load_provider_config
from .db import Database
from .gateway import Gateway
from .neurons import NeuronQuota
from .notes import NoteStore
from .orchestrator import Orchestrator
from .providers import gate
from .quota import Quota
from .bazaarlink import BASE_URL as BAZAAR_URL, BazaarGuard
from .blazeapi import BASE_URL as BLAZE_URL, BlazeGuard
from .router9 import BASE_URL, Router9Guard
from .secrets_store import get_secret, migrate_legacy
from .sessions import LessonController
from .taskqueue import TaskQueue

log = logging.getLogger("universityagent.runtime")


@dataclass
class App:
    settings: Settings
    db: Database
    queue: TaskQueue
    quota: Quota
    gateway: Gateway
    notes: NoteStore
    lessons: LessonController
    orchestrator: Orchestrator
    root: Path
    metered: dict | None = None            # provider -> NeuronQuota (oggi solo Cloudflare)


def build_app(root: Path | None = None, settings: Settings | None = None, cfg: dict | None = None, secrets=get_secret,
              overrides: dict | None = None, clock=time.time, sleep=time.sleep) -> App:
    settings = settings or Settings.from_env()
    root = Path(root) if root else data_dir()
    cfg = cfg or load_provider_config()
    gate.configure(root / "provider_gates.json")      # stato del cancello di fatturazione Gemini: nella cartella dati
    if secrets is get_secret:
        try:
            migrate_legacy()                           # voce unica ACCOUNT:TOKEN -> due voci separate (idempotente)
        except Exception:
            log.warning("credential migration skipped")
    db = Database(root / "universityagent.db")
    queue = TaskQueue(db, clock, settings.lease_s)
    lessons = LessonController(db, queue, settings, root, clock)
    # Provider a consumo misurato (Neurons): registro, prenotazioni e soglie al posto del semplice contatore.
    metered: dict[str, NeuronQuota] = {}
    for pname, pc in cfg["providers"].items():
        if pc.get("quota", {}).get("neurons") and pc.get("credential"):
            cred = pc["credential"]
            metered[pname] = NeuronQuota(db, pc["quota"]["neurons"], pc.get("quota_policy"), clock,
                                         account_id=lambda cred=cred: (secrets(cred) or "").split(":", 1)[0] or None,
                                         prefs=lessons.prefs, provider=pname)
    limits = {p: {u: v for u, v in pc.get("quota", {}).items() if not (p in metered and u == "neurons")}
              for p, pc in cfg["providers"].items() if pc.get("quota")}
    quota = Quota(db, {p: u for p, u in limits.items() if u}, clock)
    # Guardie di fatturazione/quota condivisa: provider il cui livello gratuito dipende dallo stato REALE dell'account (Router9).
    guards: dict = {}
    for gname, (gclass, gbase) in {"router9": (Router9Guard, BASE_URL), "blazeapi": (BlazeGuard, BLAZE_URL), "bazaarlink": (BazaarGuard, BAZAAR_URL)}.items():
        gp = cfg["providers"].get(gname)
        if gp and gp.get("credential"):
            guards[gname] = gclass(lessons.prefs, lambda cred=gp["credential"]: secrets(cred), clock,
                                   base_url=gp.get("base_url") or gbase, watch_models=lambda gp=gp: list(gp.get("models", {})))
    gateway = Gateway(cfg, db, settings, quota, secrets, clock, sleep, overrides,
                      profile=lessons.prefs.get("routing_profile"), metered=metered, prefs=lessons.prefs, guards=guards)
    queue.accepts = gateway.kind_enabled              # un agente opzionale spento non riceve task (vedi Settings > Agents & models)
    notes = NoteStore(db)
    orchestrator = Orchestrator(db, queue, gateway, settings, notes, root / "sessions", clock)
    queue.recover()
    for m in metered.values():
        m.recover()                                    # richieste forse in volo all'arresto: stima prudente, mai ignorate
    return App(settings, db, queue, quota, gateway, notes, lessons, orchestrator, root, metered)
