"""Cancello di sicurezza centrale per Gemini, FAIL-CLOSED.

Perché esiste: il progetto Google AI Studio dell'utente risulta nel livello gratuito ma è collegato a un account di
fatturazione (in errore). Finché l'utente non ha creato/scelto a mano un progetto SENZA fatturazione e non lo ha
dichiarato qui, nessuna richiesta verso Gemini deve partire, da nessun componente.

Come funziona:
- Stato predefinito: CHIUSO. File mancante, illeggibile o in un formato inatteso = chiuso.
- Una chiave API valida in Settings NON apre il cancello. Lo apre solo la dichiarazione esplicita dell'utente
  (`open_gate`), legata all'impronta (hash) della chiave in uso: se la chiave cambia il cancello si richiude da solo.
- La dichiarazione scade dopo ATTESTATION_MAX_AGE_DAYS giorni, per ripetere la verifica nel pannello di AI Studio.
- Il controllo è in quattro punti indipendenti, così nessun percorso lo aggira:
  1. router (`Gateway.why_unusable`): il modello non entra mai in nessuna catena;
  2. creazione dell'adapter nel Gateway;
  3. i due adapter (`GeminiChat`, `GeminiStt`), anche se usati direttamente da uno script;
  4. la sessione HTTP (`guarded_session`): qualsiasi richiesta verso generativelanguage.googleapis.com, controlli della
     chiave inclusi (ListModels), viene rifiutata a chiuso.
- Questo modulo non modifica e non legge la fatturazione di Google: non può saperlo. Si basa sulla verifica manuale.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .base import ProviderError

GEMINI_HOSTS = ("generativelanguage.googleapis.com",)
MESSAGE = "Gemini unavailable – billing verification required"
CONFIRM_PHRASE = "NO BILLING ACCOUNT IS LINKED TO THIS PROJECT"
ATTESTATION_MAX_AGE_DAYS = 30

_lock = threading.Lock()
_path_override: Path | None = None


class BillingGateClosed(ProviderError):
    """Richiesta verso Gemini rifiutata dal cancello di fatturazione. Mai ritentata."""

    def __init__(self, reason: str = "billing_verification_required"):
        super().__init__(MESSAGE, retryable=False)
        self.reason = reason


def configure(path: str | Path | None) -> None:
    """Per i test e per l'avvio: percorso del file di stato (None = predefinito nella cartella dati dell'utente)."""
    global _path_override
    _path_override = Path(path) if path else None


def state_path() -> Path:
    if _path_override is not None:
        return _path_override
    base = os.environ.get("UA_DATA_DIR")
    root = Path(base) if base else Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "UniversityAgent" / "data"
    return root / "provider_gates.json"


def key_fingerprint(key: str | None) -> str | None:
    """Impronta non reversibile della chiave (per accorgersi che è cambiata). Mai la chiave."""
    return hashlib.sha256(("ua-gate:" + key).encode()).hexdigest()[:16] if key else None


def _read() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _current_key() -> str | None:
    from ..secrets_store import get_secret
    return get_secret("gemini")


def status(now: float | None = None) -> dict:
    """{'open': bool, 'reason': codice, 'message': testo per l'interfaccia, ...}. In caso di dubbio: chiuso."""
    now = time.time() if now is None else now
    closed = {"open": False, "message": MESSAGE, "project": None, "attested_at": None}
    try:
        entry = _read().get("gemini")
        if not isinstance(entry, dict) or entry.get("state") != "open":
            return {**closed, "reason": "billing_verification_required"}
        out = {**closed, "project": entry.get("project"), "attested_at": entry.get("attested_at")}
        key = _current_key()
        if not key:
            return {**out, "reason": "no_key"}
        if entry.get("key_fp") != key_fingerprint(key):
            return {**out, "reason": "key_changed"}
        at = entry.get("attested_at")
        if not isinstance(at, (int, float)) or now - at > ATTESTATION_MAX_AGE_DAYS * 86400 or at > now + 300:
            return {**out, "reason": "attestation_expired"}
        return {"open": True, "reason": "attested", "message": "Gemini enabled by your billing verification",
                "project": entry.get("project"), "attested_at": at,
                "expires_at": at + ATTESTATION_MAX_AGE_DAYS * 86400}
    except Exception:   # qualunque imprevisto = chiuso
        return {**closed, "reason": "gate_error"}


def is_open() -> bool:
    return bool(status()["open"])


def assert_gemini_allowed() -> None:
    st = status()
    if not st["open"]:
        raise BillingGateClosed(st["reason"])


def open_gate(project: str, confirm: str) -> dict:
    """Dichiarazione dell'utente: il progetto Google di QUESTA chiave non ha un account di fatturazione collegato."""
    if confirm.strip() != CONFIRM_PHRASE:
        raise ValueError("The confirmation sentence does not match")
    project = project.strip()
    if not project:
        raise ValueError("Enter the name of the Google project you verified")
    key = _current_key()
    if not key:
        raise ValueError("Store the Gemini key first: the declaration is tied to that key")
    with _lock:
        data = _read()
        data["gemini"] = {"state": "open", "project": project[:120], "key_fp": key_fingerprint(key),
                          "attested_at": time.time()}
        _write(data)
    return status()


def close_gate() -> dict:
    with _lock:
        data = _read()
        data["gemini"] = {"state": "closed", "closed_at": time.time()}
        _write(data)
    return status()


def mark_rejected(provider: str, secret: str | None) -> None:
    """Il provider ha risposto 401/403: quella credenziale non si usa più finché non viene sostituita in Settings
    (nessuna richiesta ripetuta con una chiave revocata o non valida). Si salva solo l'impronta."""
    fp = key_fingerprint(secret)
    if not fp:
        return
    with _lock:
        data = _read()
        data.setdefault("rejected_credentials", {})[provider] = fp
        _write(data)


def is_rejected(provider: str, secret: str | None) -> bool:
    fp = key_fingerprint(secret)
    return bool(fp) and (_read().get("rejected_credentials") or {}).get(provider) == fp


def _write(data: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def is_gemini_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in GEMINI_HOSTS)


class GuardedSession(requests.Session):
    """Sessione HTTP usata da tutti gli adapter: rifiuta qualsiasi richiesta verso Gemini a cancello chiuso."""

    def request(self, method, url, *args, **kwargs):
        if is_gemini_url(str(url)):
            assert_gemini_allowed()
        return super().request(method, url, *args, **kwargs)


def guarded_session() -> requests.Session:
    s = GuardedSession()
    s.trust_env = False     # nessun proxy implicito: il traffico segue la rete del PC senza deviazioni nostre
    return s
