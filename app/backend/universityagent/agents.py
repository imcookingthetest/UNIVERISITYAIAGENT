"""Agenti specialisti. Nessuno parla con un provider se non via Gateway, nessuno chiama un altro agente: è
l'orchestratore a passare il lavoro (task tracciati). Ogni output di un modello è validato con i contratti
(contracts.py) prima di essere usato. Context Manager e Note Applier (NoteStore) sono deterministici.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .contracts import (AudioResult, ContextBundle, CorrectionPatch, DocumentEvidence, DocumentPart, NotesPatch,
                        QualityReport, TranscriptSegmentOut, VisualEvidence)
from . import quality
from .gateway import CURRENT_TASK, Gateway
from .notes import NoteStore
from .providers.base import ProviderError
from .registry import AGENTS
from .transcript import advance_transcript, segments_to_json


class InvalidOutput(ProviderError):
    """Il modello ha risposto, ma l'output non rispetta il contratto: si ritenta (con un altro tentativo)."""

    def __init__(self, message: str):
        super().__init__(message, retryable=True)


# Comandi LaTeX che iniziano con una lettera che JSON interpreta come escape (\t \b \f \n \r): se il modello non
# raddoppia la barra, "\theta" diventerebbe TAB + "heta" senza nessun errore. Visto nei test reali del 2026-12-02.
_LATEX_ESC = ("theta|tau|times|text|textbf|textit|tan|tanh|to|top|tilde|triangle|therefore|beta|bar|begin|binom|bigl|"
              "bigr|bmod|boxed|bullet|bot|frac|forall|flat|nabla|neq|ne|nu|neg|not|notin|ni|nonumber|newline|rho|right|"
              "rangle|rightarrow|rfloor|rceil|rvert|rbrace|bf|rm")
_LATEX_RE = re.compile(r"\\(" + _LATEX_ESC + r")(?![A-Za-z])")


def repair_json_escapes(raw: str) -> str:
    """Raddoppia le barre dei comandi LaTeX non scritte come escape JSON validi; lascia intatti gli escape corretti."""
    out, i, n = [], 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = raw[i + 1] if i + 1 < n else ""
        if nxt == "\\":                                  # escape già corretto: "\\theta"
            out.append("\\\\")
            i += 2
            continue
        if nxt in "bfnrt" and _LATEX_RE.match(raw, i):  # comando LaTeX scambiato per escape
            out.append("\\\\")
            i += 1
            continue
        if nxt and nxt in "\"/bfnrtu":                    # escape JSON valido
            out.append("\\" + nxt)
            i += 2
            continue
        out.append("\\\\")                               # escape non valido (\lim, \lor, \sum, ...): barra letterale
        i += 1
    return "".join(out)


def markdown_corruption(md: str) -> str | None:
    """Segni di un escape JSON sbagliato rimasto nel testo: caratteri di controllo o un a capo dentro $...$ in linea."""
    if any(c in md for c in "\t\f\b\r"):
        return "carattere di controllo nel testo (LaTeX letto come escape JSON)"
    body = re.sub(r"\$\$.*?\$\$", "", md, flags=re.S)
    for seg in re.findall(r"(?<!\\)\$([^$]*)\$", body):
        if "\n" in seg:
            return "a capo dentro una formula in linea (LaTeX letto come escape JSON)"
    return None


def extract_json(text: str) -> dict:
    """Primo tentativo: dall'apertura '{' all'ultima '}' (gli appunti possono contenere blocchi ``` di codice);
    se fallisce, il contenuto di una cornice ```json ... ``` attorno a tutta la risposta."""
    text = re.sub(r"<think>.*?</think>", "", text.strip(), flags=re.S)
    candidates = []
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start:end + 1])
    m = re.match(r"```(?:json)?\s*(.*)```\s*$", text, re.S)
    if m:
        inner = m.group(1).strip()
        s, e = inner.find("{"), inner.rfind("}")
        if s >= 0 and e > s:
            candidates.append(inner[s:e + 1])
    if not candidates:
        raise ValueError("nessun JSON nella risposta")
    last: Exception | None = None
    for c in candidates:
        try:
            return json.loads(repair_json_escapes(c))
        except json.JSONDecodeError as exc:
            last = exc
    raise last  # type: ignore[misc]


def _ask_json(gw: Gateway, stage: str, messages: list[dict], model_cls, *, session_id, agent: str, images=None,
              max_tokens: int = 3000):
    """Chiamata con UNA richiesta di correzione se il JSON non è valido; poi errore esplicito (mai dati a metà)."""
    spec = AGENTS[agent]
    last_exc: Exception | None = None
    for attempt in range(2):
        result, provider, model, is_mock = gw.chat(stage, messages, session_id=session_id, images=images,
                                                   max_tokens=max_tokens, timeout=spec.timeout_s,
                                                   ceiling=spec.quota_ceiling, agent=agent)
        try:
            obj = model_cls.model_validate(extract_json(result.text))
            texts = [op.markdown for op in getattr(obj, "ops", [])] + [getattr(obj, "markdown", "") or ""]
            bad = next((m for m in (markdown_corruption(t) for t in texts if t) if m), None)
            if bad:
                raise ValueError(bad)
            return obj, provider, model, is_mock
        except Exception as exc:            # JSON non valido, schema non rispettato o testo corrotto
            last_exc = exc
            mark = getattr(gw, "mark_invalid_output", None)
            if mark:                        # la richiesta HTTP è riuscita ma il contenuto no: non conta come chiamata riuscita
                mark(f"invalid output: {str(exc)[:200]}")
            messages = messages + [{"role": "assistant", "content": result.text[:2000]},
                                   {"role": "user", "content": f"Invalid output ({str(exc)[:200]}). "
                                                               "Reply with the JSON object only, following the schema."}]
    raise InvalidOutput(f"{agent}: output non valido dopo la correzione: {str(last_exc)[:200]}")


def _ts(s: float) -> str:
    return f"{int(s) // 60:02d}:{int(s) % 60:02d}"


