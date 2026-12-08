"""Appunti: un solo componente applica le modifiche (NoteStore). Ogni modifica passa da una transazione con
controllo di versione e non può sovrascrivere ciò che l'utente ha scritto o bloccato."""
from __future__ import annotations

import json
import re
import threading
import uuid

from pathlib import Path

from .richnotes import MAX_ELEMENTS_PER_BLOCK, clean_latex, source_line, to_markdown, validate_elements

_LOCK = threading.RLock()   # un solo scrittore anche tra thread dello stesso processo


def _sources(op: dict) -> list[str]:
    s = op.get("sources")
    return [str(x)[:60] for x in s][:20] if isinstance(s, list) else []


def clean_markdown(md: str, heading: str | None = None) -> str:
    """Normalizza il testo dei modelli (non dell'utente): formule \\( \\) e \\[ \\] -> $ e $$ (le sole che KaTeX
    mostra nell'editor) e titolo ripetuto in testa al blocco. Problemi visti nei test reali del 2026-12-02."""
    md = re.sub(r"\\\[(.+?)\\\]", lambda m: f"$${m.group(1).strip()}$$", md, flags=re.S)
    md = re.sub(r"\\\((.+?)\\\)", lambda m: f"${m.group(1).strip()}$", md, flags=re.S)
    if heading:
        first, _, rest = md.lstrip().partition("\n")
        key = lambda t: re.sub(r"\s*\((incomplete|uncertain|continued)\)\s*$", "", re.sub(r"^#+\s*", "", t).strip().lower())
        if first.lstrip().startswith("#") and key(first) == key(heading):
            md = rest.strip()
    return md.strip()


def _partial(result: str, dropped: list[dict]) -> str:
    return result if not dropped else f"{result} (dropped {len(dropped)} invalid element(s): " + "; ".join(
        f"{d['type']}: {d['why']}" for d in dropped)[:300] + ")"


class StaleVersion(Exception):
    """Gli appunti sono cambiati dopo che l'agente ha letto il contesto: va rifatto con il testo aggiornato."""


class StructuredBlock(Exception):
    """Un blocco strutturato non si riduce a testo senza una scelta esplicita dell'utente."""


class ElementsInvalid(Exception):
    def __init__(self, errors: list[dict]):
        super().__init__("invalid elements")
        self.errors = errors


