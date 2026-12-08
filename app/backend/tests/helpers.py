"""Strumenti di test. Tutto ciò che usa MockStt/MockChat è un test CON FINTI provider: non prova nessun provider reale."""
from __future__ import annotations

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import soundfile as sf

from universityagent.config import Settings, load_provider_config
from universityagent.providers.mock import MockChat, MockStt
from universityagent.runtime import build_app

SR = 16000
REFERENCE = " ".join(f"w{i}" for i in range(2000))   # parole uniche: ogni duplicato si nota


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def add_session(db, sid: str = "s", state: str = "processing") -> str:
    """Dal 2026-12-02 (migrazione 6) i task puntano a una lezione vera: i test di coda ne creano una."""
    db.execute("INSERT OR IGNORE INTO sessions(id,title,state) VALUES(?,?,?)", (sid, "t", state))
    return sid


def tone(path: Path, seconds: float) -> Path:
    t = np.arange(int(seconds * SR)) / SR
    sf.write(str(path), (0.2 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16), SR, subtype="PCM_16")
    return path


def make_app(tmp: Path, *, stt: MockStt | None = None, chat: MockChat | None = None, clock: Clock | None = None,
             cfg: dict | None = None, secrets=lambda name: None, settings: Settings | None = None, overrides=None):
    clock = clock or Clock()
    settings = settings or Settings(allow_mock=True)
    ov = {("mock", "mock-stt"): stt or MockStt(REFERENCE), ("mock", "mock-chat"): chat or MockChat()}
    ov.update(overrides or {})
    app = build_app(tmp / "data", settings, cfg or copy.deepcopy(load_provider_config()), secrets, ov, clock, clock.sleep)
    return app, clock


def mock_only_cfg() -> dict:
    cfg = copy.deepcopy(load_provider_config())
    cfg["stage_chains"] = {k: [x for x in v if x.startswith("mock:")] for k, v in cfg["stage_chains"].items()}
    cfg["default_profile"] = "recommended"     # i test regolano le catene per stadio; 'best' ha catene per agente (test_phase5)
    return cfg


class FakeServer:
    """Server HTTP locale che finge un endpoint: serve solo a provare il parsing degli adapter."""

    def __init__(self, status: int = 200, body: str | dict = "", ctype: str = "application/json", headers: dict | None = None,
                 get_routes: dict | None = None):
        """get_routes: {percorso: (stato, corpo)} per le richieste GET (es. l'endpoint di fatturazione di Router9)."""
        outer = self
        self.requests: list[dict] = []
        self.get_requests: list[dict] = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.get_requests.append({"path": self.path, "auth": self.headers.get("authorization")})
                st, payload = (get_routes or {}).get(self.path.split("?")[0], (404, {"error": "not found"}))
                data = (json.dumps(payload) if isinstance(payload, (dict, list)) else str(payload)).encode()
                self.send_response(st)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("content-length", 0))
                outer.requests.append({"path": self.path, "auth": self.headers.get("authorization"),
                                       "body": self.rfile.read(n)})
                data = (json.dumps(body) if isinstance(body, dict) else body).encode()
                self.send_response(status)
                self.send_header("content-type", ctype)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
