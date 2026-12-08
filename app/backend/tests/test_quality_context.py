"""Quality Agent: contesto efficiente e revisione incrementale (correzione dopo l'audit del test reale di 1 ora).

Baseline del test reale (provider_calls di Gemini 3.5 Flash-Lite, 4 richieste riuscite): 5.243-8.115 token in ingresso per richiesta,
perché a ogni revisione il modello riceveva fino a 20.000 caratteri di appunti più 20.000 di trascrizione (testa e coda della lezione
intera, mai la parte centrale). Qui si prova, con provider FINTI e dati sintetici, che:
- la dimensione di una richiesta non cresce con la lunghezza della lezione;
- i blocchi non cambiati non vengono rivisti di nuovo;
- il passaggio di lezione a cui un blocco si riferisce arriva davvero al modello, anche a metà lezione;
- un finding che afferma una contraddizione senza citazione verificabile non diventa mai una correzione automatica.
Provarlo con adapter finti NON è una prova su un provider reale.
"""
from __future__ import annotations

import json
import re

import pytest

from helpers import make_app, mock_only_cfg
from universityagent import quality
from universityagent.providers.mock import MockChat, default_handler
from universityagent.config import Settings

N_SEGMENTS = 400                      # lezione sintetica di ~5 ore di trascrizione: 400 segmenti da 45 s


def _row(i: int, text: str | None = None) -> dict:
    return {"start_s": i * 45.0, "end_s": i * 45.0 + 44.0,
            "text": text or f"segment {i} talks about quantity{i}x and also about lemma{i}y with details of case{i}z in the middle of the lecture"}


def _index(n: int = N_SEGMENTS) -> quality.TranscriptIndex:
    return quality.TranscriptIndex([_row(i) for i in range(n)])


# ------------------------------------------------------------------ funzioni deterministiche
def test_short_transcript_is_sent_whole_and_long_one_is_not():
    short = quality.TranscriptIndex([_row(i) for i in range(5)])
    assert len(short.excerpts("anything", [], 2500)) == 5                      # sta nel tetto: tutta, nessuna selezione
    long = _index()
    assert long.total_chars > 20000
    assert len(long.excerpts("anything", [], 2500)) < N_SEGMENTS


def test_excerpts_follow_the_block_not_the_head_and_tail_of_the_lecture():
    idx = _index()
    middle = 211                                                              # a metà lezione: il vecchio codice non la inviava mai
    block = f"The lecturer proves lemma{middle}y and then quantity{middle}x for case{middle}z."
    chosen = idx.excerpts(block, [], 2500)
    assert middle in {s.idx for s in chosen}                                  # trovata per le parole rare in comune
    assert sum(len(s.text) + 8 for s in chosen) <= 2500                       # tetto rispettato
    assert 0 not in {s.idx for s in chosen} and N_SEGMENTS - 1 not in {s.idx for s in chosen}
    cited = idx.excerpts("generic text without rare words", [middle * 45.0 + 10], 2500)    # solo il tempo citato dal blocco
    assert middle in {s.idx for s in cited}


def test_anchors_come_from_sources_and_element_times():
    block = {"sources_json": json.dumps(["t:03:10", "img:5", "doc:2/slide 12"]), "elements_json": json.dumps([{"type": "text", "at": "12:30"}, "x"])}
    assert quality.TranscriptIndex.anchors_of(block) == [190, 750]
    assert quality.TranscriptIndex.anchors_of({"sources_json": "not json", "elements_json": None}) == []


def test_batches_cap_blocks_and_characters_and_keep_order():
    items = [{"id": str(i), "text": "x" * 1200} for i in range(10)]
    batches = quality.plan_batches(items)
    assert [it["id"] for b in batches for it in b] == [str(i) for i in range(10)]
    assert all(len(b) <= quality.MAX_BLOCKS_PER_REQUEST and (len(b) == 1 or sum(len(i["text"]) for i in b) <= quality.NOTES_CHARS_PER_REQUEST) for b in batches)
    huge = quality.plan_batches([{"id": "a", "text": "y" * 30000}, {"id": "b", "text": "z"}])
    assert [len(b) for b in huge] == [1, 1]                                    # un blocco lungo sta da solo