class NoteStore:
    def __init__(self, db):
        self.db = db
        self.gap_marker = "[untranscribed gap]"

    # ---------- lettura ----------
    def blocks(self, session_id: str):
        return self.db.query("SELECT * FROM notes_blocks WHERE session_id=? ORDER BY position, rowid", (session_id,))

    def version(self, session_id: str) -> int:
        return self.db.one("SELECT notes_version FROM sessions WHERE id=?", (session_id,))["notes_version"]

    def outline(self, session_id: str, tail_chars: int = 1500) -> str:
        """Elenco compatto degli appunti per il contesto: titoli di tutti i blocchi e fine del blocco più recente."""
        rows = self.blocks(session_id)
        lines = [f"[block:{r['id']}] {r['heading']}" + (" (user-edited, read-only)" if r["locked"] or r["origin"] == "user" else "")
                 + (" (marked uncertain/incomplete)" if r["uncertain"] and not (r["locked"] or r["origin"] == "user") else "")
                 for r in rows]
        if rows:
            lines.append("LAST BLOCK ENDS WITH:\n" + rows[-1]["markdown"][-tail_chars:])
        return "\n".join(lines)

    # ---------- scrittura ----------
    def apply_ops(self, session_id: str, ops: list[dict], *, base_version: int, by: str = "writer",
                  is_mock: bool = False) -> dict:
        """Applica add/update/append in modo atomico. Ritorna {'applied': n, 'rejected': [...], 'version': v}."""
        applied, rejected, dropped_all = 0, [], []
        verify_quote, timeline_ok = self._verifiers(session_id)
        with _LOCK, self.db.tx() as conn:
            cur = conn.execute("SELECT notes_version FROM sessions WHERE id=?", (session_id,)).fetchone()["notes_version"]
            if cur != base_version:
                raise StaleVersion(f"versione {cur} != {base_version}")
            for op in ops:
                kind, bid = op.get("op"), op.get("block_id")
                md = clean_markdown(str(op.get("markdown", "")), op.get("heading") if kind == "add" else None)
                if kind == "remove":   # solo dal ciclo di correzione, solo blocchi dell'IA; il testo resta in notes_log
                    row = conn.execute("SELECT * FROM notes_blocks WHERE id=? AND session_id=?", (bid, session_id)).fetchone()
                    if not row or row["locked"] or row["origin"] == "user" or not by.startswith("correction:"):
                        rejected.append({"op": op, "why": "rimozione non consentita"})
                        self._log(conn, session_id, bid, kind, "rejected: rimozione non consentita",
                                  row["markdown"] if row else None, None, by)
                        continue
                    conn.execute("DELETE FROM notes_blocks WHERE id=?", (bid,))
                    self._log(conn, session_id, bid, "remove", "applied", row["markdown"], None, by)
                    applied += 1
                    continue
                # elementi tipizzati (appunti ricchi): ognuno validato da solo; il markdown del blocco è derivato
                els, dropped = None, []
                if op.get("elements") is not None and kind in ("add", "update", "append"):
                    els, dropped = validate_elements(op.get("elements"), verify_quote=verify_quote, timeline_ok=timeline_ok)
                    if dropped:
                        dropped_all.extend({"block_id": bid, **d} for d in dropped)
                    if els:
                        md = ""            # gli elementi hanno la precedenza; il markdown dell'op, se c'era, non si somma
                    else:
                        els = None
                if kind not in ("add", "update", "append") or not (md or els):
                    why = "operazione non valida" if not dropped else "nessun elemento valido: " + "; ".join(d["why"] for d in dropped)[:300]
                    rejected.append({"op": op, "why": why})
                    if dropped:
                        self._log(conn, session_id, bid, kind, f"rejected: {why}", None, None, by)
                    continue
                if kind == "add":
                    pos = conn.execute("SELECT COALESCE(MAX(position),0)+1 FROM notes_blocks WHERE session_id=?",
                                       (session_id,)).fetchone()[0]
                    new_id = uuid.uuid4().hex[:8]
                    new_md = to_markdown(els) if els else md
                    conn.execute("INSERT INTO notes_blocks(id,session_id,position,heading,markdown,uncertain,is_mock,sources_json,"
                                 "elements_json) VALUES(?,?,?,?,?,?,?,?,?)",
                                 (new_id, session_id, pos, str(op.get("heading") or "Untitled")[:200], new_md,
                                  int(bool(op.get("uncertain"))), int(is_mock), json.dumps(_sources(op)),
                                  json.dumps(els) if els else None))
                    self._log(conn, session_id, new_id, "add", _partial("applied", dropped), None, new_md, by)
                    applied += 1
                    continue
                row = conn.execute("SELECT * FROM notes_blocks WHERE id=? AND session_id=?", (bid, session_id)).fetchone()
                if not row:
                    rejected.append({"op": op, "why": "blocco inesistente"})
                    self._log(conn, session_id, bid, kind, "rejected: blocco inesistente", None, md, by)
                    continue
                if row["locked"] or row["origin"] == "user":
                    rejected.append({"op": op, "why": "blocco dell'utente o bloccato"})
                    self._log(conn, session_id, bid, kind, "rejected: protetto", row["markdown"], md, by)
                    continue
                md = clean_markdown(md, row["heading"]) if md else md
                old_els = json.loads(row["elements_json"]) if row["elements_json"] else None
                if els is not None:                      # struttura nuova: sostituisce (update) o si accoda (append)
                    if kind == "append":
                        base = old_els if old_els is not None else ([{"type": "paragraph", "text": row["markdown"]}] if row["markdown"].strip() else [])
                        new_els = (base + els)[:MAX_ELEMENTS_PER_BLOCK]
                    else:
                        new_els = els
                    new_md = to_markdown(new_els)
                elif kind == "update":                   # testo semplice completo: il blocco torna "solo testo"
                    new_els, new_md = None, md
                elif old_els is not None:                # append di testo a un blocco strutturato: nuovo paragrafo
                    new_els = (old_els + [{"type": "paragraph", "text": md}])[:MAX_ELEMENTS_PER_BLOCK]
                    new_md = to_markdown(new_els)
                else:
                    new_els, new_md = None, row["markdown"].rstrip() + "\n\n" + md
                # update = testo completo nuovo: può togliere l'incertezza e correggere il titolo (es. "(incomplete)")
                uncertain = bool(op.get("uncertain")) if kind == "update" else (bool(op.get("uncertain")) or bool(row["uncertain"]))
                heading = str(op.get("heading") or row["heading"])[:200] if kind == "update" else row["heading"]
                srcs = list(dict.fromkeys(json.loads(row["sources_json"] or "[]") + _sources(op)))[:40]
                conn.execute("UPDATE notes_blocks SET markdown=?, heading=?, version=version+1, uncertain=?, is_mock=?,"
                             " sources_json=?, elements_json=?, updated_at=datetime('now') WHERE id=?",
                             (new_md, heading, int(uncertain), int(is_mock or bool(row["is_mock"])), json.dumps(srcs),
                              json.dumps(new_els) if new_els is not None else None, bid))
                self._log(conn, session_id, bid, kind, _partial("applied", dropped), row["markdown"], new_md, by)
                applied += 1
            new_version = base_version + 1
            conn.execute("UPDATE sessions SET notes_version=? WHERE id=?", (new_version, session_id))
        return {"applied": applied, "rejected": rejected, "version": new_version, "dropped_elements": dropped_all}

    def _verifiers(self, session_id: str):
        """Controlli sulla trascrizione per citazioni ed enfasi attribuite al professore (None = non verificabile)."""
        rows = self.db.query("SELECT start_s,end_s,text FROM transcript WHERE session_id=? AND text<>?",
                             (session_id, self.gap_marker))
        if not rows:
            return None, None
        last = max(r["end_s"] for r in rows)
        words = lambda s: re.findall(r"[a-z0-9àèéìòù]+", s.lower())

        def verify_quote(text: str, at: float) -> bool | None:
            near = {w for r in rows if r["end_s"] >= at - 90 and r["start_s"] <= at + 90 for w in words(r["text"])}
            q = [w for w in words(text) if len(w) > 1]
            if not q:
                return None
            return bool(near) and sum(w in near for w in q) / len(q) >= 0.8

        return verify_quote, (lambda at: at <= last + 60)

    def user_edit_elements(self, session_id: str, block_id: str, elements: list, heading: str | None = None) -> list[dict]:
        """Modifica strutturata dell'utente: ogni elemento resta del suo tipo. Se anche un solo elemento non è valido NON si salva
        nulla (l'utente non perde mai dati in silenzio) e si solleva ElementsInvalid con l'errore per ogni elemento.
        Il blocco diventa dell'utente e bloccato, come per il testo."""
        els, bad = validate_elements(elements)         # niente verifica sulla trascrizione: sono parole dell'utente
        if not isinstance(elements, list) or len(elements) > MAX_ELEMENTS_PER_BLOCK:
            bad.append({"index": -1, "type": None, "why": f"at most {MAX_ELEMENTS_PER_BLOCK} elements per section"})
        if not els and not bad:
            bad.append({"index": -1, "type": None, "why": "a section needs at least one element (delete the section content as text instead)"})
        if bad:
            raise ElementsInvalid(bad)
        new_md = to_markdown(els)
        with _LOCK, self.db.tx() as conn:
            row = conn.execute("SELECT markdown,heading FROM notes_blocks WHERE id=? AND session_id=?", (block_id, session_id)).fetchone()
            if not row:
                raise KeyError(block_id)
            head = (heading or row["heading"]).strip()[:200] or row["heading"]
            conn.execute("UPDATE notes_blocks SET markdown=?, heading=?, origin='user', locked=1, version=version+1, uncertain=0,"
                         " elements_json=?, updated_at=datetime('now') WHERE id=?", (new_md, head, json.dumps(els), block_id))
            conn.execute("UPDATE sessions SET notes_version=notes_version+1 WHERE id=?", (session_id,))
            self._log(conn, session_id, block_id, "user_edit_elements", "applied", row["markdown"], new_md, "user")
        return els

    def user_edit(self, session_id: str, block_id: str, markdown: str, *, flatten: bool = False) -> None:
        """Modifica dell'utente: il blocco diventa suo e bloccato, nessun agente potrà più cambiarlo.
        Un blocco strutturato si converte in testo solo con `flatten=True` (scelta esplicita): altrimenti StructuredBlock."""
        with _LOCK, self.db.tx() as conn:
            row = conn.execute("SELECT markdown, elements_json FROM notes_blocks WHERE id=? AND session_id=?",
                               (block_id, session_id)).fetchone()
            if not row:
                raise KeyError(block_id)
            if row["elements_json"] and not flatten:
                raise StructuredBlock(block_id)
            # conversione esplicita in testo: la versione precedente resta in notes_log (old_md).
            conn.execute("UPDATE notes_blocks SET markdown=?, origin='user', locked=1, version=version+1, elements_json=NULL,"
                         " updated_at=datetime('now') WHERE id=?", (markdown, block_id))
            conn.execute("UPDATE sessions SET notes_version=notes_version+1 WHERE id=?", (session_id,))
            self._log(conn, session_id, block_id, "user_edit", "applied", row["markdown"], markdown, "user")

    @staticmethod
    def _log(conn, session_id, block_id, op, result, old, new, by):
        conn.execute("INSERT INTO notes_log(session_id,block_id,op,result,old_md,new_md,by) VALUES(?,?,?,?,?,?,?)",
                     (session_id, block_id, op, result, old, new, by))

    # ---------- esportazione ----------
    _PHOTO_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

    def _photos(self, session_id: str, assets: dict | None, folder: str):
        """Foto della lezione: con `assets` copia l'originale (byte) nella cartella di esportazione e restituisce i percorsi relativi."""
        links: dict[int, str] = {}
        rows = [dict(r) for r in self.db.query("SELECT * FROM images WHERE session_id=? ORDER BY at_s,id", (session_id,))]
        for r in rows:
            p = Path(r["path"])
            if assets is not None and p.is_file() and p.suffix.lower() in self._PHOTO_EXT:
                rel = f"{folder}/photo_{r['id']}{p.suffix.lower()}"
                assets[rel] = p.read_bytes()
                links[r["id"]] = rel
        return rows, links

    def _photo_section(self, rows: list[dict], links: dict[int, str]) -> list[str]:
        out: list[str] = []
        for r in rows:
            desc = (r.get("description") or "").strip()
            if r["id"] not in links and not desc:
                continue
            out += [f"### Photo img:{r['id']} (at {self._clock(r['at_s'])})", ""]
            if r["id"] in links:
                out += [f"![Photo img:{r['id']}, taken at {self._clock(r['at_s'])}]({links[r['id']]})", ""]
            if r.get("is_mock"):
                out += ["> **[MOCK]** This reading was produced by a fake test provider.", ""]
            if desc:
                out += [desc, ""]
                for tex in json.loads(r.get("latex_json") or "[]"):
                    try:
                        out += [f"$$\n{clean_latex(tex)}\n$$", ""]
                    except ValueError:
                        out += [f"`{str(tex)[:200]}`", ""]
                unclear = json.loads(r.get("uncertain_json") or "[]")
                if unclear:
                    out += ["> **Unclear in the photograph:** " + "; ".join(str(u) for u in unclear), ""]
                out += ["_Read automatically from the photograph; check it against the original image._", ""]
        return ["## Photographs", ""] + out if out else []

    def render_markdown(self, session_id: str, title: str = "", assets: dict[str, str | bytes] | None = None,
                        folder: str = "notes_assets") -> str:
        """Markdown completo. Senza `assets` è autosufficiente (grafici/diagrammi come testo e tabelle). Con `assets` (dict da
        riempire: percorso relativo -> SVG come testo, PNG e foto come byte) grafici e diagrammi diventano immagini SVG locali con un
        PNG di riserva e le foto originali sono copiate: tutti i percorsi sono relativi a `folder`, nessun collegamento esterno."""
        rows = self.blocks(session_id)
        photo_rows, photo_links = self._photos(session_id, assets, folder)
        mock = any(r["is_mock"] for r in rows)
        out = [f"# {title or 'Lecture notes'}", ""]
        if mock:
            out += ["> **[MOCK]** Parts of these notes were produced by a fake test provider, not by a real AI model.", ""]
        for r in rows:
            body = r["markdown"].strip()
            els = json.loads(r["elements_json"]) if r["elements_json"] else None
            if assets is not None and els:
                body = to_markdown(els, assets=assets, folder=folder, key=f"{r['id']}_", photo_links=photo_links)
            out += [f"## {r['heading']}", "", body, ""]
            covered = {x for e in (els or []) if e.get("type") == "sources" for x in e.get("refs", [])}
            extra = [x for x in json.loads(r["sources_json"] or "[]") if x not in covered]       # fonti del blocco non già citate nel testo
            if extra:
                out += [source_line(extra, photo_links), ""]
            if r["uncertain"]:
                out += ["> **Uncertain:** the model could not fully reconstruct this passage; check against the recording.", ""]
        out += self._photo_section(photo_rows, photo_links)
        gaps = self.gaps(session_id)
        if gaps:
            out += ["## Untranscribed intervals", "",
                    "These parts of the recording could not be transcribed; the notes may be incomplete there.", ""]
            out += [f"- {self._clock(a)} - {self._clock(b)}" for a, b in gaps]
            out.append("")
        return "\n".join(out).rstrip() + "\n"

    def gaps(self, session_id: str) -> list[tuple[float, float]]:
        return [(r["start_s"], r["end_s"]) for r in self.db.query(
            "SELECT start_s,end_s FROM transcript WHERE session_id=? AND text='[untranscribed gap]' ORDER BY id", (session_id,))]

    @staticmethod
    def _clock(seconds: float) -> str:
        s = int(seconds)
        return f"{s // 3600:d}:{s % 3600 // 60:02d}:{s % 60:02d}"
