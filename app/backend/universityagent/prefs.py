"""Preferenze dell'utente (dispositivo audio, profilo di instradamento, configurazione Custom): file JSON locale, mai chiavi."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path


class Prefs:
    def __init__(self, root: Path):
        self.path = Path(root) / "prefs.json"
        self._lock = threading.RLock()
        self._cache: tuple[tuple[int, int], dict] | None = None     # ((mtime_ns, size), contenuto)

    def load(self) -> dict:
        """Il file viene riletto solo se è cambiato (il gateway lo consulta a ogni chiamata)."""
        try:
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        with self._lock:
            if self._cache and self._cache[0] == stamp:
                return json.loads(json.dumps(self._cache[1]))       # copia: chi chiama può modificarla
        with self._lock:      # la lettura sta sotto lo stesso lucchetto della scrittura: su Windows un lettore aperto fa fallire os.replace
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
            data = data if isinstance(data, dict) else {}
            self._cache = (stamp, data)
        return json.loads(json.dumps(data))

    def get(self, key: str, default=None):
        return self.load().get(key, default)

    def set(self, key: str, value) -> None:
        with self._lock:
            data = self.load()
            data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            for attempt in range(8):               # scrittura atomica: un arresto a metà non lascia un file rotto
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:            # Windows: antivirus o indicizzatore tengono aperto il file per qualche millisecondo
                    if attempt == 7:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            self._cache = None
