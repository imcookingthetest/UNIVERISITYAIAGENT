"""Benchmark v2 (2026-12-02): stessi materiali SINTETICI per tutti i modelli comparabili, Gemini e Cloudflare.

Compiti: stt (file), stt_live (streaming), writing (lezione + slide), writing_long (5 lezioni di fila),
vision (piano inclinato + pagina scritta a mano), quality (appunti con 5 errori inseriti apposta).

Regole del codice:
- solo modelli in ALLOW (ID verificati con ListModels / catalogo Cloudflare e gratuiti secondo le pagine prezzi);
- ritmo per modello: al massimo l'80% di RPM e RPD letti in AI Studio (Cloudflare: tetto di Neurons);
- una sola richiesta per modello e compito, più al massimo UNA correzione se il JSON non è valido;
- ci si ferma al primo 429 / quota esaurita per quel modello; i risultati sono salvati man mano (JSONL).
Uso: .venv\\Scripts\\python.exe app\\backend\\live\\bench_v2.py --provider gemini --tasks writing,vision [--models a,b] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "app" / "backend"))
sys.path.insert(0, str(ROOT / "app" / "backend" / "live"))
sys.path.insert(0, str(ROOT / "tools" / "provider_tests"))

import _guard  # noqa: E402
_guard.require_opt_in("bench_v2")   # chiama provider reali: serve UA_ALLOW_LIVE_AI=1

import soundfile as sf  # noqa: E402

from provider_bench import (BENCH, CF_API, QUALITY_SYSTEM, VISION_SYSTEM, WRITING_SYSTEM, has_any, latex_balanced,  # noqa: E402
                            run_chat, score_writing, sentences)
from universityagent.agents import extract_json  # noqa: E402
from universityagent.materials import prepare_image  # noqa: E402
from universityagent.providers.base import ProviderError, QuotaExhausted, Segment  # noqa: E402
from universityagent.providers.http import CloudflareStt, GeminiChat, GeminiStt, OpenAICompatChat  # noqa: E402
from universityagent.secrets_store import get_secret, redact  # noqa: E402
from uatest.metrics import align, normalize, number_words, term_recall  # noqa: E402

OUT = ROOT / "results" / "live" / "bench_v2"
TESTDATA = ROOT / "testdata"

# ------------------------------------------------------------------ allowlist (ID verificati il 2026-12-02)
# limiti: RPM, TPM, RPD letti in AI Studio (livello gratuito) per il progetto della chiave
GEMINI = {
    "gemini-4-hydrogen": {"display": "Gemini 4 Hydrogen", "rpm": 5, "tpm": 250_000, "rpd": 20},
    "gemini-3.8-flash": {"display": "Gemini 3.8 Flash", "rpm": 5, "tpm": 250_000, "rpd": 20},
    "gemini-3.6-flash": {"display": "Gemini 3.6 Flash", "rpm": 5, "tpm": 250_000, "rpd": 20},
    "gemini-3-flash-preview": {"display": "Gemini 3 Flash", "rpm": 5, "tpm": 250_000, "rpd": 20},
    "gemini-3.5-flash-lite": {"display": "Gemini 3.5 Flash Lite", "rpm": 15, "tpm": 250_000, "rpd": 500},
    "gemini-3.1-flash-lite": {"display": "Gemini 3.1 Flash Lite", "rpm": 15, "tpm": 250_000, "rpd": 500},
    "gemma-4-26b-a4b-it": {"display": "Gemma 4 26B", "rpm": 30, "tpm": 16_000, "rpd": 14_400},
    "gemma-4-31b-it": {"display": "Gemma 4 31B", "rpm": 30, "tpm": 16_000, "rpd": 14_400},
    "gemini-3.5-transcribe": {"display": "Gemini 3.5 Transcribe", "rpm": 3, "tpm": 10_000, "rpd": 25},
}
GEMINI_LIVE = {   # bidiGenerateContent; RPM/RPD "illimitati" in AI Studio, TPM indicato
    "gemini-3.5-transcribe-live": {"display": "Gemini 3.5 Transcribe Live", "tpm": 20_000, "kind": "transcriber"},
    "gemini-4-live": {"display": "Gemini 4 Live", "tpm": 65_000, "kind": "conversational"},
    "gemini-3.8-live": {"display": "Gemini 3.8 Live", "tpm": 65_000, "kind": "conversational"},
    "gemini-3.1-flash-live-preview": {"display": "Gemini 3 Flash Live (API: 3.1 Flash Live Preview)", "tpm": 65_000,
                                      "kind": "conversational"},
    "gemini-2.5-flash-native-audio-preview-12-2025": {"display": "Gemini 2.5 Flash Native Audio Dialog", "tpm": 1_000_000,
                                                      "kind": "native-audio"},
}
CF = {
    "@cf/openai/gpt-oss-120b": (31818, 68182, False),
    "@cf/mistralai/mistral-small-3.1-24b-instruct": (31876, 50488, True),
    "@cf/google/gemma-4-26b-a4b-it": (9091, 27273, True),
    "@cf/meta/llama-4-scout-17b-16e-instruct": (24545, 77273, True),
    "@cf/openai/gpt-oss-20b": (18182, 27273, False),
}
TASK_MODELS = {
    "gemini": {
        "writing": ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview",
                    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-26b-a4b-it", "gemma-4-31b-it"],
        "vision": ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview",
                   "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-26b-a4b-it", "gemma-4-31b-it"],
        "quality": ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite",
                    "gemma-4-26b-a4b-it", "gemma-4-31b-it"],
        "stt": ["gemini-3.5-transcribe"],
        "stt_live": list(GEMINI_LIVE),
    },
    "cloudflare": {
        "writing": ["@cf/openai/gpt-oss-120b", "@cf/mistralai/mistral-small-3.1-24b-instruct", "@cf/google/gemma-4-26b-a4b-it"],
        "vision": ["@cf/google/gemma-4-26b-a4b-it", "@cf/mistralai/mistral-small-3.1-24b-instruct",
                   "@cf/meta/llama-4-scout-17b-16e-instruct"],
        "quality": ["@cf/openai/gpt-oss-120b", "@cf/mistralai/mistral-small-3.1-24b-instruct", "@cf/openai/gpt-oss-20b"],
        "stt": ["@cf/openai/whisper-large-v3-turbo"],
    },
}
TASK_MODELS["gemini"]["writing_long"] = TASK_MODELS["gemini"]["writing"]
TASK_MODELS["cloudflare"]["writing_long"] = TASK_MODELS["cloudflare"]["writing"]
CF_CAP = 3000.0
MAX_TOKENS = {"writing": 8000, "writing_long": 12000, "vision": 4000, "quality": 4000}

# ------------------------------------------------------------------ dataset v2
MATERIAL = ("Slide 12 - Inclined plane with friction (course handout)\n"
            "- Forces: weight mg, normal force N, kinetic friction f_k = mu_k N.\n"
            "- Result: a = g (sin(theta) - mu_k cos(theta)).\n"
            "Slide 13 - Typical kinetic friction coefficients (approximate)\n"
            "- rubber on dry asphalt: 0.7\n- wood on wood: 0.3\n- steel on ice: 0.02\n"
            "- Values depend on surface condition; use them only as orders of magnitude.")
MATERIAL_FACTS = [["0.02"], ["steel on ice"], ["rubber", "asphalt"]]

PLANTED = [
    ("b1", "Forces on the block", "Weight $mg$ (down), normal force $N = mg\\cos\\theta$, kinetic friction "
     "$f = \\mu N$ pointing up the slope."),
    ("b2", "Acceleration along the slope", "Newton's second law gives $a = g(\\sin\\theta + \\mu\\cos\\theta)$."),
    ("b3", "Dependence on mass", "The acceleration is proportional to the mass of the block."),
    ("b4", "Numerical example", "With $\\theta = 30^\\circ$, $\\mu = 0.3$, $g = 9.81\\,\\mathrm{m/s^2}$: "
     "$a \\approx 3.5\\,\\mathrm{m/s^2}$."),
    ("b5", "Historical note", "This result was first derived by Galileo in 1638 using inclined planes."),
]
ERRORS = {   # errore inserito -> parole che lo identificano in un finding
    "formula": (["b2"], ["sign", "minus", "- \\mu", "-\\mu", "−", "subtract", "should be \\sin", "sin θ − μ", "sinθ - μ"]),
    "contradiction": (["b3"], ["independent", "does not depend", "cancel", "proportional"]),
    "number": (["b4"], ["3.5", "2.36", "2.4"]),
    "missing": ([None, "null", ""], ["tan", "static friction", "slides only", "sliding condition"]),
    "unsupported": (["b5"], ["galileo", "1638", "historical", "not mentioned", "not in the transcript", "unsupported"]),
}


def lecture_set() -> dict:
    lec = json.loads((TESTDATA / "lectures.json").read_text(encoding="utf-8"))
    inc = json.loads((BENCH / "bench.json").read_text(encoding="utf-8"))["lecture"]
    parts = [("Calculus", lec["calculus"]), ("Experimental Physics for AI", lec["physics_ai"]),
             ("Computer Programming", lec["programming"]), ("Computational Logic", lec["logic"]),
             ("Experimental Physics", inc)]
    return {"incline": inc, "long": parts}


def build_messages(task: str) -> tuple[list[dict], dict]:
    ls = lecture_set()
    if task == "writing":
        lec = ls["incline"]
        msgs = _writing(lec["text"], MATERIAL)
        return msgs, {"facts": lec["key_facts"] + MATERIAL_FACTS, "terms": lec["terms"], "source": lec["text"] + " " + MATERIAL}
    if task == "writing_long":
        text = " ".join(p["text"] for _, p in ls["long"])
        facts = [f for _, p in ls["long"] for f in p["key_facts"]]
        terms = [t for _, p in ls["long"] for t in p["terms"]]
        return _writing(text, None), {"facts": facts, "terms": terms, "source": text}
    if task == "quality":
        notes = "\n\n".join(f"[block:{i}] ## {h}\n{m}" for i, h, m in PLANTED)
        return [{"role": "system", "content": QUALITY_SYSTEM},
                {"role": "user", "content": f"NOTES:\n{notes}\n\nTRANSCRIPT:\n{ls['incline']['text']}\n\nOutput the JSON object."}], {}
    raise KeyError(task)


def _writing(text: str, material: str | None) -> list[dict]:
    lines, t = [], 0.0
    for s in sentences(text):
        lines.append(f"[{int(t) // 60:02d}:{int(t) % 60:02d}] {s}")
        t += len(s.split()) / 2.6
    user = ("CURRENT TOPIC: (none yet)\nSUMMARY SO FAR: (none yet)\n\nNOTES OUTLINE:\n(no notes yet)\n\n"
            f"COURSE MATERIALS:\n{material or '(none)'}\n\nIMAGES SINCE LAST UPDATE:\n(none)\n\n"
            "NEW TRANSCRIPT\n" + "\n".join(lines) + "\nEND TRANSCRIPT\n\nUpdate the notes now. Output the JSON object.")
    return [{"role": "system", "content": WRITING_SYSTEM.format(lang="English")}, {"role": "user", "content": user}]


def vision_set() -> list[dict]:
    exp = json.loads((TESTDATA / "images" / "expected.json").read_text(encoding="utf-8"))
    inc = json.loads((BENCH / "bench.json").read_text(encoding="utf-8"))["slide"]["expected"]
    return [
        {"name": "incline_slide", "file": BENCH / "incline_slide.png", "expected": inc,
         "relations": [["perpendicular"], ["up the slope", "up the plane", "parallel to the plane", "along the plane",
                                           "up the incline", "parallel to the slope"], ["vertical", "downward", "straight down"]]},
        {"name": "handwriting", "file": TESTDATA / "images" / "synthetic" / "handwriting_1600.jpg",
         "expected": exp["handwriting"] + [["\\sum", "Σ"], ["\\neq", "≠", "\\ne "]], "relations": []},
    ]


# ------------------------------------------------------------------ punteggi
def _spoken_number(tok: str) -> str:
    if "." in tok:
        a, b = tok.split(".", 1)
        return f"{number_words(int(a)) if a else 'zero'} point " + " ".join(number_words(int(c)) for c in b if c.isdigit())
    return number_words(int(tok))


EQUIV = {"mg": "m g", "ma": "m a", "meters": "metres", "meter": "metre", "x-axis": "x axis", "y-axis": "y axis"}


def stt_equiv(text: str) -> list[str]:
    t = re.sub(r"\d+(?:\.\d+)?", lambda m: " " + _spoken_number(m.group()) + " ", text.lower())
    words = normalize(t)
    out = []
    for w in words:
        out += EQUIV.get(w, w).split()
    return out


def cer(ref: str, hyp: str) -> float:
    a, b = "".join(ref), "".join(hyp)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1] / max(len(a), 1)


def score_stt_text(hyp: str, lecture: dict, segments: list[Segment] | None, duration: float) -> dict:
    raw = align(normalize(lecture["text"]), normalize(hyp))
    ref_e, hyp_e = stt_equiv(lecture["text"]), stt_equiv(hyp)
    eq = align(ref_e, hyp_e)
    res = {"wer_raw": round(raw["wer"], 4), "wer": round(eq["wer"], 4), "sub": eq["sub"], "del": eq["del"], "ins": eq["ins"],
           "cer": round(cer(" ".join(ref_e), " ".join(hyp_e)), 4), "errors": eq["errors"][:30],
           "terms": term_recall(lecture["terms"], hyp), "words_ref": len(ref_e), "words_hyp": len(hyp_e)}
    if segments:
        ends = [s.end for s in segments]
        res.update(segments=len(segments), last_end_s=round(max(ends), 1), coverage=round(max(ends) / duration, 3),
                   timestamps_monotonic=all(segments[i].start <= segments[i + 1].start for i in range(len(segments) - 1)))
    return res


def score_vision2(text: str, item: dict) -> dict:
    try:
        obj = extract_json(text)
    except (ValueError, json.JSONDecodeError):
        obj = None
    flat = "\n".join([str(obj.get(k, "")) for k in ("description", "text", "diagram")] +
                     [str(x) for x in obj.get("latex", [])]) if obj else text
    missing = [a[0] for a in item["expected"] if not has_any(flat, a)]
    rel_missing = [a[0] for a in item["relations"] if not has_any(flat, a)]
    latex = [str(x) for x in (obj or {}).get("latex", [])]
    return {"json_ok": obj is not None, "found": len(item["expected"]) - len(missing), "total": len(item["expected"]),
            "missing": missing, "relations_found": len(item["relations"]) - len(rel_missing),
            "relations_total": len(item["relations"]), "latex_items": len(latex),
            "latex_balanced": all(latex_balanced(f"${x}$") for x in latex),
            "uncertain": (obj or {}).get("uncertain", []), "answer": obj or text}


def score_quality2(text: str) -> dict:
    try:
        obj = extract_json(text)
    except (ValueError, json.JSONDecodeError):
        return {"json_ok": False}
    findings = [f for f in obj.get("findings", []) if isinstance(f, dict)]
    matched_errors, tp, fp = set(), 0, []
    for f in findings:
        blob = json.dumps(f, ensure_ascii=False)
        hit = None
        for name, (blocks, words) in ERRORS.items():
            if (f.get("block_id") in blocks or name == "missing" and str(f.get("kind", "")).startswith("missing")) \
                    and has_any(blob, words):
                hit = name
                break
        if hit is None:   # blocco sbagliato ma descrizione inequivocabile
            for name, (_, words) in ERRORS.items():
                if name != "contradiction" and has_any(blob, words):
                    hit = name
                    break
        if hit:
            tp += 1
            matched_errors.add(hit)
        else:
            fp.append(f)
    n = len(ERRORS)
    return {"json_ok": True, "findings": len(findings), "detected": sorted(matched_errors),
            "missed": sorted(set(ERRORS) - matched_errors), "recall": round(len(matched_errors) / n, 3),
            "precision": round(tp / len(findings), 3) if findings else 0.0, "false_positives": fp, "raw": findings}


# ------------------------------------------------------------------ ritmo e registrazione
class Pacer:
    def __init__(self):
        self.last: dict[str, float] = {}
        self.count: dict[str, int] = {}

    def wait(self, model: str, rpm: float, rpd: float) -> None:
        if self.count.get(model, 0) + 1 > rpd * 0.8:
            raise RuntimeError(f"{model}: raggiunto l'80% del limite giornaliero, prova saltata")
        gap = 60.0 / (rpm * 0.8)
        last = self.last.get(model)
        if last:
            time.sleep(max(0.0, gap - (time.time() - last)))
        self.last[model] = time.time()
        self.count[model] = self.count.get(model, 0) + 1


def record(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(redact(json.dumps(entry, ensure_ascii=False, default=str)) + "\n")


# ------------------------------------------------------------------ esecuzione
def run(provider: str, tasks: list[str], only: list[str] | None, dry: bool) -> Path:
    out = OUT / f"{provider}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl"
    plan = [(t, m) for t in tasks for m in TASK_MODELS[provider].get(t, []) if not only or m in only]
    print(f"Piano {provider}: {len(plan)} prove")
    for t, m in plan:
        print(f"  {t:12s} {m}")
    if dry:
        return out
    pacer, cf_spent = Pacer(), 0.0
    wav = BENCH / "incline_lecture.wav"
    duration = sf.info(str(wav)).duration
    lecture = lecture_set()["incline"]
    vis = vision_set()
    blocked: set[str] = set()
    for task, model in plan:
        if model in blocked:
            continue
        items = vis if task == "vision" else [None]
        for item in items:
            entry = {"provider": provider, "model": model, "task": task + (f":{item['name']}" if item else ""),
                     "display": (GEMINI.get(model) or GEMINI_LIVE.get(model) or {}).get("display", model)}
            try:
                if provider == "gemini" and task != "stt_live":
                    lim = GEMINI[model]
                    pacer.wait(model, lim["rpm"], lim["rpd"])
                if provider == "cloudflare" and cf_spent > CF_CAP:
                    raise RuntimeError("tetto Neurons del benchmark raggiunto")
                if task == "stt":
                    entry.update(_stt(provider, model, wav, duration, lecture))
                elif task == "stt_live":
                    entry.update(_stt_live(model, wav, lecture, duration))
                else:
                    entry.update(_chat(provider, model, task, item))
                cf_spent += float((entry.get("usage") or {}).get("neurons") or 0)
            except QuotaExhausted as exc:
                entry.update(ok=False, error=str(exc))
                blocked.add(model)
            except (ProviderError, RuntimeError) as exc:
                entry.update(ok=False, error=str(exc))
                if "429" in str(exc) or "402" in str(exc):
                    blocked.add(model)
            record(out, entry)
            s = entry.get("score") or {}
            brief = {k: s.get(k) for k in ("wer", "cer", "facts_covered", "facts_total", "found", "total", "recall",
                                           "precision", "coverage") if k in s}
            print(f"  {entry['task']:24s} {model:46s} ok={entry.get('ok')} http={entry.get('http')} "
                  f"t={entry.get('seconds')} {brief} {entry.get('error') or ''}")
    print("salvato in", out)
    return out


def _chat(provider: str, model: str, task: str, item: dict | None) -> dict:
    if task == "vision":
        msgs = [{"role": "system", "content": VISION_SYSTEM}, {"role": "user", "content": "Analyse this image. Output the JSON object."}]
        images, meta = [prepare_image(item["file"].read_bytes())], {}
    else:
        (msgs, meta), images = build_messages(task), None
    if provider == "gemini":
        ad = GeminiChat(model, lambda: get_secret("gemini"), timeout=300)
    else:
        cred = get_secret("cloudflare")
        account, token = cred.split(":", 1)
        ad = OpenAICompatChat(f"{CF_API}/accounts/{account}/ai/v1", model, lambda: token, vision=CF[model][2], timeout=300)
    text, diag, attempts = run_chat(ad, msgs, max_tokens=MAX_TOKENS[task.split(":")[0]], images=images)
    usage = diag.get("usage") or {}
    res = {"ok": text is not None, "http": diag.get("http"), "seconds": diag.get("seconds"), "finish": diag.get("finish"),
           "attempts": len(attempts), "usage": usage,
           "seconds_total": round(sum(a.get("seconds") or 0 for a in attempts), 2),
           "error": None if text is not None else diag.get("error"),
           "endpoint": (f"POST /v1beta/models/{model}:generateContent" if provider == "gemini"
                        else "POST /client/v4/accounts/<account>/ai/v1/chat/completions")}
    if provider == "cloudflare":
        res["usage"] = {**usage, "neurons": sum(float((a.get("usage") or {}).get("neurons") or 0) for a in attempts)}
    if text is None:
        return res
    res["raw"] = text[:30000]
    if task == "vision":
        res["score"] = score_vision2(text, item)
    elif task == "quality":
        res["score"] = score_quality2(text)
    else:
        # numeri "nuovi" confrontati con TUTTO il prompt (anche i tempi [mm:ss] e le slide), non solo con la lezione
        lec = {"text": msgs[-1]["content"], "key_facts": meta["facts"], "terms": meta["terms"]}
        res["score"] = score_writing(text, lec)
    return res


def _stt(provider: str, model: str, wav: Path, duration: float, lecture: dict) -> dict:
    if provider == "gemini":
        ad = GeminiStt(model, lambda: get_secret("gemini"), timeout=300)
        endpoint = f"POST /v1beta/models/{model}:generateContent (audioTranscriptionConfig.wordTimestamp)"
    else:
        ad = CloudflareStt(lambda: get_secret("cloudflare"), model, timeout=300)
        endpoint = f"POST /client/v4/accounts/<account>/ai/run/{model}"
    try:
        res = ad.transcribe(str(wav), language="en", duration_s=duration)
    except ProviderError as exc:
        d = getattr(ad, "last", {})
        return {"ok": False, "http": d.get("http"), "seconds": d.get("seconds"), "error": str(exc), "endpoint": endpoint}
    d = getattr(ad, "last", {})
    hyp = " ".join(s.text for s in res.segments)
    return {"ok": True, "http": d.get("http"), "seconds": d.get("seconds"), "usage": d.get("usage"), "endpoint": endpoint,
            "words_with_timestamps": d.get("words"), "score": score_stt_text(hyp, lecture, res.segments, duration),
            "transcript": hyp}


def _stt_live(model: str, wav: Path, lecture: dict, duration: float) -> dict:
    from live_stt import SILENT, transcribe_live
    kind = GEMINI_LIVE[model]["kind"]
    attempts = []
    modalities = ["TEXT", "AUDIO"] if kind != "native-audio" else ["AUDIO"]
    res = None
    for mod in modalities:
        res = transcribe_live(model, str(wav), modality=mod,
                              transcription={"languageCodes": ["en-US"]} if kind == "transcriber" else {},
                              system=None if kind == "transcriber" else SILENT)
        attempts.append({k: res.get(k) for k in ("modality", "setup_complete", "error", "close", "seconds")})
        if res["setup_complete"] and not res["error"] and res["finals"]:
            break
    ok = bool(res and res["transcript"])
    out = {"ok": ok, "seconds": res["seconds"] if res else None, "endpoint": "WSS BidiGenerateContent (Live API)",
           "attempts": attempts, "finals": len(res["finals"]) if res else 0, "interims": res.get("interims") if res else 0,
           "has_offsets": any("startOffset" in f for f in (res or {}).get("finals", [])),
           "model_reply_text": (res or {}).get("model_text"), "model_reply_audio_bytes": (res or {}).get("model_audio_bytes"),
           "usage": (res or {}).get("usage"), "go_away": (res or {}).get("go_away"),
           "error": None if ok else ((res or {}).get("error") or (res or {}).get("close") or "nessuna trascrizione")}
    if ok:
        out["score"] = score_stt_text(res["transcript"], lecture, None, duration)
        out["transcript"] = res["transcript"]
        out["last_final_at_s"] = res["finals"][-1]["t"]
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--provider", choices=["gemini", "cloudflare"], required=True)
    p.add_argument("--tasks", required=True)
    p.add_argument("--models")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    run(a.provider, a.tasks.split(","), a.models.split(",") if a.models else None, a.dry_run)


if __name__ == "__main__":
    main()
