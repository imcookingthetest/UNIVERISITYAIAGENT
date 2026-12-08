"""Provider FINTI (mock). Servono solo a sviluppare e testare. Ogni loro risultato è marcato is_mock nel database
e gli appunti che ne derivano portano l'avviso [MOCK]: non sono mai prove di un provider reale."""
from __future__ import annotations

import json
import os
import re
import time

from .base import ChatProvider, ChatResult, ProviderError, Segment, SttProvider, SttResult


class MockStt(SttProvider):
    is_mock = True

    def __init__(self, reference_text: str = "", words_per_s: float = 2.5, fail_times: int = 0):
        self.words = reference_text.split()
        self.wps, self.fail_times, self.calls = words_per_s, fail_times, 0
        self.delay = float(os.environ.get("UA_MOCK_DELAY_S") or 0)     # solo sviluppo: rallenta la risposta finta per poter osservare l'interfaccia

    def transcribe(self, wav_path, *, language, prompt=None, start_s=0.0, duration_s=None) -> SttResult:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.calls <= self.fail_times:
            raise ProviderError("mock: errore simulato", retryable=True)
        dur = float(duration_s or 0.0)
        first, last = int(start_s * self.wps), int((start_s + dur) * self.wps)
        words = self.words[first:last]
        segs = []
        for i in range(0, len(words), 8):
            part = words[i:i + 8]
            segs.append(Segment(i / self.wps, min(dur, (i + len(part)) / self.wps), " ".join(part)))
        return SttResult(segs, language, dur, {"audio_s": dur})


def default_notes_handler(messages: list[dict]) -> str:
    """Appunti finti ma ben formati: prende le prime parole del testo nuovo e le mette in un blocco."""
    text = messages[-1]["content"]
    m = re.search(r"NEW TRANSCRIPT\n(.*?)\n(?:END TRANSCRIPT|$)", text, re.S)
    chunk = (m.group(1) if m else text)[-400:]
    existing = re.findall(r"\[block:(\w+)\]", text)
    ops = ([{"op": "append", "block_id": existing[-1], "markdown": f"- [MOCK] {chunk[:120]}"}] if existing else
           [{"op": "add", "heading": "Lecture notes [MOCK]", "markdown": f"- [MOCK] {chunk[:120]}"}])
    return json.dumps({"topic": "mock topic", "summary": "mock summary", "ops": ops})


def default_handler(messages: list[dict]) -> str:
    """Risposte finte ben formate per ogni agente, riconosciuto dalle istruzioni di sistema."""
    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    if system.startswith("You analyse"):
        return json.dumps({"description": "[MOCK] image", "text": "", "latex": [], "diagram": "", "uncertain": []})
    if system.startswith("You are the lesson assistant"):
        return "[MOCK] Test answer (not produced by a real model) to: " + messages[-1]["content"][:160]
    if system.startswith("You review"):
        return json.dumps({"findings": []})
    if system.startswith("You fix"):
        m = re.search(r"\[block:(\w+)\]", messages[-1]["content"])
        return json.dumps({"block_id": m.group(1) if m else "new", "heading": "[MOCK] corrected",
                           "markdown": "- [MOCK] corrected text", "resolved": True})
    return default_notes_handler(messages)


class MockChat(ChatProvider):
    is_mock = True
    supports_vision = True

    def __init__(self, handler=default_handler, fail_times: int = 0):
        self.handler, self.fail_times, self.calls = handler, fail_times, 0
        self.delay = float(os.environ.get("UA_MOCK_DELAY_S") or 0)     # solo sviluppo, come per MockStt

    def chat(self, messages, *, json_mode=False, max_tokens=4000, temperature=0.2, images=None) -> ChatResult:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.calls <= self.fail_times:
            raise ProviderError("mock: errore simulato", retryable=True)
        out = self.handler(messages)
        return ChatResult(out, sum(len(m["content"]) for m in messages) // 4, len(out) // 4)
