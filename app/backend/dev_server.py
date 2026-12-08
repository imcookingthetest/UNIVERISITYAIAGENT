"""Backend di sviluppo su porta fissa (per provare l'interfaccia in un browser). Uso:
UA_API_TOKEN=devtoken UA_ALLOW_MOCK=1 UA_DATA_DIR=<cartella di prova> python dev_server.py [porta]"""
import sys

import uvicorn

from universityagent.api import create_app

uvicorn.run(create_app(), host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8765, log_level="warning")
