"""Metriche di trascrizione, unione dei segmenti e controlli sugli appunti."""
from __future__ import annotations

import re

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
         "sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def number_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + ("" if rest == 0 else " " + number_words(rest))
    if n < 10000:
        rest = n % 1000
        return number_words(n // 1000) + " thousand" + ("" if rest == 0 else " " + number_words(rest))
    return str(n)


def normalize(text: str, language: str = "en") -> list[str]:
    text = text.lower().replace("’", "'").replace("-", " ")
    if language == "en":
        text = re.sub(r"\d+", lambda m: f" {number_words(int(m.group()))} ", text)
    text = re.sub(r"[^\w\s']", " ", text)
    return [w.strip("'") for w in text.split() if w.strip("'")]


def align(ref: list[str], hyp: list[str]) -> dict:
    """Distanza di edit a livello di parola, con l'elenco degli errori."""
    n, m = len(ref), len(hyp)
    dist = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dist[i][0] = i
    for j in range(m + 1):
        dist[0][j] = j
    for i in range(1, n + 1):
        row, prev = dist[i], dist[i - 1]
        for j in range(1, m + 1):
            row[j] = min(prev[j - 1] + (ref[i - 1] != hyp[j - 1]), prev[j] + 1, row[j - 1] + 1)
    i, j = n, m
    sub = dele = ins = 0
    errors = []
    while i or j:
        if i and j and dist[i][j] == dist[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            if ref[i - 1] != hyp[j - 1]:
                sub += 1
                errors.append(f"{ref[i - 1]} -> {hyp[j - 1]}")
            i, j = i - 1, j - 1
        elif i and dist[i][j] == dist[i - 1][j] + 1:
            dele += 1
            errors.append(f"{ref[i - 1]} -> (manca)")
            i -= 1
        else:
            ins += 1
            errors.append(f"(aggiunta) -> {hyp[j - 1]}")
            j -= 1
    return {"wer": (sub + dele + ins) / max(n, 1), "sub": sub, "del": dele, "ins": ins,
            "ref_words": n, "errors": errors[::-1]}


def term_recall(terms: list[str], hyp: str, language: str = "en") -> dict:
    haystack = " " + " ".join(normalize(hyp, language)) + " "
    missing = [t for t in terms if " " + " ".join(normalize(t, language)) + " " not in haystack]
    return {"recall": 1 - len(missing) / max(len(terms), 1), "missing": missing, "total": len(terms)}


def merge_overlap(previous: str, new: str, window: int = 14) -> str:
    """Unisce due trascrizioni consecutive togliendo le parole ripetute nella sovrapposizione.

    Cerca la piu' lunga coincidenza esatta (senza punteggiatura) tra la coda del testo precedente e
    l'inizio del nuovo, tollerando fino a due parole spezzate sui bordi.
    """
    if not previous:
        return new.strip()
    prev_words, new_words = previous.split(), new.split()
    key = lambda w: re.sub(r"\W", "", w.lower())
    tail, head = [key(w) for w in prev_words], [key(w) for w in new_words]
    best = (0, 0, 0)  # lunghezza, parole tolte in coda, parole saltate in testa
    for drop in range(3):
        for skip in range(3):
            limit = min(window, len(tail) - drop, len(head) - skip)
            for size in range(limit, 0, -1):
                if tail[len(tail) - drop - size:len(tail) - drop] == head[skip:skip + size]:
                    # Una sola parola corta puo' coincidere per caso: serve una parola lunga.
                    if size == 1 and (len(head[skip]) < 5 or drop or skip):
                        continue
                    if size > best[0]:
                        best = (size, drop, skip)
                    break
    size, drop, skip = best
    if size:
        prev_words = prev_words[:len(prev_words) - drop]
        new_words = new_words[skip + size:]
    return " ".join(prev_words + new_words)


def extract_json(text: str) -> dict | None:
    """Estrae il primo oggetto JSON, tollerando blocchi di codice e testo attorno."""
    import json

    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and ("operations" in obj or "text" in obj or "formulas_latex" in obj):
            return obj
    return None


def latex_balanced(text: str) -> bool:
    unescaped = re.sub(r"\\\$", "", text)
    if len(re.findall(r"\$\$", unescaped)) % 2:
        return False
    if len(re.findall(r"\$", unescaped.replace("$$", ""))) % 2:
        return False
    braces = re.sub(r"\\[{}]", "", unescaped)
    depth = 0
    for ch in braces:
        depth += {"{": 1, "}": -1}.get(ch, 0)
        if depth < 0:
            return False
    return depth == 0


def check_notes(obj: dict | None, valid_ids: set[str], key_facts: list[list[str]], source_text: str) -> dict:
    """Controlli automatici; la correttezza didattica va comunque letta da una persona."""
    if not obj or not isinstance(obj.get("operations"), list) or not obj["operations"]:
        return {"json_ok": False}
    ops = [o for o in obj["operations"] if isinstance(o, dict)]
    contents = " ".join(f"{o.get('title', '')} {o.get('content', '')}" for o in ops)
    lowered = contents.lower()
    cited = [o.get("sources") or [] for o in ops]
    unsourced = sum(1 for s in cited if not s)
    unknown = sorted({str(i) for s in cited if isinstance(s, list) for i in s if str(i) not in valid_ids})
    covered = [alts for alts in key_facts if any(a.lower() in lowered for a in alts)]
    src_numbers = set(re.findall(r"\d+(?:\.\d+)?", source_text))
    src_numbers |= {str(i) for i in range(0, 4)}
    spoken = " " + " ".join(normalize(source_text)) + " "
    extra_numbers = sorted({x for x in re.findall(r"(?<![\w.])\d{2,}(?:\.\d+)?", contents)
                            if x not in src_numbers and f" {' '.join(normalize(x))} " not in spoken})
    return {"json_ok": True, "blocks": len(ops), "unsourced_blocks": unsourced, "unknown_sources": unknown,
            "latex_ok": all(latex_balanced(o.get("content", "")) for o in ops),
            "facts_covered": len(covered), "facts_total": len(key_facts),
            "numbers_not_in_source": extra_numbers, "words": len(contents.split())}


def normalize_latex(text: str) -> str:
    t = text.lower().replace("\\\\", "\\")
    t = re.sub(r"\\(left|right|,|;|!|quad|qquad|displaystyle|mathrm|text|operatorname)", "", t)
    t = t.replace("\\dfrac", "\\frac").replace("\\to", "\\rightarrow").replace("\\implies", "\\rightarrow")
    t = re.sub(r"([\^_])\{(\w)\}", r"\1\2", t)
    return re.sub(r"[\s${}]", "", t)


def score_vision(answer: str, expected: list[list[str]]) -> dict:
    obj = extract_json(answer)
    if obj:
        parts = [str(obj.get("text", "")), str(obj.get("description", ""))]
        parts += [str(f) for f in obj.get("formulas_latex") or []]
        flat = "\n".join(parts)
    else:
        flat = answer
    hay_text = " ".join(flat.lower().split())
    hay_math = normalize_latex(flat)
    missing = []
    for alts in expected:
        if not any(a.lower() in hay_text or normalize_latex(a) in hay_math for a in alts):
            missing.append(alts[0])
    uncertain = (obj or {}).get("uncertain") or []
    return {"json_ok": obj is not None, "found": len(expected) - len(missing), "total": len(expected),
            "missing": missing, "declared_uncertain": len(uncertain)}