# ------------------------------------------------------------------ Audio Agent
class AudioAgent:
    def __init__(self, db, gateway: Gateway, settings):
        self.db, self.gw, self.s = db, gateway, settings

    def run_chunk(self, session_id: str, idx: int) -> AudioResult | None:
        chunk = self.db.one("SELECT * FROM audio_chunks WHERE session_id=? AND idx=?", (session_id, idx))
        if chunk is None or chunk["status"] == "done":
            return None
        sess = self.db.one("SELECT language FROM sessions WHERE id=?", (session_id,))
        result, provider, model, is_mock = self.gw.transcribe(
            chunk["path"], duration_s=chunk["end_s"] - chunk["start_s"], start_s=chunk["start_s"],
            language=sess["language"], prompt=self._glossary(session_id), session_id=session_id,
            timeout=AGENTS["audio"].timeout_s, agent="audio")
        out = AudioResult(session_id=session_id, chunk_idx=idx, source_ref=f"audio:{session_id}:{idx}", status="done",
                          provider=provider, model=model,
                          segments=[TranscriptSegmentOut(start_s=chunk["start_s"] + s.start, end_s=chunk["start_s"] + s.end,
                                                         text=s.text) for s in result.segments],
                          uncertain=[] if result.segments else ["no speech detected in this chunk"])
        self.db.execute("UPDATE audio_chunks SET status='done', result_json=?, provider=?, model=?, is_mock=?, error=NULL"
                        " WHERE session_id=? AND idx=?", (segments_to_json(result.segments), provider, model, int(is_mock),
                                                          session_id, idx))
        advance_transcript(self.db, session_id)
        return out

    def give_up(self, session_id: str, idx: int, error: str) -> None:
        """Dopo i tentativi: il blocco è dichiarato non trascritto (la registrazione originale resta su disco)."""
        self.db.execute("UPDATE audio_chunks SET status='failed', error=? WHERE session_id=? AND idx=?",
                        (error[:500], session_id, idx))
        self.db.event(session_id, "error", f"blocco audio {idx} non trascritto: {error[:200]}")
        advance_transcript(self.db, session_id)

    def _glossary(self, session_id: str) -> str | None:
        row = self.db.one("SELECT c.name FROM sessions s LEFT JOIN courses c ON c.id=s.course_id WHERE s.id=?", (session_id,))
        terms = [r["term"] for r in self.db.query("SELECT term FROM session_terms WHERE session_id=? LIMIT 30", (session_id,))]
        if not (row and row["name"]) and not terms:
            return None
        return (f"University lecture: {row['name']}." if row and row["name"] else "") + \
            (f" Terms: {', '.join(terms)}." if terms else "")


# ------------------------------------------------------------------ Context Manager (deterministico)
FORMULA_CHARS = 1500       # tetto del registro delle formule nel contesto
UNCERTAIN_CHARS = 1000     # tetto dei dubbi aperti


class ContextManager:
    """Contesto temporaneo di UNA lezione (nessuna memoria tra lezioni in V1): sintesi progressiva, argomento, termini,
    trascrizione nuova con tempi, immagini e materiali con riferimenti. Il contesto ha un budget fisso: nelle lezioni
    lunghe si inviano solo testo nuovo + sintesi + struttura degli appunti, mai l'intera trascrizione."""

    def __init__(self, db, notes: NoteStore, budget_chars: int):
        self.db, self.notes, self.budget = db, notes, budget_chars

    def build(self, session_id: str) -> dict | None:
        s = self.db.one("SELECT * FROM sessions WHERE id=?", (session_id,))
        rows = self.db.query("SELECT chunk_idx,start_s,end_s,text FROM transcript WHERE session_id=? AND chunk_idx>?"
                             " AND chunk_idx<=? ORDER BY id", (session_id, s["notes_cursor"], s["merged_through"]))
        images = self.db.query("SELECT id,at_s,description,latex_json,uncertain_json FROM images WHERE session_id=?"
                               " AND status='done' AND used_in_notes=0 ORDER BY at_s", (session_id,))
        if not rows and not images:
            return None
        materials = self.db.query("SELECT id,name,text,parts_json FROM materials WHERE (session_id=? OR course_id=(SELECT"
                                  " course_id FROM sessions WHERE id=?)) AND text<>''", (session_id, session_id))
        terms = self.db.query("SELECT term,definition FROM session_terms WHERE session_id=? ORDER BY rowid LIMIT 40",
                              (session_id,))
        formulas, uncertainties = self.formula_registry(session_id), self.open_uncertainties(session_id, images)
        fixed = len(s["rolling_summary"]) + len(self.notes.outline(session_id)) + 1500 + FORMULA_CHARS + UNCERTAIN_CHARS
        room = max(4000, self.budget - fixed)
        mat_budget, tr_budget = room // 4, room * 3 // 4
        groups: dict[int, list[str]] = {}
        for r in rows:  # un blocco audio entra intero oppure resta per il giro successivo
            groups.setdefault(r["chunk_idx"], []).append(f"[{_ts(r['start_s'])}] {r['text']}")
        lines, used, last_idx = [], 0, s["notes_cursor"]
        for idx, g in groups.items():
            size = sum(len(x) + 1 for x in g)
            if used + size > tr_budget and lines:
                break
            lines += g
            used += size
            last_idx = idx
        more = bool(groups) and last_idx < max(groups)
        if not groups and images:
            last_idx = s["merged_through"] if s["merged_through"] > s["notes_cursor"] else s["notes_cursor"]
        mats = []
        for m in materials:
            share = mat_budget // max(1, len(materials))
            parts = json.loads(m["parts_json"] or "[]")
            if parts:
                body, n = [], 0
                for p in parts:
                    piece = f"[doc:{m['id']}/{p['ref']}] {p['text']}"
                    if n + len(piece) > share:
                        break
                    body.append(piece)
                    n += len(piece)
                mats.append(f"## {m['name']}\n" + "\n".join(body))
            else:
                mats.append(f"## {m['name']} [doc:{m['id']}]\n{m['text'][:share]}")
        img_txt = [f"[{_ts(im['at_s'])}] IMAGE #{im['id']} [img:{im['id']}]: {im['description']}"
                   f" | LaTeX: {im['latex_json']} | unreadable/uncertain: {im['uncertain_json']}" for im in images]
        bundle = ContextBundle(
            summary=s["rolling_summary"], topic=s["topic"], outline=self.notes.outline(session_id),
            transcript="\n".join(lines), materials="\n\n".join(mats), images="\n".join(img_txt),
            terms="\n".join(f"- {t['term']}: {t['definition']}" for t in terms), formulas=formulas,
            uncertainties=uncertainties, last_chunk=last_idx, has_more=more, image_ids=[i["id"] for i in images],
            version=s["notes_version"], language=s["language"])
        return bundle.model_dump()          # contratto di ingresso del Writing Agent: validato e con limiti espliciti

    # ---------- registro delle formule e dubbi aperti (deterministici, limitati) ----------
    def formula_registry(self, session_id: str) -> list[dict]:
        """Formule già negli appunti (più recenti per prime a restare): il Writing Agent mantiene lo stesso simbolismo e non
        le riscrive. Da elementi 'equation'/'derivation' e da $$…$$ nei blocchi di solo testo."""
        found: list[dict] = []
        for b in self.notes.blocks(session_id):
            els = json.loads(b["elements_json"]) if b["elements_json"] else None
            if els is not None:
                for e in els:
                    if e.get("type") == "equation":
                        found.append({"block_id": b["id"], "latex": e["latex"], "label": e.get("label")})
                    elif e.get("type") == "derivation":
                        found.append({"block_id": b["id"], "latex": e["steps"][-1]["latex"], "label": e.get("title")})
            else:
                found += [{"block_id": b["id"], "latex": m.strip(), "label": None}
                          for m in re.findall(r"\$\$(.+?)\$\$", b["markdown"], flags=re.S)]
        out, seen, used = [], set(), 0
        for f in reversed(found):
            key = re.sub(r"\s+", "", f["latex"])
            if key in seen or len(f["latex"]) > 400:
                continue
            seen.add(key)
            used += len(f["latex"]) + 30
            if used > FORMULA_CHARS or len(out) >= 30:
                break
            out.append(f)
        return list(reversed(out))

    def open_uncertainties(self, session_id: str, images) -> list[dict]:
        out, used = [], 0
        def add(source: str, text: str) -> None:
            nonlocal used
            text = " ".join(str(text).split())[:300]
            if text and used + len(text) <= UNCERTAIN_CHARS and len(out) < 15:
                out.append({"source": source, "text": text})
                used += len(text) + 20
        for b in self.notes.blocks(session_id):
            if b["origin"] == "user" or b["locked"]:
                continue
            els = json.loads(b["elements_json"]) if b["elements_json"] else []
            for e in els:
                if e.get("type") == "uncertainty":
                    add(f"block:{b['id']}", f"{b['heading']}: {e['text']}")
            if b["uncertain"] and not any(e.get("type") == "uncertainty" for e in els):
                add(f"block:{b['id']}", f"{b['heading']}: marked uncertain/incomplete")
        for im in images:
            for u in json.loads(im["uncertain_json"] or "[]")[:3]:
                add(f"img:{im['id']}", u)
        return out


