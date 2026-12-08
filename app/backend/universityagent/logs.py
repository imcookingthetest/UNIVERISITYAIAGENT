"""Registro in tempo reale (schermata Log): ogni chiamata a un modello (riuscita o fallita) e ogni task ancora da fare.

Fonti, entrambe già nel database (nessuna migrazione, nessun valore inventato):
- `provider_calls`: una riga per OGNI tentativo verso un provider. `ok=1` riuscita, `ok=0` fallita (anche con risposta HTTP
  arrivata ma contenuto non valido: `error_class='invalid_output'`).
- `tasks`: i task che non sono conclusi. In coda, in attesa (quota, provider, nuovo tentativo), in esecuzione, falliti, annullati.
  Un task concluso non compare: le sue chiamate sono già righe di `provider_calls`.

Un task che non è ancora partito non ha un modello: lo sceglie il router al momento di eseguirlo. Per questo le righe dei task
mostrano l'agente e il motivo dell'attesa, mai un modello presunto.

Gruppi di stato: `ok` (chiamate riuscite), `failed` (chiamate fallite + task falliti), `todo` (task in coda, in attesa o in
esecuzione). I task annullati stanno solo in `all`. Ricerca: ogni parola deve comparire (AND) in modello, provider, agente, fase,
errore, codice HTTP, titolo della lezione o stato; si trova anche il nome mostrato del modello ("Gemma 4 31B").
Mai chiavi: gli errori sono già ripuliti alla scrittura e sono ripuliti di nuovo qui.
"""
from __future__ import annotations

from dataclasses import dataclass

from .secrets_store import redact
from .taskqueue import STATUS_LABEL, display_status

RANGES = {"1h": 3600.0, "24h": 86400.0, "7d": 7 * 86400.0, "all": None}
STATUSES = ("all", "ok", "failed", "todo")
DEFAULT_LIMIT, MAX_LIMIT = 150, 1000
PULSE_BUCKETS = 48
ERROR_MAX = 400

PROVIDER_LABEL = {"cloudflare": "Cloudflare", "gemini": "Google AI Studio", "router9": "Router9", "blazeapi": "BlazeAPI",
                  "bazaarlink": "BazaarLink", "ovh": "OVH", "mock": "Test"}
AGENT_LABEL = {"audio": "Audio", "writing": "Writing", "vision": "Vision", "quality": "Quality", "correction": "Correction",
               "assistant": "Assistant", "document": "Document", "finalizer": "Finalizer", "completer": "Completer"}
OPEN_STATES = ("pending", "running")

CALL_HAY = ("lower(c.provider||' '||c.model||' '||c.stage||' '||COALESCE(c.agent,'')||' '||COALESCE(c.error,'')||' '||"
            "COALESCE(c.error_class,'')||' '||COALESCE(c.error_code,'')||' '||COALESCE(CAST(c.http_status AS TEXT),'')||' '||"
            "COALESCE(s.title,'')||' '||CASE WHEN c.ok=1 THEN 'succeeded ok' ELSE 'failed' END||"
            "CASE WHEN c.is_mock=1 THEN ' test mock' ELSE '' END)")
TASK_HAY = ("lower(t.kind||' '||COALESCE(t.agent,'')||' '||t.state||' '||COALESCE(t.wait_reason,'')||' '||"
            "COALESCE(t.last_error,'')||' '||COALESCE(t.error_code,'')||' '||COALESCE(t.model,'')||' '||COALESCE(s.title,'')||"
            "' task '||CASE WHEN t.state IN ('pending','running') THEN 'todo queued waiting' ELSE '' END)")


@dataclass
class Filters:
    q: str = ""
    start: float | None = None
    model: str = ""
    agent: str = ""
    sid: str = ""


def _clip(text) -> str | None:
    return (redact(str(text)) or "")[:ERROR_MAX] if text else None


def _like(tok: str) -> str:
    return "%" + tok.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _name_matches(gw, tok: str) -> list[str]:
    """Chiavi `provider:modello` il cui nome mostrato o il cui provider contiene la parola."""
    keys = []
    for pname, p in gw.cfg.get("providers", {}).items():
        plabel = PROVIDER_LABEL.get(pname, pname).lower()
        for model, m in p.get("models", {}).items():
            if tok in str(m.get("display", "")).lower() or tok in plabel:
                keys.append(f"{pname}:{model}")
    return keys


