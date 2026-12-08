"""Guardia di sicurezza per gli script di questa cartella.

Gli script in `live/` chiamano provider esterni REALI (Cloudflare Workers AI, Gemini, OVH) e consumano quote.
Non passano dal Quota Manager dell'app. Per evitare consumi accidentali partono solo se l'utente li autorizza
esplicitamente, per quella singola esecuzione:

    $env:UA_ALLOW_LIVE_AI = "1"

Senza la variabile lo script termina subito, senza aprire alcuna connessione e senza leggere alcuna chiave.
"""
from __future__ import annotations

import os
import sys

ENV = "UA_ALLOW_LIVE_AI"


def require_opt_in(script: str) -> None:
    if os.environ.get(ENV) == "1":
        return
    sys.stderr.write(
        f"[{script}] Rifiutato: questo script chiama provider AI reali e consuma quota.\n"
        f"Per autorizzarlo in questa esecuzione imposta {ENV}=1 (PowerShell: $env:{ENV} = \"1\").\n"
        "Nessuna richiesta è stata inviata e nessuna chiave è stata letta.\n")
    raise SystemExit(2)