# ------------------------------------------------------------------ Writing Agent
SYSTEM = """You are the Writing Agent of a university study assistant. You maintain complete lecture notes in {lang}.

GROUNDING (most important)
- Use ONLY what the lecturer said (transcript), what a photo/slide shows (IMAGES) and what the course documents contain.
  Never add facts, numbers, units, names, dates, quotations, derivation steps or "further reading" of your own.
- You may explain, order and connect what was said so the notes are clear and accurate, but every statement must be traceable
  to an input. If something cannot be reconstructed (garbled speech, unreadable photo, cut-off sentence), do not guess:
  write what is certain and add an "uncertainty" element (or set "uncertain": true on a text op).
- Speech-to-text can mishear technical terms. Correct a term only when a course document, an image or a repeated clear
  mention gives the spelling; otherwise keep it as heard.
- IMAGES lines are machine-read from photos and may contain errors. Treat their "unreadable/uncertain" parts as uncertain, and
  copy formulas from them exactly (do not "fix" them).
- Mathematics: copy equations, symbols and steps exactly as spoken or shown. Never complete a derivation yourself, never
  compute a result the lecturer did not state. If a step is missing, say so with an "uncertainty".

WHAT TO WRITE
- Complete, technical, well-organised study notes: definitions, formulas, derivations, worked examples (problem, steps, result),
  tables, graphs and diagrams the lecturer used, and what the lecturer stressed ("this will be on the exam", "important").
  Do NOT copy slides and do NOT transcribe word for word. Remove repetition and filler.
- Combine the three sources, each with its own id: lecturer speech (transcript lines start with [MM:SS], id "t:MM:SS"),
  photos/slides ("img:N") and course documents ("doc:N/part"). When they agree write one coherent note and cite all of them;
  when a photo or document contradicts the speech keep what was said and add an "uncertainty".
- Cite sources for every op in "sources": "t:03:10", "img:5", "doc:2/slide 12". Use only ids that appear in the input.
- INCREMENTAL UPDATES: the notes already exist (NOTES OUTLINE). Never write a section that repeats content already there
  (see LAST BLOCK ENDS WITH). Continue the current topic with "append" on the latest block; start a new block ("add") only for a
  new topic; if the new transcript only repeats or clarifies something already written, "update" that block with the improved
  full text, or skip it. Return an empty "ops" list when there is nothing new. Keep each reply short: at most 5 ops and about
  12 elements per op (the reply must fit in a limited output size).
- Blocks marked "user-edited, read-only" can never be changed; add a new block instead if something must be added.
- The transcript arrives in pieces: the last sentence may be cut off. Do not mark a block uncertain only because the transcript
  stops mid-sentence; write what is complete and continue it in the next update.
- If a block is "marked uncertain/incomplete" and the new transcript completes it, use "update" with the full corrected text,
  a clean heading and "uncertain": false. Never repeat the block heading inside its markdown.
- FORMULA REGISTRY lists equations already written: reuse their symbols, never write the same equation twice. OPEN
  UNCERTAINTIES lists passages still unclear: close one only if the new input clarifies it (then "update" that block).
- Optionally list new technical terms the lecturer defined (term + one-line definition from the lecture).

STRUCTURED CONTENT (preferred for formulas, derivations, tables, graphs, diagrams). Instead of "markdown" an op may carry
"elements": an ordered list of typed objects. Use EITHER "markdown" OR "elements" in one op, never both. Each element is
validated on its own; an invalid one is dropped (and reported), so keep every element self-contained and valid.
  {{"type":"paragraph","text":"..."}}                     plain prose; inline math as $...$
  {{"type":"heading","text":"...","level":3}}             level 2-4
  {{"type":"definition","term":"...","text":"...","at":"03:10"}}
  {{"type":"equation","latex":"E=mc^2","label":"...","explanation":"..."}}
  {{"type":"derivation","title":"...","steps":[{{"latex":"...","comment":"..."}}]}}              1-30 steps
  {{"type":"worked_example","title":"...","problem":"...","steps":[{{"text":"...","latex":"..."}}],"result":"..."}}   1-20 steps
  {{"type":"table","caption":"...","columns":["a","b"],"rows":[["1","2"]]}}                    max 8 columns, 40 rows
  {{"type":"graph","title":"...","x_label":"t","y_label":"x","x_min":0,"x_max":10,
    "series":[{{"label":"...","kind":"expression","expr":"sin(2*x)"}} or {{"label":"...","kind":"points","points":[[0,1],[1,2]]}}],
    "basis":"illustrative"|"lecture_formula"|"lecture_data","sources":["t:12:30"]}}               max 6 series
  {{"type":"diagram","title":"...","direction":"TB"|"LR","nodes":[{{"id":"a","label":"..."}}],"edges":[{{"from":"a","to":"b","label":"..."}}],
    "basis":"illustrative"|"lecture","sources":["img:3"]}}                                       max 40 nodes; edges use node ids
  {{"type":"emphasis","text":"...","kind":"important"|"exam"|"warning"|"hint","attribution":"professor"|"slide"|"assistant","at":"12:40"}}
  {{"type":"quotation","text":"<words copied from the transcript>","speaker":"professor","at":"12:40"}}
  {{"type":"sources","refs":["t:03:10","img:5","doc:2/slide 12"]}}
  {{"type":"summary","points":["..."]}}   {{"type":"uncertainty","text":"...","reason":"...","at":"03:10"}}
Rules for elements:
- LaTeX goes only in "latex" fields, without $ or \\( \\) delimiters, with balanced braces, using plain math commands only
  (no \\newcommand, \\def, \\input, \\href, \\includegraphics). In prose fields use $...$ for inline math.
- JSON escaping: every backslash in a JSON string must be doubled ("\\\\frac{{a}}{{b}}", "\\\\theta"). A single backslash before f, t, n,
  b or r silently corrupts the formula.
- "at" is a time taken from a [MM:SS] transcript line ("12:40"). Never invent or estimate one. Without a real time, do not use
  "attribution":"professor" or a "quotation": use "assistant" or write a normal paragraph.
- "quotation": exact words from the transcript (they are checked against it). Never paraphrase inside a quotation.
- Graph expressions use ONLY x, numbers, + - * / ^, pi, e and sin cos tan exp log sqrt abs (no code). Do not plot invented
  data. A graph or diagram is "illustrative" unless the lecturer gave its formula/data or showed it (photo); only then use
  "lecture_formula"/"lecture_data"/"lecture" and list sources. Never present an illustrative graph as lecture content.
  "points" values must be numbers stated in the input.
- A table, graph or diagram that the lecturer showed in a photo must cite that photo ("img:N") in its own "sources".
- Emphasis with "attribution":"professor" only for things the lecturer clearly stressed, with their time.

OUTPUT: reply with ONE JSON object, nothing else (no prose, no code fence), exactly this shape:
{{"topic": "<current topic>", "summary": "<=120 words rolling summary of the whole lecture so far>",
  "ops": [{{"op": "add", "heading": "...", "markdown": "...", "uncertain": false, "sources": ["t:00:40"]}},
          {{"op": "add", "heading": "...", "elements": [{{"type": "paragraph", "text": "..."}}], "sources": ["t:00:40"]}},
          {{"op": "append", "block_id": "<id from outline>", "markdown": "...", "sources": []}},
          {{"op": "update", "block_id": "<id from outline>", "heading": "...", "markdown": "<full new text of that block>", "uncertain": false, "sources": []}}],
  "terms": [{{"term": "...", "definition": "..."}}]}}
"block_id" must be copied from the outline; never invent one."""


