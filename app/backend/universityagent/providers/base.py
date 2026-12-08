"""Interfacce astratte dei provider: l'applicazione dipende solo da queste, mai da un servizio preciso."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = True, retry_after: float | None = None,
                 retry_after_given: bool = False, quota_scope: str | None = None, http_status: int | None = None,
                 api_status: str | None = None, error_class: str | None = None):
        from ..secrets_store import redact
        super().__init__(redact(message))
        self.retryable, self.retry_after = retryable, retry_after
        self.http_status = http_status                 # stato HTTP della risposta (None = nessuna risposta)
        self.api_status = api_status                   # stato nel corpo dell'errore (Google: UNAVAILABLE, RESOURCE_EXHAUSTED, ...)
        self.error_class = error_class                 # causa già classificata (es. 'timeout'); altrimenti la deduce il Gateway
        self.retry_after_given = retry_after_given    # True: il provider ha indicato lui l'attesa (intestazione o corpo)
        self.quota_scope = quota_scope                 # 'day' | 'minute' | 'window' | None: quale limite ha dato HTTP 429 ('window' = finestra di 4 ore di Router9)


class NetworkBlocked(ProviderError):
    """Pagina di blocco del filtro aziendale: non si ritenta e non si aggira."""

    def __init__(self, message: str):
        super().__init__(message, retryable=False)


class QuotaExhausted(ProviderError):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message, retryable=False, retry_after=retry_after)


@dataclass
class Segment:
    start: float
    end: float
    text: str


@dataclass
class SttResult:
    segments: list[Segment]
    language: str | None = None
    duration_s: float = 0.0
    usage: dict = field(default_factory=dict)


@dataclass
class ChatResult:
    text: str
    in_tokens: int = 0
    out_tokens: int = 0


class SttProvider(ABC):
    is_mock = False

    @abstractmethod
    def transcribe(self, wav_path: str, *, language: str, prompt: str | None = None, start_s: float = 0.0,
                   duration_s: float | None = None) -> SttResult: ...


class ChatProvider(ABC):
    is_mock = False
    supports_vision = False

    @abstractmethod
    def chat(self, messages: list[dict], *, json_mode: bool = False, max_tokens: int = 4000,
             temperature: float = 0.2, images: list[bytes] | None = None) -> ChatResult: ...
