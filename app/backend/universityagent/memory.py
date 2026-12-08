"""Interfaccia astratta per la memoria universitaria (V2, Obsidian). In V1 esiste solo la versione nulla."""
from __future__ import annotations

from abc import ABC, abstractmethod


class MemoryAdapter(ABC):
    @abstractmethod
    def recall(self, course: str, query: str, limit: int = 5) -> list[str]:
        """Frammenti di lezioni precedenti pertinenti alla richiesta."""

    @abstractmethod
    def store(self, course: str, session_id: str, notes_markdown: str) -> None:
        """Salva gli appunti finali di una lezione."""


class NullMemory(MemoryAdapter):
    """V1: nessuna memoria persistente tra lezioni."""

    def recall(self, course, query, limit=5):
        return []

    def store(self, course, session_id, notes_markdown):
        return None