class WritingAgent:
    def __init__(self, db, gateway: Gateway, notes: NoteStore, context: ContextManager, settings):
        self.db, self.gw, self.notes, self.ctx, self.s = db, gateway, notes, context, settings

    @staticmethod
    def _fmt_formulas(items: list[dict]) -> str:
        return "\n".join(f"- [block:{f['block_id']}] {(f['label'] + ': ') if f.get('label') else ''}{f['latex']}" for f in items) or "(none yet)"

    @staticmethod
    def _fmt_unc(items: list[dict]) -> str:
        return "\n".join(f"- [{u['source']}] {u['text']}" for u in items) or "(none)"

    def update_notes(self, session_id: str) -> dict:
        """Un giro di aggiornamento: contesto -> patch validata -> Note Applier. {'noop': True} se non c'è nulla di nuovo."""
        c = self.ctx.build(session_id)
        if c is None:
            return {"noop": True}
        user = (f"CURRENT TOPIC: {c['topic'] or '(none yet)'}\nSUMMARY SO FAR: {c['summary'] or '(none yet)'}\n\n"
                f"KEY TERMS SO FAR:\n{c['terms'] or '(none)'}\n\n"
                f"FORMULA REGISTRY (already in the notes; keep the same symbols, do not repeat them):\n{self._fmt_formulas(c['formulas'])}\n\n"
                f"OPEN UNCERTAINTIES (resolve only if the new input clarifies them):\n{self._fmt_unc(c['uncertainties'])}\n\n"
                f"NOTES OUTLINE:\n{c['outline'] or '(no notes yet)'}\n\n"
                f"COURSE MATERIALS:\n{c['materials'] or '(none)'}\n\nIMAGES SINCE LAST UPDATE:\n{c['images'] or '(none)'}\n\n"
                f"NEW TRANSCRIPT\n{c['transcript'] or '(none)'}\nEND TRANSCRIPT\n\n"
                "Update the notes now. Output the JSON object.")
        messages = [{"role": "system", "content": SYSTEM.format(lang="English" if c["language"] == "en" else c["language"])},
                    {"role": "user", "content": user}]
        patch, provider, model, is_mock = _ask_json(self.gw, "notes", messages, NotesPatch, session_id=session_id,
                                                    agent="writing")
        try:
            patch.validated()
        except ValueError as exc:
            raise InvalidOutput(f"writing: {exc}") from exc
        outcome = self.notes.apply_ops(session_id, [o.model_dump() for o in patch.ops], base_version=c["version"],
                                       by=f"{provider}:{model}", is_mock=is_mock)
        with self.db.tx() as conn:
            conn.execute("UPDATE sessions SET notes_cursor=?, topic=?, rolling_summary=?, notes_rounds=notes_rounds+1"
                         " WHERE id=?", (c["last_chunk"], patch.topic[:300], patch.summary[:1500], session_id))
            for t in patch.terms[:20]:
                if isinstance(t, dict) and str(t.get("term", "")).strip() and str(t.get("definition", "")).strip():
                    conn.execute("INSERT OR IGNORE INTO session_terms(session_id,term,definition,source) VALUES(?,?,?,?)",
                                 (session_id, str(t["term"])[:80], str(t["definition"])[:300], f"{provider}:{model}"))
            if c["image_ids"]:
                conn.execute(f"UPDATE images SET used_in_notes=1 WHERE id IN ({','.join('?' * len(c['image_ids']))})",
                             tuple(c["image_ids"]))
        outcome["more"] = c["has_more"]
        return outcome

    # ---------- correzione mirata (evaluator-optimizer) ----------
    def correct(self, session_id: str, finding_id: int) -> dict:
        f = self.db.one("SELECT * FROM quality_findings WHERE id=? AND session_id=?", (finding_id, session_id))
        if f is None or f["status"] not in ("open", "proposed"):
            return {"skipped": "finding non aperto"}
        block = self.db.one("SELECT * FROM notes_blocks WHERE id=? AND session_id=?", (f["block_id"], session_id)) \
            if f["block_id"] else None
        if block is not None and (block["locked"] or block["origin"] == "user"):
            self._finding(finding_id, "rejected", "blocco dell'utente: non modificabile")
            return {"skipped": "blocco dell'utente"}
        # Fonte di verità: gli estratti di trascrizione pertinenti a questo blocco e a questo problema (non testa e coda della
        # lezione: la correzione può anche rimuovere un blocco, e deve vedere il passaggio da cui nasce). Vedi quality.py.
        query = " ".join(x for x in ((f"{block['heading']} {block['markdown']}" if block is not None else ""), f["detail"],
                                     f["suggestion"] or "", f["evidence"] or ""))
        tr = quality.source_excerpts(self.db, session_id, query, quality.TranscriptIndex.anchors_of(block) if block is not None else (), 6000)
        if not tr:
            self._finding(finding_id, "unresolved", "nessun estratto di trascrizione disponibile")
            return {"unresolved": True}
        target = (f"BLOCK [block:{block['id']}] ## {block['heading']}\n{block['markdown']}" if block is not None else
                  "BLOCK: none (the finding reports missing content; propose a NEW block with block_id \"new\")")
        messages = [{"role": "system", "content": CORRECTION_SYSTEM},
                    {"role": "user", "content": f"FINDING ({f['kind']}, {f['severity'] or 'medium'}): {f['detail']}\n"
                                                f"SUGGESTION: {f['suggestion'] or '(none)'}\n\n{target}\n\n"
                                                f"TRANSCRIPT EXCERPTS (source of truth; selected for this block, not the whole lecture):\n{tr}\n\n"
                                                "Output the JSON object."}]
        version = self.notes.version(session_id)
        patch, provider, model, is_mock = _ask_json(self.gw, "notes", messages, CorrectionPatch, session_id=session_id,
                                                    agent="correction")
        if not patch.resolved:
            self._finding(finding_id, "unresolved", "la fonte non basta per correggere")
            return {"unresolved": True}
        try:
            patch.check()
        except ValueError as exc:
            raise InvalidOutput(f"correction: {exc}") from exc
        if patch.remove and f["kind"] != "unsupported":       # solo un finding 'unsupported' può togliere un blocco
            self._finding(finding_id, "unresolved", "rimozione non coerente con il tipo di problema")
            return {"unresolved": True}
        if patch.remove and block is not None:
            op = {"op": "remove", "block_id": block["id"], "markdown": "(removed: unsupported by the sources)"}
        elif block is not None:
            # il blocco da correggere lo decide il finding, non l'eco del modello (visto nei test reali: id riscritto)
            op = {"op": "update", "block_id": block["id"], "heading": patch.heading or block["heading"],
                  "markdown": patch.markdown, "uncertain": patch.uncertain}
        else:
            op = {"op": "add", "heading": patch.heading or "Addendum", "markdown": patch.markdown, "uncertain": patch.uncertain}
        out = self.notes.apply_ops(session_id, [op], base_version=version, by=f"correction:{provider}:{model}",
                                   is_mock=is_mock)
        self._finding(finding_id, "applied" if out["applied"] else "rejected",
                      None if out["applied"] else json.dumps(out["rejected"])[:300])
        return out

    def _finding(self, fid: int, status: str, note: str | None) -> None:
        self.db.execute("UPDATE quality_findings SET status=?, evidence=COALESCE(evidence,'') || ? WHERE id=?",
                        (status, f" [{status}: {note}]" if note else "", fid))


