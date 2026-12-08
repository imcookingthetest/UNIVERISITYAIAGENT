"""API locale (FastAPI) usata dall'interfaccia Electron. Ascolta solo su 127.0.0.1 e richiede un token casuale
generato da Electron a ogni avvio (nessun altro programma o pagina web può usarla)."""
from __future__ import annotations

import base64
import json
import os
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from . import photos, profiles
from .notes import ElementsInvalid, StructuredBlock
from .materials import UnsupportedFile
from .providers import gate
from .recorder import AudioSource, mic_level
from .runtime import App, build_app
from .secrets_store import delete_secret as remove_secret
from .secrets_store import get_secret, set_secret
from .secrets_store import validate as validate_secret

SECRET_NAMES = {"cloudflare": "Cloudflare Workers AI", "gemini": "Google AI Studio (Gemini)",
                "blazeapi": "BlazeAPI", "bazaarlink": "BazaarLink", "router9": "Router9"}


class CourseIn(BaseModel):
    name: str


class SessionIn(BaseModel):
    course_id: int
    title: str = ""


class BlockEdit(BaseModel):
    markdown: str
    flatten: bool = False          # true = the user explicitly turns a structured section into plain text


class BlockElements(BaseModel):
    elements: list
    heading: str | None = None


class BlockNew(BaseModel):
    heading: str
    markdown: str


class PathIn(BaseModel):
    path: str


class ChatIn(BaseModel):
    text: str
    image_ids: list[int] = []


class ImageIn(BaseModel):
    path: str | None = None
    data_base64: str | None = None
    ext: str = ".png"


class DeviceIn(BaseModel):
    index: int | None = None


class SecretIn(BaseModel):
    value: str


class Router9VerifyIn(BaseModel):    # vale per ogni provider con guardia di account (Router9, BlazeAPI)
    test_request: bool = False         # True: invia UNA richiesta minima di prova (usa 1 delle 5 richieste gratuite ogni 4 ore)
    model: str | None = None


class ProfileIn(BaseModel):
    profile: str


class ThresholdsIn(BaseModel):
    warn: float
    discretionary_stop: float
    hard_stop: float


class PlanIn(BaseModel):
    free: bool
    allocation: float | None = None


class BaselineIn(BaseModel):
    dashboard_total: float
    note: str | None = None


class GateIn(BaseModel):
    project: str
    confirm: str


class AgentsIn(BaseModel):
    agents: dict                     # {agent: {enabled, chain: ["provider:model", ...], ceiling?, max_requests_day?}}
    base: str | None = None          # profilo predefinito da cui si è partiti
    acknowledge: bool = False        # l'utente ha letto gli avvisi
    orchestrator: dict | None = None  # impostazioni dell'orchestratore del profilo (vedi profiles.ORCH_KNOBS); ciò che manca = predefinito
    profile: str | None = None       # profilo dell'utente da aggiornare ("custom" o "user:<id>")
    name: str | None = None          # senza `profile`: crea un nuovo profilo con questo nome


class ProfileNameIn(BaseModel):
    name: str


class DeclareIn(BaseModel):
    confirm: str


class SwitchIn(BaseModel):
    enabled: bool


class LimitsIn(BaseModel):
    rpm: int | None = None
    tpm: int | None = None
    rpd: int | None = None


def input_devices() -> list[dict]:
    import sounddevice as sd
    default_api = sd.query_hostapis(sd.default.hostapi)["name"] if sd.default.hostapi is not None else None
    apis = sd.query_hostapis()
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and apis[d["hostapi"]]["name"] == default_api:
            out.append({"index": i, "name": d["name"], "channels": d["max_input_channels"]})
    return out


