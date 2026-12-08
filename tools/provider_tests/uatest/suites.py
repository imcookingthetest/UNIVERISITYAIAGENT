"""Le prove vere e proprie. Ogni caso gia' riuscito non viene ripetuto (le quote costano)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import statistics
from pathlib import Path

from . import audio, metrics, prompts
from .clients import CallFailed, Client
from .core import ROOT, TESTDATA, BudgetError, GateError, load_manifest

SEGMENT_S, OVERLAP_S = 45.0, 1.5


class Context:
    def __init__(self, client: Client, results: Path, lectures: dict):
        self.client, self.ledger, self.gate = client, client.ledger, client.gate
        self.results, self.lectures = results, lectures
        self.metrics_path = results / "metrics.jsonl"
        self.stopped: dict[str, str] = {}   # provider -> motivo

    def save_metric(self, record: dict) -> None:
        with open(self.metrics_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def write(self, folder: str, name: str, text: str) -> str:
        path = self.results / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path.relative_to(self.results).as_posix()

    def guarded(self, provider: str, label: str, action) -> bool:
        """Esegue un caso; un limite o un blocco ferma il provider, un errore singolo no."""
        if provider in self.stopped:
            return False
        try:
            action()
            return True
        except (BudgetError, GateError) as exc:
            self.stopped[provider] = str(exc)
            print(f"  STOP {provider}: {exc}")
        except CallFailed as exc:
            print(f"  errore {label}: {exc}")
            if exc.status in (401, 402, 403, 429):
                self.stopped[provider] = str(exc)
        return False


def _slug(*parts) -> str:
    raw = "|".join(str(p) for p in parts)
    return re.sub(r"[^\w]+", "_", raw)[:60] + "_" + hashlib.sha1(raw.encode()).hexdigest()[:8]


def lecture_files(kinds=("lecture",)) -> list[dict]:
    return [e for e in load_manifest() if e.get("kind") in kinds and (ROOT / e["path"]).exists()]


def transcribe_file(ctx: Context, provider: str, model: str, entry: dict, *, test: str,
                    seconds: float = SEGMENT_S, overlap: float = OVERLAP_S, glossary: bool = False) -> dict:
    source = ROOT / entry["path"]
    lecture = ctx.lectures.get(entry.get("lecture"), {})
    language = lecture.get("language", "en")
    prompt = None
    if glossary and lecture:
        prompt = f"University lecture, {lecture['course']}. Terms: " + ", ".join(lecture["terms"]) + "."
    digest = hashlib.sha1(source.read_bytes()).hexdigest()[:8]
    case = _slug(test, provider, model, entry["path"], digest, seconds, overlap, glossary)
    merged, latencies, audio_s, neurons, routed = "", [], 0.0, 0.0, ""
    for index, (_, chunk) in enumerate(audio.split(audio.load(source), seconds, overlap)):
        seg_case = f"{case}#{index:03d}"
        file_stem = seg_case.replace("#", "_")
        previous = ctx.ledger.done(seg_case)
        if previous:
            text = (ctx.results / previous["output_path"]).read_text(encoding="utf-8")
            latencies.append(previous["latency_ms"])
            audio_s += previous["audio_s"] or 0
            neurons += previous["neurons_est"] or 0
            routed = previous["routed_via"]
        else:
            piece = ctx.results / "work" / f"{file_stem}.flac"
            audio.save(piece, chunk)
            out = ctx.client.transcribe(provider, model, piece, source, test=test, case_id=seg_case,
                                        language=language, prompt=prompt)
            text = out["text"]
            rel = ctx.write("segments", f"{file_stem}.txt", text)
            quality = [{k: s.get(k) for k in ("start", "end", "avg_logprob", "no_speech_prob")}
                       for s in out["segments"]]
            ctx.client.record_stt(out, rel, {"segments": quality, "language": language, "prompt": bool(prompt)})
            piece.unlink(missing_ok=True)
            latencies.append(out["latency_ms"])
            audio_s += out["audio_s"]
            neurons += out["neurons"]
            routed = out["routed"]
        merged = metrics.merge_overlap(merged, text)
    transcript = ctx.write("transcripts", f"{case}.txt", merged)
    record = {"test": test, "case": case, "provider": provider, "model": model, "file": entry["path"],
              "condition": entry.get("condition"), "origin": entry.get("origin"),
              "segment_s": seconds, "glossary": glossary,
              "latency_median_ms": int(statistics.median(latencies)), "latency_max_ms": max(latencies),
              "requests": len(latencies), "audio_s": round(audio_s, 1), "neurons": round(neurons, 1),
              "speed_x": round(audio_s / max(sum(latencies) / 1000, 0.001), 1),
              "transcript": transcript, "routed": routed}
    if entry.get("kind") == "silence":
        record["invented_words"] = len(merged.split())
        record["invented_text"] = merged[:300]
    else:
        scores = metrics.align(metrics.normalize(lecture["text"], language), metrics.normalize(merged, language))
        terms = metrics.term_recall(lecture["terms"], merged, language)
        record.update(wer=round(scores["wer"], 4), sub=scores["sub"], dele=scores["del"], ins=scores["ins"],
                      ref_words=scores["ref_words"], errors=scores["errors"][:25],
                      term_recall=round(terms["recall"], 3), missing_terms=terms["missing"])
    ctx.save_metric(record)
    return record


def run_audio(ctx: Context, providers: set[str] | None = None) -> None:
    for provider, model in ctx.gate.enabled_models("stt"):
        if providers and provider not in providers:
            continue
        print(f"Trascrizione: {provider}/{model}")
        for entry in lecture_files(("lecture", "silence")):
            def action(e=entry):
                r = transcribe_file(ctx, provider, model, e, test="stt")
                score = f"WER {r['wer']:.1%}, termini {r['term_recall']:.0%}" if "wer" in r \
                    else f"parole inventate {r['invented_words']}"
                print(f"  {Path(e['path']).name}: {score}, mediana {r['latency_median_ms']} ms")
            ctx.guarded(provider, entry["path"], action)


def run_segments(ctx: Context, providers: set[str] | None = None) -> None:
    calculus = [e for e in lecture_files() if e.get("lecture") == "calculus"]
    own = [e for e in calculus if e.get("origin") == "self_recorded"]
    clean = [e for e in calculus if e["path"].endswith("calculus_clean.wav")]
    if not own and not clean:
        raise SystemExit("Mancano i file di prova: esegui 'make-data'.")
    entry = (own or clean)[0]
    for provider, model in ctx.gate.enabled_models("stt"):
        if providers and provider not in providers:
            continue
        print(f"Segmenti e glossario: {provider}/{model} su {Path(entry['path']).name}")
        variants = [(30, False), (45, False), (90, False), (45, True), (30, True)]
        if provider == "wit":
            variants = [(30, False), (45, False), (90, False)]   # nessun glossario disponibile
        for seconds, glossary in variants:
            def action(s=seconds, g=glossary):
                r = transcribe_file(ctx, provider, model, entry, test="segmenti", seconds=s,
                                    overlap=2.0 if provider == "wit" else OVERLAP_S, glossary=g)
                print(f"  {s}s glossario={'si' if g else 'no'}: WER {r['wer']:.1%}, termini {r['term_recall']:.0%}")
            ctx.guarded(provider, f"{seconds}s", action)


def reference_segments(text: str, per_segment: int = 2, seconds_each: int = 20) -> list[tuple[str, str, str]]:
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    out = []
    for i in range(0, len(sentences), per_segment):
        n = i // per_segment
        stamp = f"{n * seconds_each // 60:02d}:{n * seconds_each % 60:02d}"
        out.append((f"S{n + 1:03d}", stamp, " ".join(sentences[i:i + per_segment])))
    return out


def writing_cases(lectures: dict) -> list[dict]:
    english = {k: v for k, v in lectures.items() if v["language"] == "en"}
    cases = [{"id": k, "course": v["course"], "text": v["text"], "facts": v["key_facts"]} for k, v in english.items()]
    # Una finestra lunga quanto circa 10 minuti di lezione, per misurare il consumo realistico.
    cases.append({"id": "finestra_lunga", "course": "Mixed review lecture",
                  "text": " ".join(v["text"] for v in english.values()),
                  "facts": [f for v in english.values() for f in v["key_facts"]]})
    return cases


def _write_once(ctx: Context, provider: str, model: str, case: dict, effort: str | None) -> None:
    segments = reference_segments(case["text"])
    messages = prompts.writer_messages(case["course"], segments)
    case_id = _slug("writing", provider, model, case["id"], effort, len(case["text"]), len(prompts.WRITER_SYSTEM))
    if ctx.ledger.done(case_id):
        return
    out = ctx.client.chat(provider, model, "writing", messages, test="writing", case_id=case_id,
                          max_tokens=2600, est_in_tokens=sum(len(m["content"]) for m in messages) // 3,
                          reasoning_effort=effort)
    obj = metrics.extract_json(out["content"])
    checks = metrics.check_notes(obj, {s[0] for s in segments}, case["facts"], case["text"])
    body = [f"# {case['course']} — {provider}/{model}", ""]
    operations = (obj or {}).get("operations")
    for op in operations if isinstance(operations, list) else []:
        if isinstance(op, dict):
            body += [f"## {op.get('title', '')}  `{op.get('type', '')}` {op.get('sources', [])}",
                     str(op.get("content", "")),
                     f"> Dubbio: {op['uncertainty']}" if op.get("uncertainty") else "", ""]
    if not obj:
        body += ["(JSON non valido) Risposta grezza:", "", out["content"]]
    rel = ctx.write("notes", f"{case_id}.md", "\n".join(body))
    ctx.client.record_chat(out, rel, {"checks": checks})
    ctx.save_metric({"test": "writing", "case": case_id, "provider": provider, "model": model,
                     "input": case["id"], "effort": effort, "latency_ms": out["latency_ms"],
                     "in_tok": out["in_tok"], "out_tok": out["out_tok"], "reasoning_tok": out["reasoning_tok"],
                     "neurons": round(out["neurons"], 1), "finish": out["extra"]["finish_reason"],
                     "output": rel, **checks})
    facts = f"{checks.get('facts_covered')}/{checks.get('facts_total')}" if checks["json_ok"] else "n/d"
    print(f"  {case['id']}: JSON {'ok' if checks['json_ok'] else 'NO'}, fatti {facts}, "
          f"token {out['in_tok']}/{out['out_tok']}, {out['latency_ms']} ms")


def run_writing(ctx: Context, providers: set[str] | None = None) -> None:
    for provider, model in ctx.gate.enabled_models("writing"):
        if providers and provider not in providers:
            continue
        print(f"Scrittura: {provider}/{model}")
        efforts = ["low", "medium"] if provider == "groq" else [None]
        for case in writing_cases(ctx.lectures):
            for effort in efforts:
                ctx.guarded(provider, case["id"], lambda c=case, e=effort: _write_once(ctx, provider, model, c, e))


def run_vision(ctx: Context, providers: set[str] | None = None) -> None:
    expected = json.loads((TESTDATA / "images" / "expected.json").read_text(encoding="utf-8"))
    entries = lecture_files(("image",))
    for provider, model in ctx.gate.enabled_models("vision"):
        if providers and provider not in providers:
            continue
        print(f"Visione: {provider}/{model}")
        # Prima tutte le immagini a 1600 px, poi le altre risoluzioni: se la quota finisce resta il quadro completo.
        for entry in sorted(entries, key=lambda e: (e["size"] != 1600 and e["origin"] == "synthetic", e["path"])):
            def action(e=entry):
                path = ROOT / e["path"]
                digest = hashlib.sha1(path.read_bytes()).hexdigest()[:8]
                case_id = _slug("vision", provider, model, e["path"], digest, len(prompts.VISION_PROMPT))
                if ctx.ledger.done(case_id):
                    return
                mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
                url = f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
                messages = [{"role": "user", "content": [
                    {"type": "text", "text": prompts.VISION_PROMPT},
                    {"type": "image_url", "image_url": {"url": url}}]}]
                out = ctx.client.chat(provider, model, "vision", messages, test="vision", case_id=case_id,
                                      max_tokens=2000, files=[path], est_in_tokens=2000)
                score = metrics.score_vision(out["content"], expected[e["truth"]])
                rel = ctx.write("vision", f"{case_id}.txt", out["content"])
                ctx.client.record_chat(out, rel, {"score": score})
                ctx.save_metric({"test": "vision", "case": case_id, "provider": provider, "model": model,
                                 "image": e["image"], "size": e["size"], "degraded": e.get("degraded", False),
                                 "origin": e["origin"], "latency_ms": out["latency_ms"], "in_tok": out["in_tok"],
                                 "out_tok": out["out_tok"], "neurons": round(out["neurons"], 1),
                                 "finish": out["extra"]["finish_reason"], "output": rel, **score})
                print(f"  {path.name}: {score['found']}/{score['total']}, token {out['in_tok']}/{out['out_tok']}, "
                      f"{out['latency_ms']} ms")
            ctx.guarded(provider, entry["path"], action)


def run_lecture(ctx: Context, stt: tuple[str, str], writer: tuple[str, str], minutes: int, window_min: int = 5) -> None:
    """Lezione compressa nel tempo: trascrive in sequenza e scrive gli appunti a ogni finestra."""
    import numpy as np

    files = [e for e in lecture_files() if e["path"].endswith("_clean.wav")]
    if not files:
        raise SystemExit("Mancano i file di prova: esegui 'make-data'.")
    clips = [audio.load(ROOT / e["path"]) for e in files]
    total, parts, i = 0, [], 0
    while total < minutes * 60 * audio.RATE:
        parts.append(clips[i % len(clips)])
        total += len(parts[-1])
        i += 1
    long_path = TESTDATA / "audio" / "synthetic" / f"lecture_{minutes}min.wav"
    audio.save(long_path, np.concatenate(parts)[: minutes * 60 * audio.RATE])
    audio.entry(long_path, origin="synthetic", kind="long", condition=f"lezione ripetuta di {minutes} min")
    window, latencies, summary, windows = [], [], "", 0
    segments = audio.split(audio.load(long_path), SEGMENT_S, OVERLAP_S)
    for index, (start, chunk) in enumerate(segments):
        case = f"lecture_{_slug(stt[0], stt[1], minutes)}#{index:03d}"
        file_stem = case.replace("#", "_")

        def do_stt():
            if ctx.ledger.done(case):
                return
            piece = ctx.results / "work" / f"{file_stem}.flac"
            audio.save(piece, chunk)
            out = ctx.client.transcribe(*stt, piece, long_path, test="lecture", case_id=case,
                                        language="en", prompt=None)
            ctx.client.record_stt(out, ctx.write("segments", f"{file_stem}.txt", out["text"]), {})
            piece.unlink(missing_ok=True)

        if not ctx.guarded(stt[0], case, do_stt):
            break
        row = ctx.ledger.done(case)
        text = (ctx.results / row["output_path"]).read_text(encoding="utf-8")
        window.append((f"S{index + 1:03d}", f"{int(start) // 60:02d}:{int(start) % 60:02d}", text))
        latencies.append(row["latency_ms"])
        if len(window) * (SEGMENT_S - OVERLAP_S) >= window_min * 60 or index == len(segments) - 1:
            wcase = f"lecture_w{windows}_{_slug(writer[0], writer[1], minutes, window_min)}"

            def do_write():
                nonlocal summary
                done = ctx.ledger.done(wcase)
                if done:
                    summary = json.loads(done["extra"]).get("summary", "")
                    return
                messages = prompts.writer_messages("Mixed review lecture", window, summary)
                out = ctx.client.chat(*writer, "writing", messages, test="lecture", case_id=wcase,
                                      max_tokens=2600, est_in_tokens=sum(len(m["content"]) for m in messages) // 3)
                obj = metrics.extract_json(out["content"]) or {}
                summary = str(obj.get("summary", summary))
                ctx.client.record_chat(out, ctx.write("notes", f"{wcase}.json", out["content"]), {"summary": summary})
                ctx.save_metric({"test": "lecture", "case": wcase, "provider": writer[0], "model": writer[1],
                                 "window": windows + 1, "latency_ms": out["latency_ms"], "in_tok": out["in_tok"],
                                 "out_tok": out["out_tok"], "neurons": round(out["neurons"], 1),
                                 "json_ok": bool(obj)})
                print(f"  finestra {windows + 1}: appunti in {out['latency_ms']} ms")

            ctx.guarded(writer[0], wcase, do_write)
            window, windows = [], windows + 1
    if latencies:
        print(f"Lezione di prova: {len(latencies)} segmenti, {windows} finestre, "
              f"latenza mediana trascrizione {int(statistics.median(latencies))} ms")
