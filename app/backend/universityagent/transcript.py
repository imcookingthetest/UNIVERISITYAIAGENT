"""Unione dei blocchi trascritti in ordine, con rimozione delle parole duplicate dovute alla sovrapposizione."""
from __future__ import annotations

import json
import re

from .providers.base import Segment

_NORM = re.compile(r"[^\w]+", re.UNICODE)


def norm(word: str) -> str:
    return _NORM.sub("", word.lower())


def overlap_skip(prev_words: list[str], new_words: list[str], max_check: int = 40, min_match: int = 2,
                 max_lead: int = 2) -> int:
    """Quante parole iniziali di new_words ripetono la coda di prev_words (tollera 0-2 parole spezzate all'inizio)."""
    p = [norm(w) for w in prev_words[-max_check:]]
    n = [norm(w) for w in new_words[:max_check + max_lead]]
    def same(a: str, b: str, fuzzy: bool) -> bool:
        # la prima parola del blocco può essere tagliata dal confine: "isolated" / "olated"
        return a == b or (fuzzy and min(len(a), len(b)) >= 4 and (a.endswith(b) or b.endswith(a)))

    best = 0
    for lead in range(0, max_lead + 1):
        for k in range(min(len(p), len(n) - lead), min_match - 1, -1):
            if k <= 0:
                continue
            if p[-k + 1:] == n[lead + 1:lead + k] if k > 1 else False:
                if same(p[-k], n[lead], fuzzy=k >= 2):
                    best = max(best, lead + k)
                    break
    return best


def overlap_merge(prev_words: list[str], new_words: list[str], max_check: int = 40, min_match: int = 2,
                  max_lead: int = 2) -> tuple[int, bool]:
    """Come overlap_skip, ma riconosce anche l'ultima parola del blocco precedente TAGLIATA dal confine
    ("... law gives m." + "law gives ma equals ..."; "... is large." + "is larger than ...").
    Ritorna (parole iniziali da togliere al nuovo blocco, se togliere l'ultima parola troncata del precedente).
    Caso visto nel test reale con Cloudflare Whisper del 2026-12-02."""
    skip = overlap_skip(prev_words, new_words, max_check, min_match, max_lead)
    if skip:
        return skip, False
    p = [norm(w) for w in prev_words[-max_check:]]
    n = [norm(w) for w in new_words[:max_check + max_lead]]
    if not p or not p[-1]:
        return 0, False
    for lead in range(0, max_lead + 1):
        for k in range(min(len(p), len(n) - lead), min_match, -1):   # k parole del precedente, l'ultima troncata
            exact = k - 1
            head, body = p[-k], p[-k + 1:-1]
            first_new = n[lead]
            if body != n[lead + 1:lead + exact]:
                continue
            if not (head == first_new or (min(len(head), len(first_new)) >= 4 and
                                          (head.endswith(first_new) or first_new.endswith(head)))):
                continue
            cut = n[lead + exact]
            if cut != p[-1] and cut.startswith(p[-1]):
                return lead + exact, True
    return 0, False


def trim_segments(segments: list[Segment], skip_words: int) -> list[Segment]:
    out: list[Segment] = []
    for seg in segments:
        words = seg.text.split()
        if skip_words >= len(words):
            skip_words -= len(words)
            continue
        if skip_words:
            frac = skip_words / len(words)
            seg = Segment(seg.start + (seg.end - seg.start) * frac, seg.end, " ".join(words[skip_words:]))
            skip_words = 0
        out.append(seg)
    return out


def segments_to_json(segments: list[Segment]) -> str:
    return json.dumps([{"start": s.start, "end": s.end, "text": s.text} for s in segments])


def segments_from_json(raw: str) -> list[Segment]:
    return [Segment(d["start"], d["end"], d["text"]) for d in json.loads(raw)]


def advance_transcript(db, session_id: str) -> int:
    """Unisce i blocchi nell'ordine, solo se tutti i precedenti sono conclusi (done o failed). Ritorna i blocchi uniti."""
    merged = 0
    while True:
        with db.tx() as conn:
            s = conn.execute("SELECT merged_through FROM sessions WHERE id=?", (session_id,)).fetchone()
            nxt = s["merged_through"] + 1
            chunk = conn.execute("SELECT * FROM audio_chunks WHERE session_id=? AND idx=?", (session_id, nxt)).fetchone()
            if not chunk or chunk["status"] not in ("done", "failed"):
                return merged
            if chunk["status"] == "done":
                segs = [Segment(x.start + chunk["start_s"], x.end + chunk["start_s"], x.text)
                        for x in segments_from_json(chunk["result_json"] or "[]")]
                tail = conn.execute("SELECT id,text FROM transcript WHERE session_id=? ORDER BY id DESC LIMIT 12",
                                    (session_id,)).fetchall()
                prev_words = " ".join(r["text"] for r in reversed(tail)).split()
                new_words = " ".join(x.text for x in segs).split()
                skip, drop_last = overlap_merge(prev_words, new_words)
                if drop_last and tail:   # ultima parola del blocco precedente troncata dal confine: vale quella intera
                    kept = tail[0]["text"].split()[:-1]
                    if kept:
                        conn.execute("UPDATE transcript SET text=? WHERE id=?", (" ".join(kept), tail[0]["id"]))
                    else:
                        conn.execute("DELETE FROM transcript WHERE id=?", (tail[0]["id"],))
                segs = trim_segments(segs, skip)
                for x in segs:
                    conn.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text,provider,model,is_mock)"
                                 " VALUES(?,?,?,?,?,?,?,?)",
                                 (session_id, nxt, x.start, x.end, x.text, chunk["provider"], chunk["model"], chunk["is_mock"]))
            else:  # blocco non trascritto: lacuna dichiarata, mai ignorata in silenzio
                conn.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text,provider,model,is_mock)"
                             " VALUES(?,?,?,?,?,NULL,NULL,0)",
                             (session_id, nxt, chunk["start_s"], chunk["end_s"], "[untranscribed gap]"))
            conn.execute("UPDATE sessions SET merged_through=? WHERE id=?", (nxt, session_id))
            merged += 1
