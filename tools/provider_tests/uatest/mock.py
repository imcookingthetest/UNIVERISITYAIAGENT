"""Finto router e finto Wit.ai per la prova a secco. Le risposte sono inventate di proposito."""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORDS = "this is a mock transcription used only to check that the test scripts work end to end"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _reply(self, status: int, body: str, headers: dict | None = None):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.startswith("/dictation"):
            parts = [{"type": "PARTIAL_TRANSCRIPTION", "text": "this is"},
                     {"type": "FINAL_TRANSCRIPTION", "is_final": True, "text": WORDS}]
            return self._reply(200, "\r\n".join(json.dumps(p, indent=1) for p in parts))
        if self.path == "/v1/audio/transcriptions":
            match = re.search(rb'name="model"\r\n\r\n([^\r]+)', body)
            model = match.group(1).decode() if match else ""
            platform = "cloudflare" if model.startswith("@cf") else "groq"
            return self._reply(200, json.dumps({"text": WORDS, "segments": []}),
                               {"X-Provider": platform, "X-Model": model})
        if self.path == "/v1/chat/completions":
            request = json.loads(body)
            model = request["model"]
            platform = "cloudflare" if model.startswith("@cf") else "groq"
            if isinstance(request["messages"][0]["content"], list):
                answer = {"text": "mock", "formulas_latex": [], "description": "mock", "uncertain": ["mock"]}
            else:
                answer = {"operations": [{"op": "append_block", "type": "explanation", "title": "Mock",
                                          "content": "Mock note with $x^2$.", "sources": ["S001"],
                                          "uncertainty": None}], "summary": "mock", "topic": "mock"}
            reply = {"choices": [{"message": {"role": "assistant", "content": json.dumps(answer)},
                                  "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 100, "completion_tokens": 50}}
            return self._reply(200, json.dumps(reply), {"X-Routed-Via": f"{platform}/{model}"})
        return self._reply(404, "{}")


def start() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"
