"""Avvio del backend per l'app desktop: sceglie una porta libera su 127.0.0.1, stampa 'UA_READY <porta>' ed esegue uvicorn."""
from __future__ import annotations

import socket
import sys

import uvicorn

from .api import create_app


def main() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    api = create_app()
    print(f"UA_READY {port}", flush=True)
    uvicorn.run(api, host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