CORRECTION_SYSTEM = """You fix ONE problem in university lecture notes, reported by a reviewer.
Rules: change only what is needed to fix the reported problem; keep everything else identical (formulas, wording,
structure); use ONLY facts present in the transcript excerpts; English; LaTeX for formulas. The excerpts were selected for this
block and are not the whole lecture: if they do not contain what the fix needs, set "resolved": false and return the block unchanged. If the block contains ONLY statements that the
transcript does not support, set "remove": true instead of inventing replacement text.
Reply with ONE JSON object only:
{"block_id": "<id of the block, or \\"new\\" for missing content>", "heading": "<heading>", "markdown": "<full corrected text of the block>",
 "uncertain": false, "resolved": true, "remove": false}"""


# ------------------------------------------------------------------ Vision Agent
VISION_SYSTEM = """You analyse a photo or slide taken during a university lecture (whiteboard, slide, handwritten page, diagram, chart).
Reply with ONE JSON object only, in English:
{"description": "what the image shows, organised and concise",
 "text": "all readable text, transcribed faithfully (handwriting included)",
 "latex": ["every formula as LaTeX, one string per formula"],
 "diagram": "structure of any diagram/graph: nodes, axes, relations (empty string if none)",
 "uncertain": ["every part that is unreadable, ambiguous or that you are unsure about"]}
Never invent content. If something cannot be read, list it under "uncertain"."""


