"""Registrazione continua con salvataggio della lezione intera e blocchi da ~45 s con sovrapposizione ~1,5 s.

Il registratore non chiama mai provider né rete: scrive su disco e al massimo avvisa un callback (protetto da try/except).
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

log = logging.getLogger("universityagent.recorder")


def chunk_plan(total_samples: int, seg: int, overlap: int, min_tail: int) -> list[tuple[int, int, int]]:
    """[(idx, start, end)] in campioni. Il blocco finale parte dal passo successivo e arriva alla fine, se c'è audio nuovo."""
    step = seg - overlap
    plan, k = [], 0
    while k * step + seg <= total_samples:
        plan.append((k, k * step, k * step + seg))
        k += 1
    covered = plan[-1][2] if plan else 0
    if total_samples - covered >= min_tail:
        plan.append((k, k * step, total_samples))
    return plan


class AudioSource(ABC):
    sample_rate: int

    @abstractmethod
    def read(self) -> np.ndarray | None:
        """Blocco int16 mono; array vuoto se non c'è ancora nulla; None a fine sorgente."""

    def stop_input(self) -> None:
        """Smette di produrre nuovo audio; read() continua a restituire quello già in coda, poi None/vuoto."""

    def close(self) -> None: ...


class FileSource(AudioSource):
    """Sorgente da file (test e demo). realtime=False legge alla massima velocità."""

    def __init__(self, path: str, block_s: float = 0.5, realtime: bool = False):
        data, sr = sf.read(path, dtype="int16", always_2d=True)
        self.data, self.sample_rate = data[:, 0], sr
        self.block, self.realtime, self.pos = int(block_s * sr), realtime, 0
        self.block_s = block_s

    def read(self):
        if self.pos >= len(self.data):
            return None
        out = self.data[self.pos:self.pos + self.block]
        self.pos += self.block
        if self.realtime:
            time.sleep(self.block_s)
        return out


class MicSource(AudioSource):
    def __init__(self, sample_rate: int = 16000, device=None):
        import sounddevice as sd
        self.sample_rate = sample_rate
        self.q: queue.Queue = queue.Queue()
        self.stream = sd.InputStream(samplerate=sample_rate, channels=1, dtype="int16", device=device,
                                     callback=lambda indata, frames, t, status: self.q.put(indata[:, 0].copy()))
        self.stream.start()

    def read(self):
        try:
            return self.q.get(timeout=0.5)
        except queue.Empty:
            return np.empty(0, dtype=np.int16)

    def stop_input(self):
        try:
            self.stream.stop()
        except Exception:
            pass

    def close(self):
        self.stop_input()
        try:
            self.stream.close()
        except Exception:
            pass


def mic_level(seconds: float = 1.0, sample_rate: int = 16000, device=None) -> float:
    """Controllo microfono: livello di picco 0-1 su un breve campione (non registra su disco)."""
    import sounddevice as sd
    data = sd.rec(int(seconds * sample_rate), samplerate=sample_rate, channels=1, dtype="int16", device=device)
    sd.wait()
    return float(np.abs(data).max()) / 32768.0


class Recorder:
    def __init__(self, source: AudioSource, full_wav: Path, chunk_dir: Path, on_chunk: Callable[[int, float, float, str], None],
                 segment_s: float = 45.0, overlap_s: float = 1.5, start_index: int = 0):
        self.src, self.full_wav, self.chunk_dir, self.on_chunk = source, Path(full_wav), Path(chunk_dir), on_chunk
        sr = source.sample_rate
        self.sr, self.seg, self.ov = sr, int(segment_s * sr), int(overlap_s * sr)
        self.step = self.seg - self.ov
        self.k = start_index
        self.pending = np.empty(0, dtype=np.int16)
        self.pending_start = 0
        self.total = 0
        self.error: str | None = None
        self._peak = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.full_wav.parent.mkdir(parents=True, exist_ok=True)
        self.chunk_dir.mkdir(parents=True, exist_ok=True)

    @property
    def seconds(self) -> float:
        return self.total / self.sr

    def take_level(self) -> float:
        """Picco (0-1) dell'audio realmente registrato dall'ultima chiamata."""
        p, self._peak = self._peak, 0.0
        return p

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def _emit(self, idx: int, start: int, end: int) -> None:
        a, b = start - self.pending_start, end - self.pending_start
        path = self.chunk_dir / f"chunk_{idx:05d}.wav"
        sf.write(str(path), self.pending[a:b], self.sr, subtype="PCM_16")
        try:
            self.on_chunk(idx, start / self.sr, end / self.sr, str(path))
        except Exception:  # un errore a valle non deve mai fermare la registrazione
            log.exception("on_chunk fallito per il blocco %d", idx)

    def _run(self) -> None:
        try:
            with sf.SoundFile(str(self.full_wav), mode="w", samplerate=self.sr, channels=1, subtype="PCM_16") as out:
                last_flush = time.time()
                stopping = False
                while True:
                    if self._stop.is_set() and not stopping:
                        stopping = True
                        self.src.stop_input()       # microfono: niente nuovo audio, si svuota solo la coda
                    block = self.src.read()
                    if block is None or (self._stop.is_set() and len(block) == 0):
                        break
                    if len(block):
                        self._peak = max(self._peak, float(np.abs(block).max()) / 32768.0)     # solo per l'indicatore di livello
                        out.write(block)
                        self.pending = np.concatenate([self.pending, block])
                        self.total += len(block)
                        while self.k * self.step + self.seg <= self.total:
                            self._emit(self.k, self.k * self.step, self.k * self.step + self.seg)
                            self.k += 1
                            drop = self.k * self.step - self.pending_start
                            self.pending, self.pending_start = self.pending[drop:], self.pending_start + drop
                    if time.time() - last_flush > 2:
                        out.flush()
                        last_flush = time.time()
                    if self._stop.is_set() and isinstance(self.src, FileSource):
                        break
                out.flush()
                covered = (self.k - 1) * self.step + self.seg if self.k > 0 else 0
                if self.total - covered >= int(0.5 * self.sr):
                    self._emit(self.k, self.k * self.step, self.total)
                    self.k += 1
        except Exception as exc:  # disco pieno, microfono scollegato...
            self.error = f"{type(exc).__name__}: {exc}"
            log.exception("registrazione interrotta")
        finally:
            try:
                self.src.close()
            except Exception:
                pass


def rechunk_from_full(full_wav: Path, chunk_dir: Path, existing: set[int], on_chunk, segment_s=45.0, overlap_s=1.5) -> int:
    """Recupero dopo un arresto brusco: ricostruisce dal file intero i blocchi che mancano. Ritorna quanti ne ha creati."""
    data, sr = sf.read(str(full_wav), dtype="int16", always_2d=True)
    mono = data[:, 0]
    created = 0
    chunk_dir.mkdir(parents=True, exist_ok=True)
    for idx, a, b in chunk_plan(len(mono), int(segment_s * sr), int(overlap_s * sr), int(0.5 * sr)):
        if idx in existing:
            continue
        path = chunk_dir / f"chunk_{idx:05d}.wav"
        sf.write(str(path), mono[a:b], sr, subtype="PCM_16")
        on_chunk(idx, a / sr, b / sr, str(path))
        created += 1
    return created