def test_contradiction_without_verifiable_quote_never_becomes_a_correction():
    excerpts = "[03:10] the derivative of x squared is two x"
    kind, sev, note = quality.vet_finding("inconsistent", "high", "it is three x", excerpts, True)
    assert kind == "uncertain" and sev == "low" and "quote not found" in note
    kind, sev, _ = quality.vet_finding("inconsistent", "high", "derivative of x squared is two x", excerpts, True)
    assert (kind, sev) == ("inconsistent", "high")                             # citazione presente negli estratti inviati
    assert quality.vet_finding("unsupported", "high", "", excerpts, False)[0] == "uncertain"   # nessun estratto: non si può giudicare
    assert quality.vet_finding("grammar", "low", "", excerpts, True)[0] == "grammar"           # la grammatica non ha bisogno di una fonte


def test_uncovered_passages_are_found_once_and_skipped_when_covered():
    idx = quality.TranscriptIndex([_row(i, " ".join(f"concept{i}{j}" for j in range(40))) for i in range(6)])
    notes_covering_first_only = " ".join(f"concept0{j}" for j in range(40))
    gaps = idx.uncovered(notes_covering_first_only, set())
    assert gaps and all(k.startswith("gap:") for k, _ in gaps) and len(gaps) <= quality.GAPS_PER_REVIEW
    assert idx.uncovered(notes_covering_first_only, {k for k, _ in gaps}) != gaps          # già verificati: non si rimandano
    everything = " ".join(" ".join(f"concept{i}{j}" for j in range(40)) for i in range(6))
    assert idx.uncovered(everything, set()) == []


# ------------------------------------------------------------------ revisione incrementale (provider finti)
def _lesson_with_notes(tmp_path, handler, *, blocks: int = 12):
    sent: list[str] = []

    def h(messages):
        system = messages[0]["content"]
        if system.startswith("You review"):
            sent.append(messages[-1]["content"])
            return handler(messages)
        return default_handler(messages)

    app, clock = make_app(tmp_path, cfg=mock_only_cfg(), chat=MockChat(h), settings=Settings(allow_mock=True))
    app.sent = sent
    cid = app.lessons.create_course("C")
    sid = "L"
    app.db.execute("INSERT INTO sessions(id,course_id,title,state,topic,rolling_summary) VALUES(?,?,'long','processing','Analysis','A long course.')", (sid, cid))
    for i in range(N_SEGMENTS):
        r = _row(i)
        app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES(?,?,?,?,?)", (sid, i, r["start_s"], r["end_s"], r["text"]))
    ops = [{"op": "add", "heading": f"Part {k}", "markdown": f"- lemma{k * 30}y and quantity{k * 30}x are used in case{k * 30}z. " + "Detail. " * 60,
            "sources": [f"t:{(k * 30 * 45) // 60:02d}:{(k * 30 * 45) % 60:02d}"]} for k in range(blocks)]
    app.notes.apply_ops(sid, ops, base_version=0)
    return app, clock, sent


def test_request_size_is_bounded_regardless_of_lecture_length(tmp_path):
    app, _, sent = _lesson_with_notes(tmp_path, lambda m: json.dumps({"findings": []}))
    new, remaining = app.orchestrator.quality.review_pass("L", final=True)
    reviews = _reviews(sent)
    assert remaining == 0 and len(reviews) == 3                                # 12 blocchi: gruppi da massimo 4
    longest = max(len(s) for s in sent)                                        # compreso il passo di completezza
    assert longest < 16000                                                     # il vecchio codice: fino a ~40.000 caratteri per richiesta
    # ogni richiesta contiene gli estratti pertinenti ai propri blocchi, anche a metà lezione
    for s in reviews:
        for k in map(int, re.findall(r"lemma(\d+)y and quantity", s.split("TRANSCRIPT EXCERPTS", 1)[0])):
            assert f"lemma{k}y" in s.split("TRANSCRIPT EXCERPTS", 1)[1]
    assert quality.EXCERPT_CHARS_PER_REQUEST + quality.NOTES_CHARS_PER_REQUEST + quality.CONTEXT_CHARS + 3000 > longest


def _reviews(sent: list[str]) -> list[str]:
    """Richieste di revisione dei blocchi (il passo di completezza è un'altra richiesta, con altri passaggi di trascrizione)."""
    return [s for s in sent if "NOTES TO REVIEW" in s]