def _model_label(gw, provider: str, model: str) -> str:
    return str(gw.cfg.get("providers", {}).get(provider, {}).get("models", {}).get(model, {}).get("display") or model)


def _key_label(gw, key: str | None) -> str | None:
    if not key:
        return None
    provider, _, model = key.partition(":")
    return _model_label(gw, provider, model) if model else key


def _call_where(gw, f: Filters, *, with_model: bool = True) -> tuple[str, list]:
    where, args = ["1=1"], []
    if f.start is not None:
        where.append("c.ts>=?")
        args.append(f.start)
    if f.agent:
        where.append("c.agent=?")
        args.append(f.agent)
    if f.sid:
        where.append("c.session_id=?")
        args.append(f.sid)
    if with_model and f.model:
        provider, _, model = f.model.partition(":")
        where.append("c.provider=? AND c.model=?")
        args += [provider, model]
    for tok in f.q.lower().split()[:8]:
        keys = _name_matches(gw, tok)
        extra = f" OR (c.provider||':'||c.model) IN ({','.join('?' * len(keys))})" if keys else ""
        where.append(f"({CALL_HAY} LIKE ? ESCAPE '\\'{extra})")
        args += [_like(tok), *keys]
    return " AND ".join(where), args


def _task_where(gw, f: Filters, *, with_model: bool = True) -> tuple[str, list]:
    # Un task aperto è sempre "da fare", qualunque sia l'intervallo: l'intervallo limita solo quelli già finiti male.
    where, args = [f"t.state IN ('pending','running','failed','cancelled')"], []
    if f.start is not None:
        where.append("(t.state IN ('pending','running') OR t.updated_at>=?)")
        args.append(f.start)
    if f.agent:
        where.append("t.agent=?")
        args.append(f.agent)
    if f.sid:
        where.append("t.session_id=?")
        args.append(f.sid)
    if with_model and f.model:
        where.append("t.model=?")
        args.append(f.model)
    for tok in f.q.lower().split()[:8]:
        keys = _name_matches(gw, tok)
        extra = f" OR t.model IN ({','.join('?' * len(keys))})" if keys else ""
        where.append(f"({TASK_HAY} LIKE ? ESCAPE '\\'{extra})")
        args += [_like(tok), *keys]
    return " AND ".join(where), args


def _counts(gw, f: Filters) -> dict:
    """Quanti elementi per gruppo di stato con gli stessi filtri (tranne lo stato): servono ai contatori dei filtri."""
    cw, ca = _call_where(gw, f)
    tw, ta = _task_where(gw, f)
    ok = failed = todo = cancelled = 0
    for r in gw.db.query(f"SELECT c.ok ok, COUNT(*) n FROM provider_calls c LEFT JOIN sessions s ON s.id=c.session_id WHERE {cw} GROUP BY c.ok", tuple(ca)):
        if r["ok"]:
            ok += r["n"]
        else:
            failed += r["n"]
    for r in gw.db.query(f"SELECT t.state state, COUNT(*) n FROM tasks t LEFT JOIN sessions s ON s.id=t.session_id WHERE {tw} GROUP BY t.state", tuple(ta)):
        if r["state"] in OPEN_STATES:
            todo += r["n"]
        elif r["state"] == "failed":
            failed += r["n"]
        else:
            cancelled += r["n"]
    return {"all": ok + failed + todo + cancelled, "ok": ok, "failed": failed, "todo": todo}


