"""Contratti dati tra gli agenti (schemi tipizzati e validati).

Ogni passaggio di consegne tra agenti usa uno di questi modelli: l'output di un modello linguistico viene SEMPRE
validato qui prima di essere usato; se non è valido il task fallisce in modo esplicito (mai dati a metà).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

__all__ = ["ValidationError", "TranscriptSegmentOut", "AudioResult", "VisualEvidence", "DocumentPart", "DocumentEvidence",
           "NoteOp", "NotesPatch", "QualityFinding", "QualityReport", "CorrectionPatch", "TaskTrace", "ContextBundle",
           "FormulaEntry", "UncertaintyEntry", "AGENT_CONTRACTS"]


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


# ---------------------------------------------------------------- Audio Agent
class TranscriptSegmentOut(_Lenient):
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    text: str


class AudioResult(_Lenient):
    """Uscita dell'Audio Agent per un blocco: tempi assoluti nella lezione, riferimento al blocco sorgente."""
    session_id: str
    chunk_idx: int = Field(ge=0)
    source_ref: str                       # es. "audio:<sid>:12"
    segments: list[TranscriptSegmentOut]
    status: Literal["done", "failed"]
    provider: str | None = None
    model: str | None = None
    uncertain: list[str] = []             # es. "no speech detected", "possible truncation"