class VisionAgent:
    def __init__(self, db, gateway: Gateway, settings):
        self.db, self.gw, self.s = db, gateway, settings

    def analyse(self, path: str, session_id: str | None) -> tuple[VisualEvidence, str, str, bool]:
        from .materials import prepare_image
        data = prepare_image(Path(path).read_bytes())
        messages = [{"role": "system", "content": VISION_SYSTEM},
                    {"role": "user", "content": "Analyse this image. Output the JSON object."}]
        return _ask_json(self.gw, "vision", messages, VisualEvidence, session_id=session_id, agent="vision",
                         images=[data], max_tokens=3000)

    def run_image(self, image_id: int) -> str:
        row = self.db.one("SELECT * FROM images WHERE id=?", (image_id,))
        if row is None or row["status"] == "done":
            return row["session_id"] if row else ""
        ev, provider, model, is_mock = self.analyse(row["path"], row["session_id"])
        desc = "\n".join(x for x in (ev.description, ev.text, ev.diagram) if x.strip())
        self.db.execute("UPDATE images SET status='done', description=?, latex_json=?, uncertain_json=?, provider=?, model=?,"
                        " is_mock=? WHERE id=?", (desc[:6000], json.dumps(ev.latex), json.dumps(ev.uncertain), provider,
                                                  model, int(is_mock), image_id))
        return row["session_id"]


# ------------------------------------------------------------------ Document Agent
def split_parts(text: str) -> list[DocumentPart]:
    parts = re.split(r"^\[((?:page|slide) \d+)\]\n", text, flags=re.M)
    out = []
    for i in range(1, len(parts) - 1, 2):
        body = parts[i + 1].strip()
        if body:
            out.append(DocumentPart(ref=parts[i], text=body[:8000]))
    return out


class DocumentAgent:
    """PDF/PPTX: estrazione deterministica (nessun modello) con riferimenti a pagina/slide, eseguita all'importazione.
    Immagini importate come materiale: il testo si ottiene dal modello di visione (task 'document')."""

    def __init__(self, db, vision: VisionAgent):
        self.db, self.vision = db, vision

    def deterministic(self, material_id: int) -> DocumentEvidence | None:
        m = self.db.one("SELECT * FROM materials WHERE id=?", (material_id,))
        if m is None or m["kind"] not in ("pdf", "pptx"):
            return None
        ev = DocumentEvidence(material_id=material_id, name=m["name"], kind=m["kind"], parts=split_parts(m["text"]),
                              method="deterministic")
        self.db.execute("UPDATE materials SET parts_json=?, status='done' WHERE id=?",
                        (json.dumps([p.model_dump() for p in ev.parts]), material_id))
        return ev

    def run(self, material_id: int) -> DocumentEvidence | None:
        m = self.db.one("SELECT * FROM materials WHERE id=?", (material_id,))
        if m is None:
            return None
        if m["kind"] in ("pdf", "pptx"):
            return self.deterministic(material_id)
        if m["text"]:
            return None
        ev, *_ = self.vision.analyse(m["path"], m["session_id"])
        text = "\n".join(x for x in (ev.description, ev.text, "Formulas: " + "; ".join(ev.latex) if ev.latex else "",
                                     ev.diagram) if x.strip()) or "(no readable content)"
        doc = DocumentEvidence(material_id=material_id, name=m["name"], kind="image",
                               parts=[DocumentPart(ref="image", text=text[:8000])], method="vision")
        self.db.execute("UPDATE materials SET text=?, parts_json=?, status='done' WHERE id=?",
                        (text[:20000], json.dumps([p.model_dump() for p in doc.parts]), material_id))
        return doc


# ------------------------------------------------------------------ Quality Agent
QUALITY_SYSTEM = """You review lecture notes against excerpts of the lecture transcript. You NEVER rewrite the notes; you only report findings.
You receive a short lecture context, the note blocks to review, problems that were already reported, and transcript excerpts that
were selected automatically for these blocks. The excerpts are NOT the whole lecture.
Check: consistency with the excerpts, unsupported claims, numbers, formulas, definitions, terminology, English grammar, repetitions.
Rules:
- Report "inconsistent", "formula" or "terminology" only when an excerpt contradicts the block, and copy the contradicting words
  from the excerpt into "evidence".
- Report "unsupported" only when the excerpts clearly cover the same topic and the claim appears nowhere in them. If no excerpt
  covers a statement you cannot judge it: use kind "uncertain" at most.
- Do not repeat a problem listed under ALREADY REPORTED unless the block text still contains it.
- Do not report "missing" here: completeness is checked in a separate step.
Reply with ONE JSON object only:
{"findings": [{"block_id": "<id of the block>", "kind": "inconsistent|terminology|grammar|repetition|unsupported|formula|uncertain",
               "detail": "short, specific, actionable", "severity": "high|medium|low",
               "suggestion": "the corrected statement or formula, if the excerpts support it",
               "evidence": "short quote copied from the transcript excerpts"}]}
Report only real problems; an empty list is a valid answer."""
COVERAGE_SYSTEM = """You review the completeness of lecture notes. You NEVER rewrite the notes; you only report findings.
You receive the headings of the notes and transcript passages that share almost no vocabulary with the notes. For each passage decide
whether the lecturer taught something a student needs (a definition, result, formula, example, exam hint) that the notes lack.
Ignore administrative talk, jokes, repetition and filler.
Reply with ONE JSON object only:
{"findings": [{"block_id": null, "kind": "missing", "detail": "what is missing, specific", "severity": "high|medium|low",
               "suggestion": "what the notes should add, using only the passage", "evidence": "short quote copied from the passage"}]}
An empty list is a valid answer."""
CORRECTABLE = {"inconsistent", "formula", "unsupported", "missing", "terminology"}
MAX_NONFINAL_BLOCKS = 6        # blocchi nuovi o modificati rivisti in un giro durante la lezione (gli altri restano per il giro dopo)
CONTINUATION_LIMIT = 5         # task di continuazione al massimo per una stessa revisione