def _models(gw, f: Filters) -> list[dict]:
    """Un riquadro per modello: ignora il filtro del modello (serve a sceglierlo) e quello dello stato (mostra il rapporto)."""
    cw, ca = _call_where(gw, f, with_model=False)
    rows = gw.db.query(
        "SELECT c.provider provider, c.model model, COUNT(*) calls, SUM(c.ok) ok, SUM(1-c.ok) failed,"
        " SUM(COALESCE(c.total_tokens, COALESCE(c.in_tokens,0)+COALESCE(c.out_tokens,0))) tokens, AVG(c.seconds) avg_s, MAX(c.ts) last_ts,"
        " MAX(c.is_mock) is_mock,"
        " (SELECT x.error FROM provider_calls x WHERE x.provider=c.provider AND x.model=c.model AND x.ok=0 ORDER BY x.id DESC LIMIT 1) last_error"
        f" FROM provider_calls c LEFT JOIN sessions s ON s.id=c.session_id WHERE {cw} GROUP BY c.provider, c.model ORDER BY last_ts DESC",
        tuple(ca))
    total = sum(r["calls"] for r in rows) or 1
    return [{"key": f"{r['provider']}:{r['model']}", "provider": r["provider"], "provider_label": PROVIDER_LABEL.get(r["provider"], r["provider"]),
             "model": r["model"], "label": _model_label(gw, r["provider"], r["model"]), "calls": r["calls"], "ok": r["ok"] or 0,
             "failed": r["failed"] or 0, "tokens": int(r["tokens"] or 0), "avg_s": round(r["avg_s"], 2) if r["avg_s"] is not None else None,
             "last_ts": r["last_ts"], "last_error": _clip(r["last_error"]), "share": round(r["calls"] / total, 4), "is_mock": bool(r["is_mock"])}
            for r in rows]


def _pulse(gw, f: Filters, now: float) -> dict:
    """Chiamate nel tempo (riuscite e fallite) per il grafico in cima: PULSE_BUCKETS colonne uguali nell'intervallo."""
    start = f.start
    if start is None:
        first = gw.db.one("SELECT MIN(ts) t FROM provider_calls")
        start = min(first["t"], now - 3600.0) if first and first["t"] is not None else now - 3600.0
    span = max(now - start, 60.0)
    step = span / PULSE_BUCKETS
    cw, ca = _call_where(gw, Filters(q=f.q, start=start, model=f.model, agent=f.agent, sid=f.sid))
    buckets = [{"t": start + i * step, "ok": 0, "failed": 0} for i in range(PULSE_BUCKETS)]
    for r in gw.db.query(f"SELECT CAST((c.ts-?)/? AS INTEGER) b, c.ok ok, COUNT(*) n FROM provider_calls c"
                         f" LEFT JOIN sessions s ON s.id=c.session_id WHERE {cw} GROUP BY b, c.ok", (start, step, *ca)):
        b = min(max(r["b"], 0), PULSE_BUCKETS - 1)
        buckets[b]["ok" if r["ok"] else "failed"] += r["n"]
    return {"start": start, "end": now, "step_s": step, "buckets": buckets}


def _call_entry(gw, r) -> dict:
    return {"id": f"c{r['id']}", "type": "call", "ts": r["ts"], "status": "ok" if r["ok"] else "failed",
            "provider": r["provider"], "provider_label": PROVIDER_LABEL.get(r["provider"], r["provider"]), "model": r["model"],
            "key": f"{r['provider']}:{r['model']}", "model_label": _model_label(gw, r["provider"], r["model"]), "stage": r["stage"],
            "agent": r["agent"], "agent_label": AGENT_LABEL.get(r["agent"] or "", (r["agent"] or "").title()) or None,
            "task_id": r["task_id"], "session_id": r["session_id"], "session_title": r["session_title"] or None,
            "seconds": round(r["seconds"], 2) if r["seconds"] is not None else None, "in_tokens": r["in_tokens"],
            "out_tokens": r["out_tokens"], "total_tokens": r["total_tokens"], "http_status": r["http_status"],
            "error": _clip(r["error"]), "error_class": r["error_class"], "error_code": r["error_code"], "attempt": r["attempt"],
            "fallback_from": _key_label(gw, r["fallback_from"]), "is_mock": bool(r["is_mock"]), "usage_source": r["usage_source"]}


def _task_entry(gw, r, now: float) -> dict:
    status = display_status(r["state"], r["wait_reason"])
    group = "todo" if r["state"] in OPEN_STATES else ("failed" if r["state"] == "failed" else "cancelled")
    waiting = r["state"] == "pending" and (r["not_before"] or 0) > now
    return {"id": f"t{r['id']}", "type": "task", "ts": r["updated_at"], "status": status, "status_label": STATUS_LABEL[status],
            "group": group, "task_id": r["id"], "kind": r["kind"], "agent": r["agent"],
            "agent_label": AGENT_LABEL.get(r["agent"] or "", (r["agent"] or "").title()) or None, "session_id": r["session_id"],
            "session_title": r["session_title"] or None, "attempts": r["attempts"], "max_attempts": r["max_attempts"],
            "retry_in_s": round(r["not_before"] - now, 1) if waiting else None, "error": _clip(r["last_error"]),
            "error_code": r["error_code"], "model": r["model"], "model_label": _key_label(gw, r["model"]),
            "created_at": r["created_at"], "started_at": r["started_at"], "finished_at": r["finished_at"]}