def test_unchanged_blocks_are_not_reviewed_again_and_only_the_changed_one_is(tmp_path):
    app, _, sent = _lesson_with_notes(tmp_path, lambda m: json.dumps({"findings": []}), blocks=6)
    app.orchestrator.quality.review_pass("L", final=True)
    first = len(_reviews(sent))
    assert first == 2                                                          # 6 blocchi: gruppi da 4 e 2
    app.orchestrator.quality.review_pass("L", final=True)
    assert len(_reviews(sent)) == first                                        # niente è cambiato: zero revisioni in più
    b = app.notes.blocks("L")[2]
    app.notes.user_edit("L", b["id"], f"- lemma{2 * 30}y was corrected by the student. quantity{2 * 30}x unchanged.")
    app.orchestrator.quality.review_pass("L", final=True)
    reviews = _reviews(sent)
    assert len(reviews) == first + 1                                           # una sola richiesta, solo per il blocco modificato
    assert "was corrected by the student" in reviews[-1] and reviews[-1].count("[block:") == 1


def test_a_retry_resumes_from_the_batches_not_yet_checked(tmp_path):
    state = {"bad": {2, 3}, "n": 0}                                            # 2ª richiesta e la sua unica correzione: risposta inutilizzabile

    def handler(messages):
        state["n"] += 1
        if state["n"] in state["bad"]:
            return "not json at all"
        return json.dumps({"findings": []})

    app, _, sent = _lesson_with_notes(tmp_path, handler, blocks=12)
    with pytest.raises(Exception):
        app.orchestrator.quality.review_pass("L", final=True)
    done = app.db.one("SELECT COUNT(*) n FROM quality_reviews WHERE session_id='L' AND block_id NOT LIKE 'gap:%'")["n"]
    assert done == 4                                                           # il primo gruppo è salvato: un nuovo giro non lo rifà
    bad_rows = app.db.one("SELECT COUNT(*) n FROM provider_calls WHERE ok=0 AND error_class='invalid_output'")["n"]
    assert bad_rows == 2                                                       # le due risposte inutilizzabili non contano come riuscite
    state["bad"] = set()
    before = len(_reviews(sent))
    new, remaining = app.orchestrator.quality.review_pass("L", final=True)
    assert remaining == 0 and len(_reviews(sent)) - before == 2                # solo i due gruppi che mancavano (8 blocchi)


def test_review_pass_stops_at_the_request_cap_and_reports_what_is_left(tmp_path):
    app, _, sent = _lesson_with_notes(tmp_path, lambda m: json.dumps({"findings": []}), blocks=12)
    new, remaining = app.orchestrator.quality.review_pass("L", final=True, max_requests=1)
    assert len(sent) == 1 and remaining == 8                                   # i blocchi rimasti passano a un task di continuazione


def test_finding_with_a_quote_from_the_excerpt_is_kept_and_one_without_is_downgraded(tmp_path):
    def handler(messages):
        body = messages[-1]["content"]
        if "NOTES TO REVIEW" not in body:                                      # passo di completezza: qui nessun finding
            return json.dumps({"findings": []})
        bid = re.findall(r"\[block:(\w+)\]", body)[0]
        line = re.search(r"\[\d\d:\d\d\] (.+)", body.split("TRANSCRIPT EXCERPTS", 1)[1]).group(1)
        quote = " ".join(line.split()[:6])
        return json.dumps({"findings": [
            {"block_id": bid, "kind": "formula", "severity": "high", "detail": "sign differs from the lecture", "evidence": quote},
            {"block_id": bid, "kind": "inconsistent", "severity": "high", "detail": "contradicts the lecture", "evidence": "words that nobody ever said here"}]})

    app, _, _ = _lesson_with_notes(tmp_path, handler, blocks=1)
    app.orchestrator.quality.review_pass("L", final=True)
    rows = {r["kind"]: r for r in app.db.query("SELECT kind,severity,detail FROM quality_findings WHERE session_id='L'")}
    assert "formula" in rows and rows["formula"]["severity"] == "high"
    assert "uncertain" in rows and rows["uncertain"]["severity"] == "low" and "quote not found" in rows["uncertain"]["detail"]
    ids = [r["id"] for r in app.db.query("SELECT id FROM quality_findings WHERE session_id='L'")]
    corr = app.orchestrator.quality.correctable("L", ids)
    assert [app.db.one("SELECT kind FROM quality_findings WHERE id=?", (i,))["kind"] for i in corr] == ["formula"]    # la contraddizione non verificata non si corregge da sola