class QualityAgent:
    """Revisione incrementale: solo blocchi nuovi o modificati dall'ultima revisione riuscita, con gli estratti di trascrizione
    pertinenti (vedi quality.py). Non modifica mai gli appunti."""

    def __init__(self, db, gateway: Gateway, notes: NoteStore):
        self.db, self.gw, self.notes = db, gateway, notes

    def review(self, session_id: str, *, final: bool = True) -> list[int]:
        """Rivede gli appunti e ritorna gli id dei finding nuovi (compatibilità; vedi review_pass per i blocchi rimasti)."""
        return self.review_pass(session_id, final=final)[0]

    def pending(self, session_id: str, final: bool) -> list[dict]:
        """Blocchi da rivedere: quelli con testo diverso da quello già verificato. Durante la lezione solo i blocchi dell'IA e al
        massimo MAX_NONFINAL_BLOCKS (i più recenti); a fine lezione tutti i blocchi non ancora verificati."""
        done = {r["block_id"]: r["content_hash"] for r in self.db.query(
            "SELECT block_id,content_hash FROM quality_reviews WHERE session_id=?", (session_id,))}
        items = []
        for b in self.notes.blocks(session_id):
            if not (b["markdown"] or "").strip():
                continue
            if (b["origin"] == "user" or b["locked"]) and not final:
                continue
            h = quality.block_hash(b)
            if done.get(b["id"]) != h:
                items.append({"id": b["id"], "heading": b["heading"], "text": b["markdown"], "hash": h, "row": b,
                              "updated": b["updated_at"] or ""})
        if not final and len(items) > MAX_NONFINAL_BLOCKS:
            keep = {x["id"] for x in sorted(items, key=lambda x: x["updated"])[-MAX_NONFINAL_BLOCKS:]}
            items = [x for x in items if x["id"] in keep]
        return items

    def review_pass(self, session_id: str, *, final: bool = True,
                    max_requests: int = quality.MAX_REQUESTS_PER_TASK) -> tuple[list[int], int]:
        """(finding nuovi, blocchi ancora da rivedere). Ogni gruppo di blocchi è una richiesta; l'esito si salva dopo ogni gruppo,
        così un nuovo tentativo riparte dai blocchi non ancora verificati e non rimanda quelli già fatti."""
        items = self.pending(session_id, final)
        batches = quality.plan_batches(items)
        state: dict = {"round": None, "task": (CURRENT_TASK.get() or {}).get("task_id")}
        ids: list[int] = []
        done = 0
        index = quality.TranscriptIndex.from_db(self.db, session_id) if batches or final else None
        for batch in batches:
            if done >= max_requests:
                break
            ids += self._review_batch(session_id, batch, index, state)
            done += 1
        remaining = sum(len(b) for b in batches[done:])
        if final and remaining == 0 and done < max_requests and index is not None:
            ids += self._coverage(session_id, index, state)
        return ids, remaining

    # ---------- contesto persistente e compatto ----------
    def _context(self, session_id: str) -> str:
        s = self.db.one("SELECT topic,rolling_summary FROM sessions WHERE id=?", (session_id,))
        terms = self.db.query("SELECT term,definition FROM session_terms WHERE session_id=? ORDER BY rowid LIMIT 25", (session_id,))
        unc = [b["heading"] for b in self.notes.blocks(session_id) if b["uncertain"] and b["origin"] != "user"][:6]
        parts = [f"Topic: {s['topic'] or '(not set)'}", f"Summary so far: {(s['rolling_summary'] or '(none yet)')[:1200]}"]
        if terms:
            parts.append("Key terms: " + "; ".join(f"{t['term']}: {t['definition'][:70]}" for t in terms)[:700])
        if unc:
            parts.append("Sections still marked uncertain by the writer: " + "; ".join(unc)[:300])
        return "\n".join(parts)[:quality.CONTEXT_CHARS]

    def _reported(self, session_id: str, block_ids: list[str]) -> str:
        marks = ",".join("?" * len(block_ids))
        rows = self.db.query(f"SELECT block_id,kind,detail,status FROM quality_findings WHERE session_id=? AND block_id IN ({marks})"
                             " ORDER BY id DESC LIMIT 8", (session_id, *block_ids))
        return "\n".join(f"- block {r['block_id']}, {r['kind']} ({r['status']}): {r['detail'][:110]}" for r in rows) or "(none)"

    def _round(self, conn, session_id: str, state: dict) -> int:
        if state["round"] is None:
            state["round"] = conn.execute("SELECT quality_rounds FROM sessions WHERE id=?", (session_id,)).fetchone()[0] + 1
            conn.execute("UPDATE sessions SET quality_rounds=? WHERE id=?", (state["round"], session_id))
        return state["round"]

    def _review_batch(self, session_id: str, batch: list[dict], index, state: dict) -> list[int]:
        notes_txt = []
        for it in batch:
            text, cut = it["text"], ""
            if len(text) > quality.BLOCK_CHARS_CAP:
                text, cut = text[:quality.BLOCK_CHARS_CAP], "\n[block cut here: the rest was not sent for review]"
            notes_txt.append(f"[block:{it['id']}] ## {it['heading']}\n{text}{cut}")
        chosen: dict[int, quality.Seg] = {}
        has_excerpts: dict[str, bool] = {}
        if index.total_chars <= quality.EXCERPT_CHARS_PER_REQUEST:          # lezione breve: si invia tutta, è già poco
            chosen = {s.idx: s for s in index.segs}
            has_excerpts = {it["id"]: bool(chosen) for it in batch}
        else:
            per = max(800, min(quality.EXCERPT_CHARS_PER_BLOCK, quality.EXCERPT_CHARS_PER_REQUEST // len(batch)))
            for it in batch:
                segs = index.excerpts(f"{it['heading']}\n{it['text']}", index.anchors_of(it["row"]), per)
                has_excerpts[it["id"]] = bool(segs)
                chosen.update({s.idx: s for s in segs})
        excerpt_txt = index.render([chosen[i] for i in sorted(chosen)]) or "(the transcript has no text yet)"
        user = (f"LECTURE CONTEXT\n{self._context(session_id)}\n\nNOTES TO REVIEW\n" + "\n\n".join(notes_txt) +
                f"\n\nALREADY REPORTED (do not repeat)\n{self._reported(session_id, [it['id'] for it in batch])}\n\n"
                f"TRANSCRIPT EXCERPTS (selected automatically for these blocks; not the whole lecture)\n{excerpt_txt}\n\n"
                "Output the JSON object.")
        messages = [{"role": "system", "content": QUALITY_SYSTEM}, {"role": "user", "content": user}]
        report, provider, model, _ = _ask_json(self.gw, "quality", messages, QualityReport, session_id=session_id,
                                               agent="quality", max_tokens=2500)
        valid = {it["id"] for it in batch}
        ids: list[int] = []
        now = self.gw.clock()
        with self.db.tx() as conn:
            rnd = self._round(conn, session_id, state)
            marks = ",".join("?" * len(valid))
            conn.execute(f"DELETE FROM quality_findings WHERE session_id=? AND status='open' AND block_id IN ({marks})",
                         (session_id, *valid))
            for f in report.findings[:30]:
                bid = f.block_id if f.block_id in valid else None
                if f.kind == "missing":                                          # la completezza ha un passo suo
                    continue
                kind, sev, note = quality.vet_finding(f.kind[:30], f.severity, f.evidence, excerpt_txt,
                                                      has_excerpts.get(bid, bool(chosen)) if bid else bool(chosen))
                ids.append(conn.execute(
                    "INSERT INTO quality_findings(session_id,block_id,kind,detail,severity,suggestion,evidence,status,round,task_id)"
                    " VALUES(?,?,?,?,?,?,?,'open',?,?)",
                    (session_id, bid, kind, (f.detail[:480] + (f" [{note}]" if note else "")), sev, f.suggestion[:1000],
                     f.evidence[:500], rnd, state["task"])).lastrowid)
            for it in batch:
                conn.execute("INSERT INTO quality_reviews(session_id,block_id,content_hash,reviewed_at,round,task_id,model)"
                             " VALUES(?,?,?,?,?,?,?) ON CONFLICT(session_id,block_id) DO UPDATE SET content_hash=excluded.content_hash,"
                             " reviewed_at=excluded.reviewed_at, round=excluded.round, task_id=excluded.task_id, model=excluded.model",
                             (session_id, it["id"], it["hash"], now, rnd, state["task"], f"{provider}:{model}"))
        return ids

    def _coverage(self, session_id: str, index, state: dict) -> list[int]:
        """Completezza: solo i passaggi di trascrizione quasi privi di corrispondenza negli appunti (al più GAPS_PER_REVIEW)."""
        blocks = self.notes.blocks(session_id)
        if not blocks:
            return []
        skip = {r["block_id"] for r in self.db.query("SELECT block_id FROM quality_reviews WHERE session_id=? AND block_id LIKE 'gap:%'",
                                                     (session_id,))}
        gaps = index.uncovered("\n".join(f"{b['heading']}\n{b['markdown']}" for b in blocks), skip)
        if not gaps:
            return []
        outline = "\n".join(f"- {b['heading']}" for b in blocks)[:2000]
        passages = "\n\n".join(f"PASSAGE {i + 1}\n{t}" for i, (_, t) in enumerate(gaps))
        messages = [{"role": "system", "content": COVERAGE_SYSTEM},
                    {"role": "user", "content": f"LECTURE CONTEXT\n{self._context(session_id)}\n\nHEADINGS OF THE NOTES\n{outline}\n\n"
                                                f"TRANSCRIPT PASSAGES WITH LITTLE OVERLAP WITH THE NOTES\n{passages}\n\nOutput the JSON object."}]
        report, provider, model, _ = _ask_json(self.gw, "quality", messages, QualityReport, session_id=session_id,
                                               agent="quality", max_tokens=1500)
        ids: list[int] = []
        now = self.gw.clock()
        with self.db.tx() as conn:
            rnd = self._round(conn, session_id, state)
            conn.execute("DELETE FROM quality_findings WHERE session_id=? AND status='open' AND kind='missing' AND block_id IS NULL",
                         (session_id,))
            for f in report.findings[:6]:
                if f.kind != "missing" or not quality.evidence_supported(f.evidence, passages):
                    continue                                                      # senza citazione verificabile non è un finding
                ids.append(conn.execute(
                    "INSERT INTO quality_findings(session_id,block_id,kind,detail,severity,suggestion,evidence,status,round,task_id)"
                    " VALUES(?,NULL,'missing',?,?,?,?,'open',?,?)", (session_id, f.detail[:500], f.severity, f.suggestion[:1000],
                                                                    f.evidence[:500], rnd, state["task"])).lastrowid)
            for key, _ in gaps:
                conn.execute("INSERT INTO quality_reviews(session_id,block_id,content_hash,reviewed_at,round,task_id,model)"
                             " VALUES(?,?,?,?,?,?,?) ON CONFLICT(session_id,block_id) DO NOTHING",
                             (session_id, key, key, now, rnd, state["task"], f"{provider}:{model}"))
        return ids

    def correctable(self, session_id: str, finding_ids: list[int], limit: int = 5) -> list[int]:
        """Finding da passare al Writing Agent: gravi/medi, di tipo correggibile, su blocchi non dell'utente."""
        out = []
        for fid in finding_ids:
            f = self.db.one("SELECT * FROM quality_findings WHERE id=?", (fid,))
            if not f or f["severity"] == "low" or f["kind"] not in CORRECTABLE:
                continue
            if f["block_id"]:
                b = self.db.one("SELECT locked,origin FROM notes_blocks WHERE id=?", (f["block_id"],))
                if not b or b["locked"] or b["origin"] == "user":
                    continue
            elif f["kind"] != "missing":
                continue
            out.append(fid)
        return out[:limit]