CALL_COLS = ("c.id, c.ts, c.session_id, c.provider, c.model, c.stage, c.ok, c.seconds, c.is_mock, c.error, c.task_id, c.agent,"
             " c.error_code, c.in_tokens, c.out_tokens, c.fallback_from, c.attempt, c.http_status, c.total_tokens, c.error_class,"
             " c.usage_source, s.title session_title")


def feed(gw, *, q: str = "", status: str = "all", range_: str = "24h", model: str = "", agent: str = "", sid: str = "",
         limit: int = DEFAULT_LIMIT, per_model: int = 0) -> dict:
    """per_model > 0: invece delle ultime `limit` chiamate, le ultime `per_model` di OGNI modello (vista "per modello": un modello
    poco usato di recente non deve restare vuoto solo perché altri hanno riempito il limite). I task sono comunque tutti."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    if range_ not in RANGES:
        raise ValueError(f"range must be one of {', '.join(RANGES)}")
    limit = max(1, min(int(limit), MAX_LIMIT))
    per_model = max(0, min(int(per_model), 50))
    now = gw.clock()
    span = RANGES[range_]
    f = Filters(q=q.strip()[:200], start=None if span is None else now - span, model=model.strip(), agent=agent.strip(), sid=sid.strip())

    entries: list[dict] = []
    models = _models(gw, f)
    if status in ("all", "ok", "failed"):
        cw, ca = _call_where(gw, f)
        if status != "all":
            cw += " AND c.ok=?"
            ca.append(1 if status == "ok" else 0)
        sql = f"SELECT {CALL_COLS} FROM provider_calls c LEFT JOIN sessions s ON s.id=c.session_id WHERE {cw}"
        if per_model:
            for m in models:
                if f.model and m["key"] != f.model:
                    continue
                for r in gw.db.query(sql + " AND c.provider=? AND c.model=? ORDER BY c.id DESC LIMIT ?", (*ca, m["provider"], m["model"], per_model)):
                    entries.append(_call_entry(gw, r))
        else:
            for r in gw.db.query(sql + " ORDER BY c.id DESC LIMIT ?", (*ca, limit)):
                entries.append(_call_entry(gw, r))
    if status != "ok":
        tw, ta = _task_where(gw, f)
        if status == "failed":
            tw += " AND t.state='failed'"
        elif status == "todo":
            tw += " AND t.state IN ('pending','running')"
        for r in gw.db.query(
                "SELECT t.id, t.session_id, t.kind, t.agent, t.model, t.state, t.wait_reason, t.attempts, t.max_attempts, t.started_at,"
                " t.finished_at, t.error_code, t.last_error, t.not_before, t.created_at, t.updated_at, s.title session_title"
                f" FROM tasks t LEFT JOIN sessions s ON s.id=t.session_id WHERE {tw} ORDER BY t.updated_at DESC, t.id DESC LIMIT ?",
                (*ta, limit)):
            entries.append(_task_entry(gw, r, now))
    entries.sort(key=lambda e: (e["ts"] or 0), reverse=True)
    if not per_model:
        entries = entries[:limit]

    counts = _counts(gw, f)
    shown = counts[status]
    latest = gw.db.one("SELECT MAX(id) m FROM provider_calls")["m"] or 0
    qrow = {r["state"]: r["n"] for r in gw.db.query("SELECT state, COUNT(*) n FROM tasks WHERE state IN ('pending','running','failed') GROUP BY state")}
    waiting = gw.db.one("SELECT COUNT(*) n FROM tasks WHERE state='pending' AND wait_reason IN ('quota','provider') AND not_before>?", (now,))["n"]
    return {"now": now, "range": range_, "status": status, "latest_call_id": latest, "counts": counts,
            "queue": {"running": qrow.get("running", 0), "queued": qrow.get("pending", 0), "waiting": waiting, "failed": qrow.get("failed", 0)},
            "models": models, "pulse": _pulse(gw, f, now), "entries": entries, "total": shown,
            "has_more": False if per_model else shown > len(entries)}