# ---------------------------------------------------------------- Vision Agent
class VisualEvidence(_Lenient):
    description: str = ""
    text: str = ""
    latex: list[str] = []
    diagram: str = ""
    uncertain: list[str] = []

    @field_validator("latex", "uncertain", mode="before")
    @classmethod
    def _as_list(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            return [v] if v.strip() else []
        return [str(x) for x in v]

    @field_validator("description", "text", "diagram", mode="before")
    @classmethod
    def _as_text(cls, v):
        if isinstance(v, list):
            return "\n".join(str(x) for x in v)
        return "" if v is None else str(v)


# ---------------------------------------------------------------- Document Agent
class DocumentPart(_Lenient):
    ref: str                              # "page 3" / "slide 12"
    text: str


class DocumentEvidence(_Lenient):
    material_id: int
    name: str
    kind: Literal["pdf", "pptx", "image"]
    parts: list[DocumentPart]
    method: Literal["deterministic", "vision"]


# ---------------------------------------------------------------- Writing Agent -> Note Applier
class NoteOp(_Lenient):
    op: Literal["add", "append", "update"]
    block_id: str | None = None
    heading: str | None = Field(default=None, max_length=200)
    markdown: str = ""                    # testo semplice (compatibile); oppure `elements`
    elements: list[dict] | None = None    # elementi tipizzati (richnotes.py): validati uno per uno dal Note Applier
    uncertain: bool = False
    sources: list[str] = []               # es. "t:03:10", "img:5", "doc:2/slide 12"

    @field_validator("sources", mode="before")
    @classmethod
    def _sources(cls, v):
        return [str(x) for x in v][:20] if isinstance(v, list) else []

    def check(self) -> None:
        if self.op == "add" and not (self.heading or "").strip():
            raise ValueError("'add' richiede un titolo")
        if self.op in ("append", "update") and not self.block_id:
            raise ValueError(f"'{self.op}' richiede block_id")
        if not self.markdown.strip() and not self.elements:
            raise ValueError("an op needs 'markdown' or 'elements'")


class FormulaEntry(_Lenient):
    """Voce del registro delle formule: formule già scritte negli appunti (per mantenere lo stesso simbolismo)."""
    block_id: str
    latex: str = Field(max_length=400)
    label: str | None = Field(default=None, max_length=80)


class UncertaintyEntry(_Lenient):
    """Passaggio ancora incerto: blocco marcato incerto, elemento 'uncertainty' o dubbio segnalato dal Vision Agent."""
    source: str = Field(max_length=60)    # "block:<id>" | "img:<id>"
    text: str = Field(max_length=300)


class ContextBundle(_Lenient):
    """INPUT del Writing Agent: tutto ciò che sa del momento, con limiti espliciti (la lezione dura ore, il contesto no).
    Ingressi di Audio (trascrizione con tempi), Vision (foto) e Document (materiali) arrivano già riuniti, ognuno con il
    proprio ID fonte: t:MM:SS · img:N · doc:N/parte."""
    topic: str = ""
    summary: str = Field(default="", max_length=3000)                 # sintesi progressiva della lezione fin qui
    outline: str = ""                                                  # blocchi già scritti (id e titolo) + coda dell'ultimo
    transcript: str = ""                                               # trascrizione NUOVA con tempi [MM:SS]
    materials: str = ""
    images: str = ""
    terms: str = ""
    formulas: list[FormulaEntry] = Field(default_factory=list, max_length=30)
    uncertainties: list[UncertaintyEntry] = Field(default_factory=list, max_length=15)
    last_chunk: int = Field(ge=-1)
    has_more: bool = False
    image_ids: list[int] = []
    version: int = Field(ge=0)
    language: str = "en"


class NotesPatch(_Lenient):
    topic: str = ""
    summary: str = ""
    ops: list[NoteOp]
    terms: list[dict] = []                # [{"term": ..., "definition": ...}] facoltativo

    def validated(self) -> "NotesPatch":
        for op in self.ops:
            op.check()
        return self


# ---------------------------------------------------------------- Quality Agent
class QualityFinding(_Lenient):
    block_id: str | None = None
    kind: str = "other"
    detail: str = Field(min_length=3)
    severity: Literal["high", "medium", "low"] = "medium"
    suggestion: str = ""                  # proposta di correzione (testo), MAI applicata direttamente
    evidence: str = ""                    # citazione breve dalla fonte

    @field_validator("block_id", mode="before")
    @classmethod
    def _bid(cls, v):
        return None if v in (None, "", "null", "None") else str(v)

    @field_validator("severity", mode="before")
    @classmethod
    def _sev(cls, v):
        v = str(v or "medium").lower()
        return v if v in ("high", "medium", "low") else "medium"


class QualityReport(_Lenient):
    findings: list[QualityFinding] = []


class CorrectionPatch(_Lenient):
    """Correzione mirata del Writing Agent su UN blocco segnalato dal Quality Agent."""
    block_id: str
    markdown: str = ""
    heading: str | None = None
    uncertain: bool = False
    resolved: bool = True                 # False: la fonte non basta per correggere
    remove: bool = False                  # True: il blocco contiene solo affermazioni non supportate dalla fonte

    def check(self) -> None:
        if self.resolved and not self.remove and not self.markdown.strip():
            raise ValueError("correzione senza testo")


# ---------------------------------------------------------------- tracciamento
class TaskTrace(_Lenient):
    id: int
    session_id: str | None
    kind: str
    agent: str | None
    model: str | None
    parent_id: int | None
    source_refs: list[str] = []
    state: str
    attempts: int
    started_at: float | None
    finished_at: float | None
    usage: dict = {}
    error_code: str | None = None
    last_error: str | None = None


# ---------------------------------------------------------------- mappa dei contratti (documentazione eseguibile)
# Per ogni passaggio: cosa entra, cosa esce, chi lo scrive. Solo il Note Applier (NoteStore) scrive gli appunti.
AGENT_CONTRACTS: dict[str, dict] = {
    "audio": {"input": "audio chunk (session, idx, absolute start_s)", "output": AudioResult, "writes": "transcript"},
    "vision": {"input": "image id (session, at_s, file)", "output": VisualEvidence, "writes": "images.description/latex/uncertain"},
    "document": {"input": "material id (course PDF/PPTX/image)", "output": DocumentEvidence, "writes": "materials.parts"},
    "context_manager": {"input": "session state (deterministic, no model)", "output": ContextBundle, "writes": "nothing"},
    "writing": {"input": ContextBundle, "output": NotesPatch, "writes": "nothing (proposes ops)"},
    "note_applier": {"input": "NotesPatch.ops (+ base version)", "output": "applied/rejected/dropped_elements/version",
                     "writes": "notes_blocks, notes_log (the ONLY note writer)"},
    "quality": {"input": "notes blocks + transcript", "output": QualityReport, "writes": "quality_findings"},
    "correction": {"input": "one finding + its block + transcript", "output": CorrectionPatch, "writes": "nothing (proposes an op)"},
}