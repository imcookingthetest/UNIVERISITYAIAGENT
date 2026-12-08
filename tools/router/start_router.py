"""Avvia FreeLLMAPI (versione fissata v0.16.57) raggiungibile solo da questo computer.

Prima di partire riapplica l'elenco dei provider ammessi. Ctrl+C per fermarlo.
Nessuna chiave in questo file: le chiavi si inseriscono nella pagina del router.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE = ROOT / "runtime" / "node" / "node.exe"
SERVER = ROOT / "runtime" / "freellmapi" / "server"


def main() -> int:
    if not NODE.exists() or not (SERVER / "dist" / "index.js").exists():
        print("Router non installato: mancano runtime\\node o runtime\\freellmapi\\server\\dist.")
        return 2
    # Database e chiavi cifrate stanno fuori dalla cartella di progetto.
    data = Path(os.environ["LOCALAPPDATA"]) / "UniversityAgent" / "freellmapi"
    data.mkdir(parents=True, exist_ok=True)
    if (data / "freeapi.db").exists():
        lock = subprocess.run([sys.executable, str(ROOT / "tools" / "router" / "lock_down_router.py")])
        if lock.returncode:
            print("Elenco dei provider non applicato: il router non viene avviato.")
            return lock.returncode
    env = dict(
        os.environ,
        HOST="127.0.0.1",                      # mai esposto sulla rete
        PORT="3001",
        ALLOWED_HOSTS="localhost",
        FREEAPI_DB_PATH=str(data / "freeapi.db"),
        FREEAPI_DB_DIR_HARDENING="1",
        RESPONSE_CACHE="false",                # niente risposte salvate o riusate
        FREELLMAPI_COMPRESSION="off",          # i prompt non vengono alterati
        FREELLMAPI_CONTEXT_HANDOFF="off",
        FREELLMAPI_INJECT_SYSTEM_DATE="off",
        FREELLMAPI_UPDATE_CHECK="off",         # versione fissata
        IMAGE_NORMALIZE="off",                 # le immagini di test restano intatte
        REQUEST_ANALYTICS_LOG_CLIENT="false",
        CLOUDFLARE_DAILY_NEURON_CAP="8000",    # margine sotto i 10.000 gratuiti
    )
    print("Router su http://localhost:3001  (Ctrl+C per fermarlo)", flush=True)
    try:
        return subprocess.call([str(NODE), "dist/index.js"], cwd=SERVER, env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
