"""Contesto efficiente per il Quality Agent e per la correzione (correzione Fase 5, audit del test reale di 1 ora).

Problema trovato (agents.py prima di questa modifica): a OGNI revisione il Quality Agent riceveva fino a 20.000 caratteri di
appunti più 20.000 caratteri di trascrizione presi da testa e coda della lezione intera (primi 10.000 + ultimi 10.000), qualunque
blocco si stesse controllando: circa 5.200-8.100 token in ingresso per richiesta, ripetuti a ogni giro, e comunque senza il passaggio
della lezione a cui il blocco si riferiva (la parte centrale non arrivava mai al modello). Lo stesso difetto valeva per la
correzione, che può anche rimuovere un blocco.

Qui, in modo deterministico (nessun modello):
- ogni blocco è identificato da un'impronta del suo testo; si rimanda al modello solo ciò che è nuovo o modificato dall'ultima
  revisione riuscita (tabella quality_reviews);
- per ogni gruppo di blocchi si scelgono gli estratti di trascrizione pertinenti (tempi citati dal blocco + parole rare in comune),
  con un tetto di caratteri; se la trascrizione intera sta nel tetto la si invia intera;
- i gruppi hanno un tetto di caratteri e di blocchi, così nessuna richiesta cresce con la lunghezza della lezione;
- un controllo di completezza separato guarda solo i passaggi di trascrizione quasi privi di corrispondenza negli appunti;
- le citazioni di prova (`evidence`) di un finding si verificano sugli estratti realmente inviati: un finding che afferma una
  contraddizione senza una citazione verificabile non diventa mai una correzione automatica.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass

GAP_MARKER = "[untranscribed gap]"
NOTES_CHARS_PER_REQUEST = 5000       # appunti da rivedere in una richiesta (somma dei blocchi)
BLOCK_CHARS_CAP = 12000              # un blocco più lungo viene troncato, dichiarandolo al modello
MAX_BLOCKS_PER_REQUEST = 4
EXCERPT_CHARS_PER_REQUEST = 6000     # estratti di trascrizione per richiesta
EXCERPT_CHARS_PER_BLOCK = 2500
CONTEXT_CHARS = 2600                 # contesto persistente della lezione (sintesi, termini, dubbi)
MAX_REQUESTS_PER_TASK = 12           # tetto di richieste per task di revisione; il resto passa a un task di continuazione
GAP_WINDOW_CHARS = 900
GAP_COVERAGE_BELOW = 0.30
GAP_MIN_CONTENT_WORDS = 25
GAPS_PER_REVIEW = 3

_WORD = re.compile(r"[a-z0-9][a-z0-9'’]*")
_TIME = re.compile(r"^t:(?:(\d+):)?(\d{1,2}):(\d{2})$")
_STOP = frozenset("""a about above after again all also am an and any are as at be because been before being below between both but by can
could did do does doing down during each few for from further had has have having he her here hers him his how if in into is it its just
me more most my no nor not now of off on once only or other our out over own same she should so some such than that the their theirs
them then there these they this those through to too under until up very was we were what when where which while who whom why will
with would you your okay ok yeah right like going gonna let lets say said know see look one two get got""".split())


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def content_words(text: str) -> set[str]:
    return {w for w in words(text) if w not in _STOP and (len(w) >= 3 or w.isdigit())}


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"


def block_hash(block) -> str:
    """Impronta del contenuto che il Quality Agent verifica (titolo + testo; il testo è derivato dagli elementi strutturati)."""
    return hashlib.sha1(f"{block['heading']}\n{block['markdown']}".encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Seg:
    idx: int
    start: float
    end: float
    text: str
    words: frozenset


class TranscriptIndex:
    """Trascrizione di una lezione, a segmenti, con frequenza dei termini per scegliere gli estratti pertinenti."""

    def __init__(self, rows):
        self.segs = [Seg(i, float(r["start_s"]), float(r["end_s"]), r["text"], frozenset(content_words(r["text"])))
                     for i, r in enumerate(rows) if r["text"] and r["text"] != GAP_MARKER]
        self.total_chars = sum(len(s.text) + 8 for s in self.segs)
        df: Counter = Counter()
        for s in self.segs:
            df.update(s.words)
        n = max(1, len(self.segs))
        self._weight = {w: math.log(1.0 + n / (1.0 + c)) for w, c in df.items()}

    @classmethod
    def from_db(cls, db, session_id: str) -> "TranscriptIndex":
        return cls(db.query("SELECT start_s,end_s,text FROM transcript WHERE session_id=? ORDER BY id", (session_id,)))

    # ---------- tempi citati da un blocco ----------
    @staticmethod
    def anchors_of(block) -> list[float]:
        """Tempi (secondi) che il blocco cita nelle fonti ('t:03:10') e negli elementi ('at': '03:10')."""
        out: list[float] = []
        try:
            srcs = json.loads(block["sources_json"] or "[]")
        except (ValueError, KeyError, TypeError):
            srcs = []
        for s in srcs:
            m = _TIME.match(str(s))
            if m:
                out.append(int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3)))
        try:
            els = json.loads(block["elements_json"]) if block["elements_json"] else []
        except (ValueError, KeyError, TypeError):
            els = []
        for e in els:
            at = str(e.get("at") or "") if isinstance(e, dict) else ""
            m = re.match(r"^(\d{1,2}):(\d{2})$", at)
            if m:
                out.append(int(m.group(1)) * 60 + int(m.group(2)))
        return out[:30]

    def _at(self, t: float) -> int | None:
        best, gap = None, 90.0
        for s in self.segs:
            d = 0.0 if s.start <= t <= s.end else min(abs(t - s.start), abs(t - s.end))
            if d < gap:
                best, gap = s.idx, d
        return best

    # ---------- estratti ----------
    def excerpts(self, text: str, anchors=(), max_chars: int = EXCERPT_CHARS_PER_BLOCK) -> list[Seg]:
        """Segmenti pertinenti a `text`, in ordine di tempo, entro `max_chars`. Intera trascrizione se sta nel tetto."""
        if not self.segs:
            return []
        if self.total_chars <= max_chars:
            return list(self.segs)
        q = content_words(text)
        chosen: dict[int, Seg] = {}
        used = 0

        def add(seg: Seg | None) -> bool:
            nonlocal used
            if seg is None or seg.idx in chosen:
                return True
            size = len(seg.text) + 8
            if used + size > max_chars:
                return False
            chosen[seg.idx] = seg
            used += size
            return True

        by_idx = {s.idx: s for s in self.segs}
        order = sorted(by_idx)
        pos = {i: k for k, i in enumerate(order)}

        def near(idx: int, step: int) -> Seg | None:
            k = pos.get(idx)
            return by_idx[order[k + step]] if k is not None and 0 <= k + step < len(order) else None

        for a in anchors:                                  # 1) i punti della lezione che il blocco cita
            i = self._at(a)
            if i is not None:
                add(by_idx[i])
        scored = sorted(((sum(self._weight.get(w, 0.0) for w in s.words & q), s) for s in self.segs), key=lambda x: -x[0])
        if scored and scored[0][0] > 0:
            floor = max(1.0, scored[0][0] * 0.25)
            for sc, s in scored:                           # 2) segmenti con più parole rare in comune
                if sc < floor or not add(s):
                    break
        for idx in list(chosen):                           # 3) contesto immediato (prima/dopo) finché c'è spazio
            for step in (1, -1):
                add(near(idx, step))
        return [chosen[i] for i in sorted(chosen)]

    @staticmethod
    def render(segs: list[Seg]) -> str:
        out, prev = [], None
        for s in segs:
            if prev is not None and s.idx != prev + 1:
                out.append("[...]")
            out.append(f"[{clock(s.start)}] {s.text}")
            prev = s.idx
        return "\n".join(out)

    # ---------- completezza ----------
    def uncovered(self, notes_text: str, skip: set[str], limit: int = GAPS_PER_REVIEW) -> list[tuple[str, str]]:
        """Passaggi della trascrizione quasi privi di corrispondenza negli appunti: [(impronta, testo)]. Servono solo come
        candidati: è il modello a dire se mancano davvero."""
        have = content_words(notes_text)
        windows, cur, size = [], [], 0
        for s in self.segs:
            cur.append(s)
            size += len(s.text) + 1
            if size >= GAP_WINDOW_CHARS:
                windows.append(cur)
                cur, size = [], 0
        if cur:
            windows.append(cur)
        found = []
        for w in windows:
            cw = set().union(*(s.words for s in w))
            if len(cw) < GAP_MIN_CONTENT_WORDS:
                continue
            cover = len(cw & have) / len(cw)
            if cover >= GAP_COVERAGE_BELOW:
                continue
            text = self.render(w)
            key = "gap:" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:14]
            if key not in skip:
                found.append((cover, key, text))
        found.sort(key=lambda x: x[0])
        return [(k, t) for _, k, t in found[:limit]]


def source_excerpts(db, session_id: str, text: str, anchors=(), max_chars: int = 6000) -> str:
    """Per la correzione: estratti di trascrizione pertinenti a un blocco e al problema segnalato (testo pronto per il prompt)."""
    return TranscriptIndex.render(TranscriptIndex.from_db(db, session_id).excerpts(text, anchors, max_chars))


# ---------- gruppi di blocchi ----------
def plan_batches(items: list[dict], *, max_blocks: int = MAX_BLOCKS_PER_REQUEST, max_chars: int = NOTES_CHARS_PER_REQUEST) -> list[list[dict]]:
    """Raggruppa in ordine di lettura; ogni richiesta ha un tetto di blocchi e di caratteri (un blocco lungo sta da solo)."""
    batches: list[list[dict]] = []
    cur: list[dict] = []
    size = 0
    for it in items:
        n = len(it["text"])
        if cur and (len(cur) >= max_blocks or size + n > max_chars):
            batches.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += n
    if cur:
        batches.append(cur)
    return batches


def evidence_supported(evidence: str, haystack: str) -> bool:
    """La citazione del modello compare negli estratti inviati? (80% delle parole, come per le citazioni degli appunti)."""
    q = [w for w in words(evidence) if len(w) > 1]
    if len(q) < 2:
        return False
    have = set(words(haystack))
    return sum(w in have for w in q) / len(q) >= 0.8


NEEDS_QUOTE = {"inconsistent", "formula", "terminology"}


def vet_finding(kind: str, severity: str | None, evidence: str, haystack: str, has_excerpts: bool) -> tuple[str, str | None, str]:
    """Un finding che afferma una contraddizione deve poterla mostrare negli estratti; altrimenti diventa 'uncertain' (mai
    corretto in automatico). Ritorna (kind, severity, nota)."""
    if kind in NEEDS_QUOTE and not evidence_supported(evidence or "", haystack):
        return "uncertain", "low", "quote not found in the transcript excerpts that were checked"
    if kind == "unsupported" and not has_excerpts:
        return "uncertain", "low", "no transcript excerpt covers this block, so it cannot be judged"
    return kind, severity, ""
