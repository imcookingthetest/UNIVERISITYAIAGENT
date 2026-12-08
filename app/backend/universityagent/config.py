"""Percorsi, impostazioni e caricamento della configurazione dei provider (nessuna chiave qui)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CONFIG_PATH = REPO / "config" / "app_providers.json"


def data_dir() -> Path:
    """Dati dell'utente: fuori dal repository, in %LOCALAPPDATA%\\UniversityAgent\\data (o UA_DATA_DIR)."""
    base = os.environ.get("UA_DATA_DIR")
    path = Path(base) if base else Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "UniversityAgent" / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Settings:
    segment_s: float = 45.0          # lunghezza dei blocchi audio
    overlap_s: float = 1.5           # sovrapposizione tra blocchi consecutivi
    sample_rate: int = 16000
    notes_interval_s: float = 420.0  # aggiornamento appunti ogni ~7 minuti
    notes_early_min_s: float = 120.0  # aggiornamento anticipato su un evento importante, ma non prima di 2 minuti dall'ultimo
    photo_stage_s: float = 10.0      # una foto aggiunta resta modificabile (togli/sostituisci) per questi secondi, poi va all'analisi
    note_language: str = "en"       # lingua degli appunti e della trascrizione (da confermare dall'utente)
    data_mode: str = "synthetic"     # "synthetic": solo dati di prova; "real": solo provider con real_data_allowed
    allow_mock: bool = False         # i mock entrano nelle catene solo se esplicitamente abilitati
    context_chars: int = 24000       # budget del contesto inviato al Writing Agent
    max_attempts: int = 5
    lease_s: float = 600.0
    workers: int = 3                 # worker paralleli dell'orchestratore (limiti per agente in registry.AGENTS)
    quality_every_rounds: int = 3    # revisione durante la lezione ogni N giri di appunti (0 = solo a fine lezione)
    review_timeout_s: float = 900.0  # dopo questo tempo la lezione si chiude anche se la revisione finale non è riuscita
    max_corrections: int = 5         # correzioni mirate al massimo per ogni revisione

    @classmethod
    def from_env(cls) -> "Settings":
        s = cls()
        s.allow_mock = os.environ.get("UA_ALLOW_MOCK") == "1"
        s.data_mode = os.environ.get("UA_DATA_MODE", s.data_mode)
        s.note_language = "en"   # V1: il prodotto è solo in inglese, nessuna scelta di lingua
        s.notes_interval_s = float(os.environ.get("UA_NOTES_INTERVAL", s.notes_interval_s))
        return s


def load_provider_config(path: Path | None = None) -> dict:
    return json.loads((path or CONFIG_PATH).read_text(encoding="utf-8"))
