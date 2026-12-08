"""Controlli delle chiavi SENZA inferenza: non consumano Neurons né richieste di generazione.

- Cloudflare: verifica del token (/user/tokens/verify o /accounts/{id}/tokens/verify) e ricerca dei modelli nel catalogo
  dell'account (/ai/models/search), così gli identificativi si confermano sul servizio reale.
- Gemini: elenco dei modelli (GET /v1beta/models), con metodi supportati e limiti di token.
I risultati non contengono mai la chiave.
"""
from __future__ import annotations

import requests

from ..secrets_store import get_secret, redact
from .gate import BillingGateClosed, MESSAGE, assert_gemini_allowed, guarded_session

CF = "https://api.cloudflare.com/client/v4"
GEMINI = "https://generativelanguage.googleapis.com/v1beta"


def _s() -> requests.Session:
    return guarded_session()


def check_cloudflare(models: list[str] | None = None, timeout: float = 30.0) -> dict:
    cred = get_secret("cloudflare")
    if not cred or ":" not in cred:
        return {"ok": False, "detail": "No Cloudflare credential (Account ID and token) stored"}
    account, token = cred.split(":", 1)
    h = {"Authorization": f"Bearer {token}"}
    out: dict = {"ok": False, "token_status": None, "models": {}}
    try:
        for url in (f"{CF}/user/tokens/verify", f"{CF}/accounts/{account}/tokens/verify"):
            r = _s().get(url, headers=h, timeout=timeout)
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if r.status_code == 200 and body.get("success"):
                out["token_status"] = (body.get("result") or {}).get("status")
                out["token_kind"] = "user" if "/user/" in url else "account"
                break
            out["verify_http"] = r.status_code
        if out["token_status"] != "active":
            out["detail"] = "Cloudflare did not confirm the token as active"
            return out
        for m in models or []:
            r = _s().get(f"{CF}/accounts/{account}/ai/models/search", headers=h,
                         params={"search": m.split("/")[-1]}, timeout=timeout)
            if r.status_code != 200:
                out["models"][m] = {"found": None, "http": r.status_code}
                continue
            hits = [x for x in (r.json().get("result") or []) if x.get("name") == m]
            out["models"][m] = {"found": bool(hits),
                                "task": (hits[0].get("task") or {}).get("name") if hits else None,
                                "properties": {p.get("property_id"): p.get("value") for p in (hits[0].get("properties") or [])}
                                if hits else {}}
        out["ok"] = True
        out["detail"] = "Token active"
    except requests.RequestException as exc:
        out["detail"] = f"network: {type(exc).__name__}"
    out["detail"] = redact(out.get("detail"))
    return out


def check_gemini(timeout: float = 30.0) -> dict:
    key = get_secret("gemini")
    if not key:
        return {"ok": False, "detail": "No Gemini key stored"}
    try:
        assert_gemini_allowed()      # nemmeno il controllo della chiave parte a cancello chiuso
    except BillingGateClosed:
        return {"ok": False, "gate_closed": True, "detail": MESSAGE + ". No request was sent to Google."}
    try:
        models, page = [], None
        for _ in range(10):
            params = {"pageSize": 1000}
            if page:
                params["pageToken"] = page
            r = _s().get(f"{GEMINI}/models", headers={"x-goog-api-key": key}, params=params, timeout=timeout)
            if r.status_code != 200:
                return {"ok": False, "http": r.status_code, "detail": redact(r.text[:300])}
            body = r.json()
            models += body.get("models") or []
            page = body.get("nextPageToken")
            if not page:
                break
    except requests.RequestException as exc:
        return {"ok": False, "detail": f"network: {type(exc).__name__}"}
    return {"ok": True, "detail": f"{len(models)} models visible to this key",
            "models": {m["name"].removeprefix("models/"): {
                "methods": m.get("supportedGenerationMethods", []),
                "input_token_limit": m.get("inputTokenLimit"), "output_token_limit": m.get("outputTokenLimit"),
                "display_name": m.get("displayName")} for m in models}}
