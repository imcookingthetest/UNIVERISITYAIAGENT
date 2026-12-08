"""Chiavi API: solo Windows Credential Manager (keyring). Mai in file, mai nei log.

`redact()` toglie i valori delle chiavi (e le loro parti, es. ACCOUNT_ID e TOKEN di Cloudflare) da qualsiasi testo
prima che finisca nel database, negli eventi o nei messaggi d'errore.
"""
from __future__ import annotations

import os
import re
import time

SERVICE = "UniversityAgent"
KNOWN_NAMES = ("cloudflare", "gemini", "blazeapi", "bazaarlink", "router9")
CLOUDFLARE_FORMAT = re.compile(r"^[0-9a-fA-F]{32}:[A-Za-z0-9_\-\.]{20,}$")

_cache: dict = {"at": 0.0, "fragments": ()}


# Cloudflare: Account ID e token stanno in due voci SEPARATE del Credential Manager. La voce unica "cloudflare"
# (ACCOUNT_ID:TOKEN) è il formato delle versioni precedenti: si legge ancora e si converte con migrate_legacy().
CF_ACCOUNT = "cloudflare_account_id"
CF_TOKEN = "cloudflare_token"
_RAW_NAMES = ("cloudflare", CF_ACCOUNT, CF_TOKEN, "gemini", "blazeapi", "bazaarlink", "router9")


def _raw_get(name: str) -> str | None:
    try:
        import keyring
        return keyring.get_password(SERVICE, name)
    except Exception:
        return None


def _raw_delete(name: str) -> None:
    try:
        import keyring
        keyring.delete_password(SERVICE, name)
    except Exception:
        pass            # voce assente o già cancellata


def get_secret(name: str) -> str | None:
    """Valore da usare nelle chiamate. Per 'cloudflare' è 'ACCOUNT_ID:TOKEN' (ricomposto, mai salvato così)."""
    env = os.environ.get(f"UA_SECRET_{name.upper()}")  # per test locali; non salvare chiavi vere nell'ambiente
    if env:
        return env
    if name == "cloudflare":
        account, token = _raw_get(CF_ACCOUNT), _raw_get(CF_TOKEN)
        if account and token:
            return f"{account}:{token}"
    return _raw_get(name)


def cloudflare_account_id() -> str | None:
    """Solo l'Account ID (non il token): serve a contare la quota per account."""
    env = os.environ.get("UA_SECRET_CLOUDFLARE")
    if env and ":" in env:
        return env.split(":", 1)[0]
    account = _raw_get(CF_ACCOUNT)
    if account:
        return account
    legacy = _raw_get("cloudflare")
    return legacy.split(":", 1)[0] if legacy and ":" in legacy else None


def set_secret(name: str, value: str) -> None:
    import keyring
    try:
        if name == "cloudflare":
            account, token = value.split(":", 1)
            keyring.set_password(SERVICE, CF_ACCOUNT, account)
            keyring.set_password(SERVICE, CF_TOKEN, token)
            if _raw_get(CF_ACCOUNT) == account and _raw_get(CF_TOKEN) == token:
                _raw_delete("cloudflare")      # tolta la voce unica solo dopo aver riletto le due nuove
        else:
            keyring.set_password(SERVICE, name, value)
    finally:
        _cache["at"] = 0.0


def delete_secret(name: str) -> None:
    try:
        for raw in (("cloudflare", CF_ACCOUNT, CF_TOKEN) if name == "cloudflare" else (name,)):
            _raw_delete(raw)
    finally:
        _cache["at"] = 0.0


def migrate_legacy() -> bool:
    """Converte la voce unica 'cloudflare' nelle due voci separate. Idempotente. True se ha convertito."""
    legacy = _raw_get("cloudflare")
    if not legacy or ":" not in legacy or (_raw_get(CF_ACCOUNT) and _raw_get(CF_TOKEN)):
        return False
    try:
        set_secret("cloudflare", legacy)
    except Exception:
        return False
    return not _raw_get("cloudflare")


def validate(name: str, value: str) -> str | None:
    """Messaggio d'errore leggibile se il formato è sbagliato (il valore non viene mai ripetuto)."""
    if name == "cloudflare" and not CLOUDFLARE_FORMAT.match(value):
        return "Cloudflare needs the Account ID (32 hex characters) and an API token"
    if name == "gemini" and (len(value) < 20 or any(c.isspace() for c in value)):
        return "This does not look like a Google AI Studio API key"
    if name == "blazeapi" and (not value.startswith("blaze-") or len(value) < 16 or any(c.isspace() for c in value)):
        return "This does not look like a BlazeAPI API key (it starts with blaze-)"
    if name == "bazaarlink" and (len(value) < 16 or any(c.isspace() for c in value)):
        return "This does not look like an API key"
    if name == "router9" and (not value.startswith("sk-r9k-") or len(value) < 16 or any(c.isspace() for c in value)):
        return "This does not look like a Router9 API key (it starts with sk-r9k-)"
    return None


def _fragments() -> tuple[str, ...]:
    now = time.monotonic()
    if now - _cache["at"] > 30:
        frags: set[str] = set()
        for n in KNOWN_NAMES:
            v = get_secret(n)
            if v:
                frags.add(v)
                frags.update(p for p in v.split(":") if len(p) >= 8)
        _cache["fragments"] = tuple(sorted(frags, key=len, reverse=True))
        _cache["at"] = now
    return _cache["fragments"]


def redact(text: str | None) -> str | None:
    if not text:
        return text
    for f in _fragments():
        if f in text:
            text = text.replace(f, "***")
    return text