def create_app(core: App | None = None, *, run_worker: bool = True,
               source_factory: Callable[[], AudioSource | None] = lambda: None, token: str | None = None) -> FastAPI:
    """source_factory: nei test restituisce una sorgente da file; in produzione None = microfono."""
    core = core or build_app()
    token = token if token is not None else os.environ.get("UA_API_TOKEN")

    @asynccontextmanager
    async def lifespan(_):
        core.lessons.recover_interrupted()
        if run_worker:
            threading.Thread(target=core.orchestrator.run_forever, name="orchestrator", daemon=True).start()
        yield
        core.orchestrator.stop()

    started_at = time.time()
    api = FastAPI(title="University Agent", version="0.1.0", lifespan=lifespan)
    api.state.core = core
    api.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @api.middleware("http")
    async def auth(request: Request, call_next):
        if token and request.method != "OPTIONS" and request.headers.get("x-ua-token") != token \
                and request.query_params.get("token") != token:
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    def need_session(sid: str):
        row = core.db.one("SELECT * FROM sessions WHERE id=?", (sid,))
        if not row:
            raise HTTPException(404, "Session not found")
        return row

    # ---------- generale ----------
    @api.get("/health")
    def health():
        docs = Path(__file__).resolve().parents[3] / "docs"
        return {"ok": True, "data_mode": core.settings.data_mode, "allow_mock": core.settings.allow_mock,
                "language": "en", "data_dir": str(core.root), "version": api.version, "started_at": started_at,
                "db_path": str(core.db.path), "docs_dir": str(docs) if docs.is_dir() else None}

    @api.get("/providers")
    def providers():
        cf = {p: m.snapshot() for p, m in (core.metered or {}).items()}
        quota = core.quota.snapshot() + [{"provider": p, "unit": "neurons", "used": s["used"], "limit": s["allocation"],
                                          "percent": s["percent"]} for p, s in cf.items()]
        return {"providers": core.gateway.status(), "quota": quota, "metered": cf,
                "gates": {"gemini": gate.status(), **{p: g.snapshot() for p, g in core.gateway.guards.items()}},
                "switch": {p: core.gateway.provider_enabled(p) for p, pc in core.gateway.cfg["providers"].items() if pc.get("kind") == "real"},
                "secrets": {n: {"label": label, "stored": bool(get_secret(n))} for n, label in SECRET_NAMES.items()}}

    @api.put("/providers/{name}/enabled")
    def provider_switch(name: str, body: SwitchIn):
        """Interruttore del provider. Non cancella la credenziale e NON apre il cancello di fatturazione di Gemini."""
        pc = core.gateway.cfg["providers"].get(name)
        if not pc or pc.get("kind") != "real":
            raise HTTPException(404, "Unknown provider")
        if name == "ovh":
            raise HTTPException(409, "This provider is disabled for good: its free quota was exhausted for this network (see docs/OVH_termini.md)")
        sw = dict(core.lessons.prefs.get("provider_switch", {}) or {})
        sw[name] = body.enabled
        core.lessons.prefs.set("provider_switch", sw)
        return {"provider": name, "enabled": core.gateway.provider_enabled(name),
                "gate_open": gate.is_open() if name == "gemini" else None}

    # ---------- limiti per modello (modificabili: Google può cambiarli per il tuo progetto) ----------
    @api.put("/models/{provider}/{model:path}/limits")
    def model_limits(provider: str, model: str, body: LimitsIn):
        m = core.gateway.cfg["providers"].get(provider, {}).get("models", {}).get(model)
        if m is None or not m.get("limits"):
            raise HTTPException(404, "This model has no request limits to edit")
        new = {k: v for k, v in body.model_dump().items() if v is not None}
        if not new or any(v < 1 or v > 100_000_000 for v in new.values()):
            raise HTTPException(400, "Limits must be whole numbers between 1 and 100,000,000")
        mine = dict(core.lessons.prefs.get("model_limits", {}) or {})
        mine[f"{provider}:{model}"] = {**mine.get(f"{provider}:{model}", {}), **new}
        core.lessons.prefs.set("model_limits", mine)
        return {"limits": core.gateway.limits(provider, model)}

    @api.delete("/models/{provider}/{model:path}/limits")
    def model_limits_reset(provider: str, model: str):
        mine = dict(core.lessons.prefs.get("model_limits", {}) or {})
        mine.pop(f"{provider}:{model}", None)
        core.lessons.prefs.set("model_limits", mine)
        return {"limits": core.gateway.limits(provider, model)}

    @api.get("/usage")
    def usage_dashboard(sid: str | None = None, limit: int = 60):
        """Cruscotto dei due provider (Cloudflare: Neurons; Gemini: RPM/TPM/RPD per modello) e chiamate recenti."""
        from .usage import dashboard
        return dashboard(core.gateway, sid, limit=limit)

    @api.get("/usage/summary")
    def usage_summary():
        """Una riga per provider (Neurons, richieste, crediti, token: mai sommati) per il riquadro della quota accanto al profilo."""
        from .usage import quota_summary
        return {"providers": quota_summary(core.gateway)}

    @api.get("/logs")
    def logs_feed(q: str = "", status: str = "all", range_: str = Query("24h", alias="range"), model: str = "", agent: str = "",
                  sid: str = "", limit: int = 150, per_model: int = 0):
        """Log in tempo reale: chiamate ai modelli (riuscite e fallite) e task ancora da fare, con ricerca e riquadro per modello.
        Lo schermo lo interroga a intervalli: tutto viene da righe già registrate (provider_calls, tasks)."""
        from .logs import feed
        try:
            return feed(core.gateway, q=q, status=status, range_=range_, model=model, agent=agent, sid=sid, limit=limit, per_model=per_model)
        except ValueError as e:
            raise HTTPException(400, str(e))

    # ---------- quota Cloudflare ----------
    def meter(provider: str):
        m = (core.metered or {}).get(provider)
        if not m:
            raise HTTPException(404, "This provider has no metered quota")
        return m

    @api.get("/quota/{provider}")
    def quota_status(provider: str):
        return meter(provider).snapshot()

    @api.put("/quota/{provider}/thresholds")
    def quota_thresholds(provider: str, body: ThresholdsIn):
        try:
            meter(provider).set_thresholds(body.warn, body.discretionary_stop, body.hard_stop)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return meter(provider).snapshot()

    @api.put("/quota/{provider}/plan")
    def quota_plan(provider: str, body: PlanIn):
        """Dichiarazione dell'utente sul piano dell'account (l'app non può verificarlo con un token Workers AI)."""
        try:
            meter(provider).confirm_plan(body.free, body.allocation)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return meter(provider).snapshot()

    @api.put("/quota/{provider}/baseline")
    def quota_baseline(provider: str, body: BaselineIn):
        """L'utente inserisce il consumo di OGGI (UTC) letto sulla dashboard Cloudflare: fonte autorevole per ciò che l'app
        non ha registrato. Nessuna chiamata a Cloudflare."""
        try:
            res = meter(provider).set_baseline(body.dashboard_total, body.note)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {**res, "quota": meter(provider).snapshot()}

    # ---------- cancello di fatturazione Gemini ----------
    @api.get("/providers/gemini/billing-gate")
    def gemini_gate():
        return {**gate.status(), "confirm_phrase": gate.CONFIRM_PHRASE, "key_stored": bool(get_secret("gemini"))}

    @api.put("/providers/gemini/billing-gate")
    def gemini_gate_open(body: GateIn):
        """Dichiarazione esplicita: il progetto Google della chiave in uso non ha un account di fatturazione collegato."""
        try:
            return gate.open_gate(body.project, body.confirm)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @api.delete("/providers/gemini/billing-gate")
    def gemini_gate_close():
        return gate.close_gate()

    # ---------- Provider con guardia di account (Router9, BlazeAPI): stato, controllo e prova di accesso ----------
    def account_guard(name: str):
        g = core.gateway.guards.get(name)
        if g is None:
            raise HTTPException(404, "This provider has no account guard")
        return g

    @api.get("/providers/{name}/account")
    def account_state(name: str):
        return account_guard(name).snapshot()

    @api.put("/providers/router9/declaration")
    def router9_declare(body: DeclareIn):
        """Dichiarazione dell'utente (piano Free, saldo prepagato zero): l'endpoint di fatturazione di Router9 non è leggibile con una chiave API.
        Non invia nessuna richiesta. Legata alla chiave, scade dopo 30 giorni; non scavalca nessun altro controllo della guardia."""
        g = account_guard("router9")
        try:
            g.declare(body.confirm)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return g.snapshot()

    @api.delete("/providers/router9/declaration")
    def router9_withdraw():
        g = account_guard("router9")
        g.withdraw_declaration()
        return g.snapshot()

    @api.post("/providers/{name}/verify")
    def account_verify(name: str, body: Router9VerifyIn):
        """Controllo dell'account (sola lettura: nessun credito, nessun token) e, SOLO se richiesto, una prova di accesso al modello con UNA
        richiesta minima (Router9: 1 delle 5 richieste gratuite ogni 4 ore; BlazeAPI: al massimo 64 token). Nessuna richiesta parte se la guardia
        la blocca (piano o saldo a pagamento, crediti o token quasi finiti, modello non gratuito o fermo, limite di richieste)."""
        g = account_guard(name)
        if not get_secret(name):
            raise HTTPException(409, f"Store the {SECRET_NAMES.get(name, name)} key first")
        g.verify(models=True, clear_alerts=True)
        out: dict = {"account": g.snapshot(), "test": None}
        if body.test_request:
            models = core.gateway.cfg["providers"][name]["models"]
            model = body.model or next(iter(models))
            if model not in models:
                raise HTTPException(404, "Unknown model")
            out["test"] = core.gateway.access_test(name, model)
            out["account"] = g.snapshot()
        return out

    @api.get("/diagnostics/database")
    def diagnostics_database():
        """Audit del database in sola lettura (nessuna scrittura, nessuna rete)."""
        from .dbaudit import audit
        return audit(core.db.path)

    @api.put("/secrets/{name}")
    def put_secret(name: str, body: SecretIn):
        if name not in SECRET_NAMES:
            raise HTTPException(404, "Unknown credential")
        value = body.value.strip()
        if not value:
            raise HTTPException(400, "Empty value")
        problem = validate_secret(name, value)
        if problem:
            raise HTTPException(400, problem)
        set_secret(name, value)      # il valore non viene mai restituito né registrato
        return {"stored": True}

    @api.post("/secrets/{name}/check")
    def check_secret(name: str):
        """Verifica la chiave con chiamate di sola lettura (nessuna inferenza, nessun consumo di quota)."""
        if name not in SECRET_NAMES:
            raise HTTPException(404, "Unknown credential")
        from .providers.check import check_cloudflare, check_gemini
        if name in ("router9", "blazeapi", "bazaarlink"):           # sola lettura: stato dell'account e dei modelli (nessuna inferenza, nessun credito né token)
            g = core.gateway.guards.get(name)
            if g is None or not get_secret(name):
                return {"ok": False, "detail": f"No {SECRET_NAMES[name]} key stored"}
            g.verify(models=True, clear_alerts=True)
            snap = g.snapshot()
            err = snap.get("billing_error")
            if err:
                return {"ok": False, "detail": err.get("message"), "account": snap}
            if name == "router9":
                return {"ok": True, "account": snap, "detail": f"Plan {snap['plan']}. " + (snap["blocked_reason"] or "Free credits available, no prepaid balance.")}
            return {"ok": True, "account": snap, "detail": "Key accepted. " + (snap["blocked_reason"] or "The free models are listed at a price of zero and available.")}
        if name == "cloudflare":
            models = [m for m in core.gateway.cfg["providers"]["cloudflare"]["models"]]
            return check_cloudflare(models)
        res = check_gemini()
        wanted = set(core.gateway.cfg["providers"]["gemini"]["models"])
        if res.get("ok"):
            res["configured"] = {m: m in res["models"] for m in wanted}
            res.pop("models")
        return res

    @api.delete("/secrets/{name}")
    def delete_secret(name: str):
        if name not in SECRET_NAMES:
            raise HTTPException(404, "Unknown credential")
        try:
            remove_secret(name)
        except Exception:
            pass
        return {"stored": False}

    # ---------- microfono ----------
    @api.get("/audio/devices")
    def devices():
        try:
            return {"devices": input_devices(), "selected": core.lessons.prefs.get("input_device")}
        except Exception as exc:
            raise HTTPException(503, f"Audio system unavailable: {type(exc).__name__}")

    @api.put("/audio/device")
    def set_device(body: DeviceIn):
        core.lessons.prefs.set("input_device", body.index)
        return {"selected": body.index}

    @api.get("/audio/level")
    def level():
        try:
            return {"peak": mic_level(1.0, core.settings.sample_rate, core.lessons.prefs.get("input_device"))}
        except Exception as exc:
            raise HTTPException(503, f"Microphone unavailable: {type(exc).__name__}")

    # ---------- corsi e materiali ----------
    @api.get("/courses")
    def courses():
        rows = core.db.query("SELECT c.id,c.name,c.created_at,(SELECT COUNT(*) FROM sessions s WHERE s.course_id=c.id) lessons,"
                             "(SELECT COUNT(*) FROM materials m WHERE m.course_id=c.id) materials,"
                             "(SELECT MAX(s.started_at) FROM sessions s WHERE s.course_id=c.id) last_lesson,"
                             "(SELECT MAX(b.updated_at) FROM notes_blocks b JOIN sessions s ON s.id=b.session_id WHERE s.course_id=c.id) last_notes"
                             " FROM courses c ORDER BY c.name")
        return [dict(r) for r in rows]

    @api.get("/overview")
    def overview_data():
        """Home: conteggi reali, coda dei task, ultime lezioni e attività registrate (nessun valore inventato)."""
        from .overview import overview
        rec = core.db.one("SELECT id FROM sessions WHERE state='recording' LIMIT 1")
        return overview(core.db, rec["id"] if rec else None)

    @api.get("/activity")
    def activity_feed(limit: int = 60):
        from .overview import activity
        return activity(core.db, max(1, min(limit, 200)))

    @api.get("/notes-library")
    def notes_library_list():
        from .overview import notes_library
        return notes_library(core.db, core.lessons)

    # ---------- chat della lezione ----------
    @api.get("/sessions/{sid}/chat")
    def chat_history(sid: str):
        need_session(sid)
        return {"messages": core.orchestrator.chat.history(sid)}

    @api.post("/sessions/{sid}/chat")
    def chat_send(sid: str, body: ChatIn):
        need_session(sid)
        try:
            return core.orchestrator.chat.send(sid, body.text, body.image_ids)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @api.delete("/sessions/{sid}/chat")
    def chat_clear(sid: str):
        need_session(sid)
        return {"cleared": core.orchestrator.chat.clear(sid)}

    @api.post("/courses")
    def new_course(body: CourseIn):
        if not body.name.strip():
            raise HTTPException(400, "Course name is required")
        return {"id": core.lessons.create_course(body.name.strip())}

    @api.patch("/courses/{cid}")
    def rename_course(cid: int, body: CourseIn):
        try:
            core.db.execute("UPDATE courses SET name=? WHERE id=?", (body.name.strip(), cid))
        except Exception:
            raise HTTPException(409, "A course with this name already exists")
        return {"id": cid}

    @api.delete("/courses/{cid}")
    def delete_course(cid: int):
        if core.db.one("SELECT 1 FROM sessions WHERE course_id=?", (cid,)):
            raise HTTPException(409, "This course has lessons and cannot be deleted")
        core.db.execute("DELETE FROM materials WHERE course_id=?", (cid,))
        core.db.execute("DELETE FROM courses WHERE id=?", (cid,))
        return {"deleted": True}

    @api.get("/courses/{cid}/materials")
    def materials(cid: int):
        return [dict(r) | {"text": None, "chars": len(r["text"])} for r in core.db.query(
            "SELECT * FROM materials WHERE course_id=? ORDER BY id", (cid,))]

    @api.post("/courses/{cid}/materials")
    def add_material(cid: int, body: PathIn):
        try:
            return {"id": core.lessons.import_material(cid, body.path)}
        except FileNotFoundError:
            raise HTTPException(404, "File not found")
        except UnsupportedFile as exc:
            raise HTTPException(415, str(exc))
        except Exception as exc:
            raise HTTPException(422, f"Could not import this file: {type(exc).__name__}")

    @api.get("/materials/{mid}/preview")
    def material_preview(mid: int):
        """Testo estratto (primi 4000 caratteri): ciò che il Document Agent ha davvero letto da questo file."""
        r = core.db.one("SELECT id,name,kind,pages,status,added_at,path,text FROM materials WHERE id=?", (mid,))
        if not r:
            raise HTTPException(404, "File not found")
        return {"id": r["id"], "name": r["name"], "kind": r["kind"], "pages": r["pages"], "status": r["status"], "added_at": r["added_at"],
                "chars": len(r["text"]), "text": r["text"][:4000], "path": r["path"]}

    @api.delete("/materials/{mid}")
    def delete_material(mid: int):
        core.db.execute("DELETE FROM materials WHERE id=?", (mid,))
        return {"deleted": True}

    # ---------- lezioni ----------
    @api.get("/lessons")
    def lessons(course_id: int | None = None):
        sql = ("SELECT s.id,s.title,s.state,s.started_at,s.ended_at,s.recorded_seconds,s.course_id,c.name course,"
               "(SELECT COUNT(*) FROM notes_blocks b WHERE b.session_id=s.id) blocks FROM sessions s"
               " LEFT JOIN courses c ON c.id=s.course_id")
        rows = core.db.query(sql + (" WHERE s.course_id=?" if course_id else "") + " ORDER BY s.started_at DESC",
                             (course_id,) if course_id else ())
        return [dict(r) for r in rows]

    @api.post("/sessions")
    def start(body: SessionIn):
        if core.db.one("SELECT 1 FROM sessions WHERE state='recording'"):
            raise HTTPException(409, "A lesson is already being recorded")
        try:
            return {"id": core.lessons.start_lesson(body.course_id, body.title, source_factory())}
        except Exception as exc:
            raise HTTPException(500, f"Could not start recording: {type(exc).__name__}: {exc}")

    @api.post("/sessions/{sid}/stop")
    def stop(sid: str):
        need_session(sid)
        core.lessons.stop_lesson(sid)
        return core.lessons.status(sid)

    @api.get("/sessions/{sid}")
    def status(sid: str):
        need_session(sid)
        return core.lessons.status(sid)

    @api.get("/sessions/{sid}/level")
    def live_level(sid: str):
        """Livello reale del microfono durante la registrazione (picco dall'ultima richiesta). null se non si registra."""
        need_session(sid)
        rec = core.lessons.recorders.get(sid)
        return {"recording": rec is not None, "level": round(rec.take_level(), 4) if rec else None}

    @api.get("/sessions/{sid}/trace")
    def trace(sid: str):
        """Tracciamento dei task della sessione: agente, modello, padre, fonti, tempi, uso, errori (mai chiavi)."""
        need_session(sid)
        calls = core.db.query("SELECT ts,provider,model,stage,ok,seconds,agent,task_id,error_code,in_tokens,out_tokens,"
                              "fallback_from FROM provider_calls WHERE session_id=? ORDER BY id DESC LIMIT 300", (sid,))
        return {"tasks": core.queue.trace(sid), "calls": [dict(c) for c in calls], "handoffs": core.queue.handoffs(sid)}

    @api.post("/tasks/{tid}/cancel")
    def cancel_task(tid: int):
        row = core.db.one("SELECT kind FROM tasks WHERE id=?", (tid,))
        if not row:
            raise HTTPException(404, "Task not found")
        if row["kind"] in ("stt", "finalize", "complete"):   # trascrizione e chiusura non si annullano: perderebbero dati
            raise HTTPException(409, "This task cannot be cancelled")
        return {"cancelled": core.queue.cancel(tid, "cancelled by the user")}

    @api.post("/tasks/{tid}/retry")
    def retry_task(tid: int):
        """Un task fallito resta recuperabile: torna in coda con i tentativi azzerati."""
        if not core.db.one("SELECT 1 FROM tasks WHERE id=?", (tid,)):
            raise HTTPException(404, "Task not found")
        if not core.queue.retry_failed(tid):
            raise HTTPException(409, "Only failed tasks can be retried")
        return {"queued": True}

    @api.get("/routing")
    def routing():
        from .registry import AGENTS
        return {**core.gateway.routing(),
                "agents": [{"id": a.id, "task": a.task_kind, "stage": a.stage, "responsibility": a.responsibility,
                            "output": a.output_schema, "capability": a.capability, "timeout_s": a.timeout_s,
                            "max_attempts": a.max_attempts, "quota_ceiling": a.quota_ceiling,
                            "concurrency": a.concurrency, "deterministic": a.deterministic} for a in AGENTS.values()]}

    @api.put("/routing/profile")
    def set_profile(body: ProfileIn):
        if body.profile not in core.gateway.registry.profiles():
            raise HTTPException(404, "Unknown profile. Create your own under Models and agents.")
        core.lessons.prefs.set("routing_profile", body.profile)     # cambiare profilo non cancella nessun profilo dell'utente
        core.gateway.set_profile(body.profile)
        return core.gateway.routing()

    # ---------- agenti e modelli scelti dall'utente ----------
    @api.get("/config/agents")
    def config_agents():
        from . import agentcfg
        gw = core.gateway
        reg = gw.registry
        users = agentcfg.user_profiles(gw)
        return {"profile": reg.profile, "profiles": reg.profiles(), "custom": core.lessons.prefs.get("custom_routing"),
                "user_profiles": users, "max_user_profiles": profiles.MAX_PROFILES, "name_max": profiles.NAME_MAX,
                "orchestrator": agentcfg.orchestrator_info(gw),
                "system": agentcfg.SYSTEM_COMPONENTS, "agents": agentcfg.current_agents(gw),
                "presets": {k: agentcfg.preset_agents(gw, k) for k in [*gw.cfg["profiles"], *(u["key"] for u in users)]},
                "max_chain": agentcfg.MAX_CHAIN, "gate": gate.status()}

    @api.post("/config/agents/validate")
    def config_validate(body: AgentsIn):
        from . import agentcfg
        return agentcfg.validate(core.gateway, agentcfg.normalize(body.agents), body.orchestrator)

    @api.put("/config/agents")
    def config_apply(body: AgentsIn):
        """Salva e attiva un profilo dell'utente. Senza `profile` né `name` aggiorna lo slot storico "custom".
        Errori = 400. Avvisi (es. nessun modello utilizzabile per un agente necessario) = 409 finché l'utente non conferma con acknowledge=true."""
        from . import agentcfg
        gw = core.gateway
        agents = agentcfg.normalize(body.agents)
        res = agentcfg.validate(gw, agents, body.orchestrator)
        key, name = body.profile, None
        if key is not None:
            if not profiles.is_user_key(key) or profiles.get(gw.prefs, key) is None:
                raise HTTPException(404, "This profile does not exist (it may have been deleted).")
        elif body.name is not None:
            name = profiles.clean_name(body.name)
            problem = agentcfg.profile_name_problem(gw, name)
            if problem is None and len(profiles.listing(gw.prefs)) >= profiles.MAX_PROFILES:
                problem = f"You can keep at most {profiles.MAX_PROFILES} profiles. Delete one first."
            if problem:
                res["errors"] = [problem, *res["errors"]]
        if res["errors"]:
            raise HTTPException(400, {"message": "This configuration cannot be saved.", **res})
        if (res["warnings"] or res["effects"]) and not body.acknowledge:
            raise HTTPException(409, {"message": "Read the warnings before applying this configuration.", **res})
        out = agentcfg.apply_custom(gw, core.queue, agents, body.base, key=key, name=name, orchestrator=body.orchestrator)
        return {**out, **res, "routing": gw.routing()}

    @api.patch("/config/profiles/{key}")
    def rename_profile(key: str, body: ProfileNameIn):
        from . import agentcfg
        gw = core.gateway
        if not profiles.is_user_key(key) or profiles.get(gw.prefs, key) is None:
            raise HTTPException(404, "This profile does not exist.")
        name = profiles.clean_name(body.name)
        problem = agentcfg.profile_name_problem(gw, name, exclude=key)
        if problem:
            raise HTTPException(400, problem)
        agentcfg.rename_profile(gw, key, name)
        return {"key": key, "name": name}

    @api.delete("/config/profiles/{key}")
    def delete_profile(key: str):
        """Cancella un profilo dell'utente (mai uno predefinito). Se era in uso si torna al profilo predefinito dell'app e la risposta lo dice."""
        from . import agentcfg
        out = agentcfg.remove_profile(core.gateway, key)
        if not out["deleted"]:
            raise HTTPException(404, "This profile does not exist, or it is a ready-made profile and cannot be deleted.")
        return {**out, "routing": core.gateway.routing()}

    @api.get("/sessions/{sid}/transcript")
    def transcript(sid: str, limit: int = 30, around: float | None = None, span: float = 45.0):
        need_session(sid)
        if around is not None:               # segmenti vicini a un istante: serve per aprire una fonte "t:MM:SS" degli appunti
            span = max(5.0, min(span, 300.0))
            rows = core.db.query("SELECT start_s,end_s,text,is_mock FROM transcript WHERE session_id=? AND end_s>=? AND start_s<=?"
                                 " ORDER BY start_s LIMIT 60", (sid, around - span, around + span))
            return {"segments": [dict(r) for r in rows]}
        rows = core.db.query("SELECT start_s,end_s,text,is_mock FROM transcript WHERE session_id=? ORDER BY id DESC LIMIT ?",
                             (sid, limit))
        return {"segments": [dict(r) for r in reversed(rows)]}

    @api.get("/sessions/{sid}/notes")
    def notes(sid: str):
        need_session(sid)
        blocks = []
        for b in core.notes.blocks(sid):
            d = dict(b)
            raw = d.pop("elements_json", None)
            d["elements"] = json.loads(raw) if raw else None       # None = blocco di solo testo (markdown)
            blocks.append(d)
        return {"version": core.notes.version(sid), "blocks": blocks,
                "gaps": core.notes.gaps(sid),
                "findings": [dict(f) for f in core.db.query("SELECT * FROM quality_findings WHERE session_id=? ORDER BY id", (sid,))]}

    @api.put("/sessions/{sid}/blocks/{bid}")
    def edit_block(sid: str, bid: str, body: BlockEdit):
        need_session(sid)
        try:
            core.notes.user_edit(sid, bid, body.markdown, flatten=body.flatten)
        except KeyError:
            raise HTTPException(404, "Block not found")
        except StructuredBlock:
            raise HTTPException(409, "This section has structured content. Edit its elements, or convert it to plain text explicitly.")
        return {"ok": True}

    @api.put("/sessions/{sid}/blocks/{bid}/elements")
    def edit_block_elements(sid: str, bid: str, body: BlockElements):
        """Structured edit: every element keeps its type. All-or-nothing: one invalid element means nothing is saved (422)."""
        need_session(sid)
        try:
            els = core.notes.user_edit_elements(sid, bid, body.elements, body.heading)
        except KeyError:
            raise HTTPException(404, "Block not found")
        except ElementsInvalid as exc:
            raise HTTPException(422, {"message": "Some elements are not valid, nothing was saved.", "errors": exc.errors})
        return {"ok": True, "elements": els}

    @api.post("/sessions/{sid}/blocks")
    def add_block(sid: str, body: BlockNew):
        need_session(sid)
        core.notes.apply_ops(sid, [{"op": "add", "heading": body.heading, "markdown": body.markdown}],
                             base_version=core.notes.version(sid), by="user")
        bid = core.notes.blocks(sid)[-1]["id"]
        core.notes.user_edit(sid, bid, body.markdown)
        return {"id": bid}

    @api.post("/sessions/{sid}/notes/refresh")
    def refresh_notes(sid: str):
        need_session(sid)
        core.orchestrator.request_notes(sid)
        return {"queued": True}

    @api.get("/sessions/{sid}/export", response_class=PlainTextResponse)
    def export(sid: str):
        s = need_session(sid)
        return core.notes.render_markdown(sid, s["title"])

    @api.get("/sessions/{sid}/export-bundle")
    def export_bundle(sid: str):
        """Markdown self-contained: {markdown, assets: {relative path: SVG text}, binary_assets: {relative path: base64}}.
        Binary = PNG fallbacks of graphs/diagrams and the original photographs. All paths are relative (notes_assets/...)."""
        s = need_session(sid)
        assets: dict[str, str | bytes] = {}
        md = core.notes.render_markdown(sid, s["title"], assets=assets)
        return {"markdown": md,
                "assets": {k: v for k, v in assets.items() if isinstance(v, str)},
                "binary_assets": {k: base64.b64encode(v).decode("ascii") for k, v in assets.items() if isinstance(v, bytes)}}

    @api.post("/sessions/{sid}/export-file")
    def export_file(sid: str):
        """Writes notes.md and notes_assets/ (SVG, PNG, photographs) into the lesson folder: a folder that works when copied elsewhere."""
        s = need_session(sid)
        folder = core.lessons.session_dir(sid)
        folder.mkdir(parents=True, exist_ok=True)
        assets: dict[str, str | bytes] = {}
        md = core.notes.render_markdown(sid, s["title"], assets=assets)
        for rel, data in assets.items():                      # percorsi relativi creati dal backend: nessun input esterno
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, bytes):
                target.write_bytes(data)
            else:
                target.write_text(data, encoding="utf-8")
        out = folder / "notes.md"
        out.write_text(md, encoding="utf-8")
        return {"path": str(out), "assets": sorted(assets)}

    # ---------- immagini ----------
    @api.get("/sessions/{sid}/images")
    def images(sid: str):
        need_session(sid)
        return photos.describe(core.db, sid, core.orchestrator.clock())

    def _image_source(body: ImageIn):
        data = base64.b64decode(body.data_base64) if body.data_base64 else None
        if not body.path and not data:
            raise HTTPException(400, "Provide a file path or image data")
        return body.path, data, body.ext

    @contextmanager
    def _photo_errors(what: str):
        try:
            yield
        except UnsupportedFile as exc:
            raise HTTPException(415, str(exc))
        except FileNotFoundError:
            raise HTTPException(404, "File not found")
        except photos.PhotoLocked as exc:
            raise HTTPException(409, str(exc))
        except KeyError:
            raise HTTPException(404, "Photo not found")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, f"Could not {what} this image: {type(exc).__name__}")

    @api.post("/sessions/{sid}/images")
    def add_image(sid: str, body: ImageIn):
        need_session(sid)
        with _photo_errors("add"):
            return {"id": core.lessons.add_image(sid, *_image_source(body))}

    @api.put("/images/{iid}")
    def replace_image(iid: int, body: ImageIn):
        """Sostituisce una foto non ancora inviata all'analisi (409 se già inviata)."""
        with _photo_errors("replace"):
            core.lessons.replace_image(iid, *_image_source(body))
            return {"id": iid}

    @api.delete("/images/{iid}")
    def remove_image(iid: int):
        """Toglie una foto non ancora inviata all'analisi (409 se già inviata)."""
        with _photo_errors("remove"):
            photos.remove(core.db, iid)
            return {"removed": iid}

    @api.post("/images/{iid}/analyze")
    def analyze_image(iid: int):
        """Invia subito la foto all'analisi, senza aspettare il tempo di attesa."""
        if not core.db.one("SELECT 1 FROM images WHERE id=?", (iid,)):
            raise HTTPException(404, "Photo not found")
        return {"sent": photos.release(core.db, core.queue, core.settings, iid)}

    @api.post("/images/{iid}/retry")
    def retry_image(iid: int):
        """Rimette in coda l'analisi di una foto fallita."""
        row = core.db.one("SELECT id FROM tasks WHERE dedupe_key=? AND state='failed' ORDER BY id DESC LIMIT 1", (f"vision:img:{iid}",))
        if not row or not core.queue.retry_failed(row["id"]):
            raise HTTPException(409, "This photo has no failed analysis to retry")
        return {"retried": iid}

    @api.get("/images/{iid}/file")
    def image_file(iid: int):
        row = core.db.one("SELECT path FROM images WHERE id=?", (iid,))
        if not row or not Path(row["path"]).exists():
            raise HTTPException(404, "Image not found")
        return FileResponse(row["path"])

    return api
