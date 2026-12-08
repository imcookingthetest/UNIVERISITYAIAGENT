"""Benchmark REALE dei provider con materiali SINTETICI (testdata/bench, creati da bench_assets.py).

Comandi (dalla cartella del progetto):
  .venv\\Scripts\\python.exe app\\backend\\live\\provider_bench.py check                 # nessuna inferenza, nessuna quota
  .venv\\Scripts\\python.exe app\\backend\\live\\provider_bench.py cloudflare --dry-run   # piano e costi stimati, nessuna chiamata
  .venv\\Scripts\\python.exe app\\backend\\live\\provider_bench.py cloudflare
  .venv\\Scripts\\python.exe app\\backend\\live\\provider_bench.py gemini --free-tier-verified [--dry-run]

Regole applicate dal codice:
- chiavi lette solo dal Windows Credential Manager; ogni testo salvato passa da redact(); nessuna intestazione di
  autorizzazione nei risultati;
- solo modelli elencati qui sotto (allowlist del benchmark), nessun fallback, nessun nuovo tentativo automatico
  (salvo UNA richiesta di correzione se il JSON non è valido, come fa l'app);
- Cloudflare: tetto di Neurons stimati per l'intera prova (CF_CAP) ben sotto i 10.000 giornalieri gratuiti; la prova
  si ferma prima di una chiamata che lo supererebbe o se la quota risulta esaurita (errore 4006 / 429);
- Gemini: si parte solo con --free-tier-verified, dopo aver visto in Google AI Studio che il progetto è nel
  livello gratuito (senza fatturazione). Si ferma al primo 429 o errore di quota.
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
sys.path.insert(0, str(ROOT / "tools" / "provider_tests"))

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guard  # noqa: E402
_guard.require_opt_in("provider_bench")   # chiama provider reali: serve UA_ALLOW_LIVE_AI=1

import requests  # noqa: E402

from universityagent.agents import QUALITY_SYSTEM, SYSTEM as WRITING_SYSTEM, VISION_SYSTEM, extract_json  # noqa: E402
from universityagent.materials import prepare_image  # noqa: E402
from universityagent.providers.base import ProviderError, QuotaExhausted  # noqa: E402
from universityagent.providers.check import check_cloudflare, check_gemini  # noqa: E402
from universityagent.providers.http import CloudflareStt, GeminiChat, GeminiStt, OpenAICompatChat  # noqa: E402
from universityagent.secrets_store import get_secret, redact  # noqa: E402
from uatest.metrics import align, latex_balanced, normalize, normalize_latex, term_recall  # noqa: E402

BENCH = ROOT / "testdata" / "bench"
OUT = ROOT / "results" / "live" / "bench"
CF_CAP = 6000.0          # Neurons stimati massimi per un'esecuzione del benchmark Cloudflare
CF_API = "https://api.cloudflare.com/client/v4"

# Allowlist del benchmark (prezzi in Neurons: pagina pricing Workers AI, letta il 2026-12-02; nessuno è tra i
# modelli che richiedono Workers Paid). Visione: solo modelli che Cloudflare dichiara con input immagine.
CF_STT = {"@cf/openai/whisper-large-v3-turbo": 46.63}
CF_CHAT = {
    "@cf/openai/gpt-oss-120b": (31818, 68182, False),
    "@cf/openai/gpt-oss-20b": (18182, 27273, False),
    "@cf/google/gemma-4-26b-a4b-it": (9091, 27273, True),
    "@cf/meta/llama-4-scout-17b-16e-instruct": (24545, 77273, True),
    "@cf/mistralai/mistral-small-3.1-24b-instruct": (31876, 50488, True),
}   # @cf/qwen/qwen3-30b-a3b-fp8 escluso: non trovato nel catalogo dell'account (check del 2026-12-02)
GEMINI_CHAT = ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
GEMINI_STT = ["gemini-3.5-transcribe"]
NOT_FREE = {"gemini-4-carbon", "gemini-4-argon"}       # pagina pricing: "Not available" nel livello gratuito

MAX_TOKENS = {"writing": 8000, "vision": 4000, "quality": 4000}


class Stop(Exception):
    """Interrompe la prova (quota esaurita, limite raggiunto, servizio a pagamento richiesto)."""


# ------------------------------------------------------------------ materiali e punteggi
def bench_data() -> dict:
    f = BENCH / "bench.json"
    if not f.exists():
        raise SystemExit("Materiali mancanti: eseguire prima app\\backend\\live\\bench_assets.py")
    return json.loads(f.read_text(encoding="utf-8"))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def writing_messages(lecture: dict) -> list[dict]:
    """Stesso prompt del Writing Agent dell'app, con la trascrizione sorgente esatta (la scrittura si valuta da sola)."""
    lines, t = [], 0.0
    for s in sentences(lecture["text"]):
        lines.append(f"[{int(t) // 60:02d}:{int(t) % 60:02d}] {s}")
        t += len(s.split()) / 2.6
    user = ("CURRENT TOPIC: (none yet)\nSUMMARY SO FAR: (none yet)\n\nNOTES OUTLINE:\n(no notes yet)\n\n"
            "COURSE MATERIALS:\n(none)\n\nIMAGES SINCE LAST UPDATE:\n(none)\n\n"
            f"NEW TRANSCRIPT\n" + "\n".join(lines) + "\nEND TRANSCRIPT\n\nUpdate the notes now. Output the JSON object.")
    return [{"role": "system", "content": WRITING_SYSTEM.format(lang="English")}, {"role": "user", "content": user}]


# Appunti con 4 errori inseriti apposta: il Quality Agent dovrebbe trovarli senza riscrivere nulla.
PLANTED_NOTES = [
    ("b1", "Forces on the block", "Weight $mg$ (down), normal force $N = mg\\cos\\theta$, kinetic friction "
     "$f = \\mu N$ pointing up the slope."),
    ("b2", "Acceleration along the slope", "Newton's second law gives $a = g(\\sin\\theta + \\mu\\cos\\theta)$."),
    ("b3", "Dependence on mass", "The acceleration is proportional to the mass of the block."),
    ("b4", "Numerical example", "With $\\theta = 30^\\circ$, $\\mu = 0.3$, $g = 9.81\\,\\mathrm{m/s^2}$: "
     "$a \\approx 3.5\\,\\mathrm{m/s^2}$."),
]
PLANTED = {  # errore -> parole che, trovate nei findings, indicano che l'errore è stato individuato
    "sign error in a = g(sin θ + μ cos θ)": ["sign", "minus", "- \\mu", "-\\mu", "−", "should be \\sin\\theta -",
                                            "sin θ − μ", "sin(θ) − μ", "subtract"],
    "false claim: acceleration proportional to mass": ["mass", "independent"],
    "wrong number 3.5 m/s² (should be ≈ 2.36)": ["3.5", "2.36", "2.4"],
    "missing sliding condition tan θ > μs": ["tan", "static friction", "sliding condition", "slides only"],
}


def quality_messages(lecture: dict) -> list[dict]:
    notes = "\n\n".join(f"[block:{i}] ## {h}\n{m}" for i, h, m in PLANTED_NOTES)
    return [{"role": "system", "content": QUALITY_SYSTEM},
            {"role": "user", "content": f"NOTES:\n{notes}\n\nTRANSCRIPT:\n{lecture['text']}\n\nOutput the JSON object."}]


def fact_norm(t: str) -> str:
    t = normalize_latex(t)
    for a, b in (("_k", ""), ("_s", ""), ("\\cdot", ""), ("*", ""), ("(", ""), (")", ""), ("−", "-"), ("θ", "\\theta"),
                 ("μ", "\\mu"), ("\\left", ""), ("\\right", "")):
        t = t.replace(a, b)
    return t


def has_any(hay: str, alts: list[str]) -> bool:
    low, norm = " ".join(hay.lower().split()), fact_norm(hay)
    return any(a.lower() in low or fact_norm(a) in norm for a in alts)


ITALIAN = {"il", "della", "delle", "che", "per", "una", "sono", "con", "questo", "quindi", "accelerazione", "forza"}


def score_writing(text: str, lecture: dict) -> dict:
    try:
        obj = extract_json(text)
    except (ValueError, json.JSONDecodeError):
        return {"json_ok": False}
    ops = [o for o in obj.get("ops", []) if isinstance(o, dict)]
    md = "\n\n".join(f"## {o.get('heading', '')}\n{o.get('markdown', '')}" for o in ops)
    words = normalize(md)
    src_numbers = set(re.findall(r"\d+(?:\.\d+)?", lecture["text"])) | {"0", "1", "2", "3", "30", "0.3", "9.81", "0.5",
                                                                        "0.866", "2.36"}
    spoken = " " + " ".join(normalize(lecture["text"])) + " "
    extra = sorted({x for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", md)
                    if x not in src_numbers and f" {' '.join(normalize(x))} " not in spoken and x not in ("4", "5", "6")})
    return {"json_ok": True, "ops": len(ops), "op_kinds": sorted({str(o.get("op")) for o in ops}),
            "facts_covered": sum(has_any(md, alts) for alts in lecture["key_facts"]),
            "facts_total": len(lecture["key_facts"]),
            "facts_missing": [alts[0] for alts in lecture["key_facts"] if not has_any(md, alts)],
            "terms": term_recall(lecture["terms"], md),
            "latex_balanced": latex_balanced(md), "has_latex": "$" in md,
            "numbers_not_in_source": extra, "words": len(words),
            "italian_words": sorted(set(words) & ITALIAN), "uncertain_blocks": sum(bool(o.get("uncertain")) for o in ops),
            "topic": str(obj.get("topic", ""))[:120], "markdown": md}


def score_vision(text: str, expected: list[list[str]]) -> dict:
    try:
        obj = extract_json(text)
    except (ValueError, json.JSONDecodeError):
        obj = None
    flat = "\n".join([str(obj.get(k, "")) for k in ("description", "text", "diagram")] +
                     [str(x) for x in obj.get("latex", [])]) if obj else text
    missing = [alts[0] for alts in expected if not has_any(flat, alts)]
    latex = [str(x) for x in (obj or {}).get("latex", [])]
    return {"json_ok": obj is not None, "found": len(expected) - len(missing), "total": len(expected),
            "missing": missing, "latex_items": len(latex), "latex_balanced": all(latex_balanced(f"${x}$") for x in latex),
            "diagram_described": bool(obj and str(obj.get("diagram", "")).strip()),
            "declared_uncertain": (obj or {}).get("uncertain", []), "answer": obj or text}


def score_quality(text: str) -> dict:
    try:
        obj = extract_json(text)
    except (ValueError, json.JSONDecodeError):
        return {"json_ok": False}
    findings = [f for f in obj.get("findings", []) if isinstance(f, dict)]
    blob = " ".join(json.dumps(f, ensure_ascii=False) for f in findings)
    detected = {k: has_any(blob, alts) for k, alts in PLANTED.items()}
    return {"json_ok": True, "findings": len(findings), "planted_detected": sum(detected.values()),
            "planted_total": len(PLANTED), "detected": detected, "raw": findings}


def score_stt(segments, lecture: dict, duration: float) -> dict:
    hyp = " ".join(s.text for s in segments)
    a = align(normalize(lecture["text"]), normalize(hyp))
    ends = [s.end for s in segments]
    monotonic = all(segments[i].start <= segments[i + 1].start for i in range(len(segments) - 1))
    return {"wer": round(a["wer"], 4), "sub": a["sub"], "del": a["del"], "ins": a["ins"], "ref_words": a["ref_words"],
            "errors": a["errors"][:40], "terms": term_recall(lecture["terms"], hyp), "segments": len(segments),
            "last_end_s": round(max(ends), 1) if ends else 0.0, "duration_s": round(duration, 1),
            "coverage": round(max(ends) / duration, 3) if ends and duration else 0.0,
            "timestamps_monotonic": monotonic, "transcript": hyp}


# ------------------------------------------------------------------ Cloudflare
def cf_cred() -> tuple[str, str]:
    cred = get_secret("cloudflare")
    if not cred or ":" not in cred:
        raise SystemExit("Credenziale Cloudflare assente: inserirla da Settings (Account ID + token).")
    a, t = cred.split(":", 1)
    return a, t


def cf_neurons_today() -> dict:
    """Consumo reale dal GraphQL Analytics di Cloudflare (serve il permesso Account Analytics: Read).
    Se il token non lo consente, restituisce il motivo: il consumo si stima allora dai token e dai prezzi."""
    account, token = cf_cred()
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    q = ("query($a:String!,$d:Date!){viewer{accounts(filter:{accountTag:$a}){aiInferenceAdaptiveGroups(limit:200,"
         "filter:{date_geq:$d,date_leq:$d}){sum{totalNeurons} count dimensions{modelId}}}}}")
    try:
        r = requests.post(f"{CF_API}/graphql", headers={"Authorization": f"Bearer {token}"},
                          json={"query": q, "variables": {"a": account, "d": today}}, timeout=30)
        body = r.json()
    except (requests.RequestException, ValueError) as exc:
        return {"available": False, "reason": f"network: {type(exc).__name__}"}
    if body.get("errors"):
        return {"available": False, "reason": redact("; ".join(str(e.get("message")) for e in body["errors"])[:300])}
    try:
        groups = body["data"]["viewer"]["accounts"][0]["aiInferenceAdaptiveGroups"]
    except (KeyError, IndexError, TypeError):
        return {"available": False, "reason": "unexpected GraphQL response"}
    per = {g["dimensions"]["modelId"]: {"neurons": g["sum"]["totalNeurons"], "requests": g["count"]} for g in groups}
    return {"available": True, "date_utc": today, "total": round(sum(v["neurons"] for v in per.values()), 2), "per_model": per}


class CfBudget:
    def __init__(self, cap: float):
        self.cap, self.spent = cap, 0.0

    def reserve(self, estimate: float, what: str) -> None:
        if self.spent + estimate > self.cap:
            raise Stop(f"tetto del benchmark: {what} stimato {estimate:.0f} Neurons, già usati {self.spent:.0f}/{self.cap:.0f}")

    def add(self, n: float) -> None:
        self.spent += n


def chat_cost(model: str, usage: dict, fallback_in: float, fallback_out: float) -> float:
    pin, pout, _ = CF_CHAT[model]
    tin = usage.get("prompt_tokens") or fallback_in
    tout = usage.get("completion_tokens") or fallback_out
    return tin / 1e6 * pin + tout / 1e6 * pout


def run_chat(adapter, messages, *, max_tokens: int, images=None) -> tuple[str | None, dict, list[dict]]:
    """Una chiamata (più UNA correzione se il JSON non è valido, come l'app). Ritorna testo, diagnostica, tentativi."""
    attempts = []
    text = None
    for attempt in range(2):
        try:
            res = adapter.chat(messages, json_mode=False, max_tokens=max_tokens, temperature=0.2, images=images)
        except QuotaExhausted as exc:
            attempts.append({**getattr(adapter, "last", {}), "error": str(exc)})
            raise Stop(f"quota esaurita: {exc}")
        except ProviderError as exc:
            attempts.append({**getattr(adapter, "last", {}), "error": str(exc)})
            if "429" in str(exc) or "402" in str(exc):
                raise Stop(str(exc))
            return None, attempts[-1], attempts
        attempts.append({**getattr(adapter, "last", {}), "in_tokens": res.in_tokens, "out_tokens": res.out_tokens})
        text = res.text
        try:
            extract_json(text)
            break
        except (ValueError, json.JSONDecodeError) as exc:
            if attempt == 0:
                messages = messages + [{"role": "assistant", "content": text[:2000]},
                                       {"role": "user", "content": f"Invalid output ({exc}). Reply with the JSON object only."}]
    return text, attempts[-1], attempts


def cloudflare(args) -> dict:
    data = bench_data()
    lecture, slide = data["lecture"], data["slide"]
    wav = BENCH / "incline_lecture.wav"
    import soundfile as sf
    duration = sf.info(str(wav)).duration
    img = prepare_image((BENCH / slide["file"]).read_bytes())
    wmsg, qmsg = writing_messages(lecture), quality_messages(lecture)
    vmsg = [{"role": "system", "content": VISION_SYSTEM}, {"role": "user", "content": "Analyse this image. Output the JSON object."}]
    est_in = lambda msgs: sum(len(m["content"]) for m in msgs) / 3.5
    plan = [("stt", m, duration / 60 * c) for m, c in CF_STT.items()]
    for m, (pin, pout, vis) in CF_CHAT.items():
        plan.append(("writing", m, est_in(wmsg) / 1e6 * pin + MAX_TOKENS["writing"] / 1e6 * pout))
        plan.append(("quality", m, est_in(qmsg) / 1e6 * pin + MAX_TOKENS["quality"] / 1e6 * pout))
        if vis:
            plan.append(("vision", m, (est_in(vmsg) + 1600) / 1e6 * pin + MAX_TOKENS["vision"] / 1e6 * pout))
    if args.only:
        plan = [p for p in plan if p[0] in args.only.split(",")]
    worst = sum(p[2] for p in plan)
    print(f"Piano Cloudflare: {len(plan)} chiamate, stima nel caso peggiore {worst:.0f} Neurons (tetto {CF_CAP:.0f}, "
          f"gratis 10.000/giorno)")
    for p in plan:
        print(f"  {p[0]:8s} {p[1]:48s} <= {p[2]:6.0f} Neurons")
    if args.dry_run:
        return {"dry_run": True, "plan": plan}

    account, token = cf_cred()
    before = cf_neurons_today()
    print("Neurons usati oggi (prima):", before.get("total") if before.get("available") else f"non disponibili ({before.get('reason')})")
    if before.get("available") and before["total"] + worst > 9000:
        raise SystemExit("Quota giornaliera insufficiente per il piano: prova rimandata (nessuna chiamata eseguita).")
    budget, results = CfBudget(CF_CAP), []
    base = f"{CF_API}/accounts/{account}/ai/v1"
    try:
        for task, model, est in plan:
            budget.reserve(est, f"{task}/{model}")
            entry = {"provider": "cloudflare", "model": model, "task": task, "free_tier": "yes (Workers Free, 10k Neurons/day)"}
            if task == "stt":
                entry.update(endpoint=f"POST /client/v4/accounts/<account>/ai/run/{model}", input="audio (base64 WAV 16 kHz)",
                             output="text + segments + word timestamps")
                ad = CloudflareStt(lambda: f"{account}:{token}", model)
                try:
                    res = ad.transcribe(str(wav), language="en", duration_s=duration)
                    entry.update(ok=True, diag=ad.last, score=score_stt(res.segments, lecture, duration))
                except QuotaExhausted as exc:
                    raise Stop(str(exc))
                except ProviderError as exc:
                    entry.update(ok=False, diag=getattr(ad, "last", {}), error=str(exc))
                cost = duration / 60 * CF_STT[model]
            else:
                ad = OpenAICompatChat(base, model, lambda: token, vision=CF_CHAT[model][2])
                msgs = {"writing": wmsg, "quality": qmsg, "vision": vmsg}[task]
                entry.update(endpoint="POST /client/v4/accounts/<account>/ai/v1/chat/completions",
                             input="text" + (" + image (JPEG data URI)" if task == "vision" else ""), output="text (JSON)")
                text, diag, attempts = run_chat(ad, msgs, max_tokens=MAX_TOKENS[task], images=[img] if task == "vision" else None)
                cost = sum(chat_cost(model, a.get("usage") or {}, est_in(msgs), MAX_TOKENS[task]) for a in attempts
                           if a.get("http") == 200)
                entry.update(ok=text is not None, diag=diag, attempts=len(attempts),
                             error=None if text is not None else diag.get("error"))
                if text is not None:
                    entry["score"] = {"writing": lambda: score_writing(text, lecture),
                                      "vision": lambda: score_vision(text, slide["expected"]),
                                      "quality": lambda: score_quality(text)}[task]()
            entry["neurons_estimated_from_usage"] = round(cost, 1)
            budget.add(cost)
            results.append(entry)
            print(f"  {task:8s} {model:48s} ok={entry['ok']} http={entry.get('diag', {}).get('http')} "
                  f"t={entry.get('diag', {}).get('seconds')}s ~{cost:.0f} Neurons")
    except Stop as exc:
        results.append({"stopped": str(exc)})
        print("INTERROTTO:", exc)
    time.sleep(5)
    after = cf_neurons_today()
    return {"provider": "cloudflare", "neurons_before": before, "neurons_after": after,
            "neurons_estimated_total": round(budget.spent, 1), "results": results}


# ------------------------------------------------------------------ Gemini
def gemini(args) -> dict:
    data = bench_data()
    lecture, slide = data["lecture"], data["slide"]
    models = args.models.split(",") if args.models else GEMINI_CHAT + GEMINI_STT
    bad = [m for m in models if m in NOT_FREE or m not in GEMINI_CHAT + GEMINI_STT]
    if bad:
        raise SystemExit(f"Modelli fuori dall'allowlist del benchmark o non gratuiti: {bad}")
    wav = BENCH / "incline_lecture.wav"
    import soundfile as sf
    duration = sf.info(str(wav)).duration
    plan = [(t, m) for m in models for t in (("stt",) if m in GEMINI_STT else ("writing", "vision", "quality"))]
    if args.only:
        plan = [p for p in plan if p[0] in args.only.split(",")]
    print(f"Piano Gemini: {len(plan)} chiamate (+ al massimo una correzione JSON ciascuna)")
    for p in plan:
        print(f"  {p[0]:8s} {p[1]}")
    if args.dry_run:
        return {"dry_run": True, "plan": plan}
    if not args.free_tier_verified:
        raise SystemExit("Prima verificare in Google AI Studio che il progetto della chiave sia nel livello gratuito "
                         "(nessuna fatturazione), poi rilanciare con --free-tier-verified.")
    key = lambda: get_secret("gemini")
    if not key():
        raise SystemExit("Chiave Gemini assente: inserirla da Settings.")
    listed = check_gemini()
    if not listed.get("ok"):
        raise SystemExit(f"La chiave non funziona: {listed.get('detail')}")
    missing = [m for m in models if m not in listed["models"]]
    img = prepare_image((BENCH / slide["file"]).read_bytes())
    wmsg, qmsg = writing_messages(lecture), quality_messages(lecture)
    vmsg = [{"role": "system", "content": VISION_SYSTEM}, {"role": "user", "content": "Analyse this image. Output the JSON object."}]
    results = []
    try:
        for task, model in plan:
            entry = {"provider": "gemini", "model": model, "task": task, "free_tier": "yes (pricing page: Free of charge)",
                     "endpoint": f"POST /v1beta/models/{model}:generateContent",
                     "listed_for_key": model in listed["models"],
                     "methods": (listed["models"].get(model) or {}).get("methods")}
            if model in missing:
                entry.update(ok=False, error="modello non visibile a questa chiave (ListModels)")
                results.append(entry)
                continue
            if task == "stt":
                entry.update(input="audio (inline base64 WAV)", output="text + word timestamps")
                ad = GeminiStt(model, key)
                try:
                    res = ad.transcribe(str(wav), language="en", duration_s=duration)
                    entry.update(ok=True, diag=ad.last, score=score_stt(res.segments, lecture, duration))
                except ProviderError as exc:
                    entry.update(ok=False, diag=getattr(ad, "last", {}), error=str(exc))
                    if "429" in str(exc) or isinstance(exc, QuotaExhausted):
                        raise Stop(str(exc))
            else:
                ad = GeminiChat(model, key)
                msgs = {"writing": wmsg, "quality": qmsg, "vision": vmsg}[task]
                entry.update(input="text" + (" + image (inline JPEG)" if task == "vision" else ""), output="text (JSON)")
                text, diag, attempts = run_chat(ad, msgs, max_tokens=MAX_TOKENS[task], images=[img] if task == "vision" else None)
                entry.update(ok=text is not None, diag=diag, attempts=len(attempts),
                             error=None if text is not None else diag.get("error"))
                if text is not None:
                    entry["score"] = {"writing": lambda: score_writing(text, lecture),
                                      "vision": lambda: score_vision(text, slide["expected"]),
                                      "quality": lambda: score_quality(text)}[task]()
            results.append(entry)
            print(f"  {task:8s} {model:28s} ok={entry['ok']} http={entry.get('diag', {}).get('http')} "
                  f"t={entry.get('diag', {}).get('seconds')}s")
            time.sleep(4)     # resta lontano dai limiti per minuto del livello gratuito
    except Stop as exc:
        results.append({"stopped": str(exc)})
        print("INTERROTTO:", exc)
    return {"provider": "gemini", "results": results}


# ------------------------------------------------------------------ main
def save(name: str, payload: dict) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / f"{name}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    text = json.dumps({"origin": "synthetic test data only", "created": dt.datetime.now().isoformat(timespec="seconds"),
                       **payload}, indent=1, ensure_ascii=False, default=str)
    f.write_text(redact(text), encoding="utf-8")
    return f


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["check", "cloudflare", "gemini"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--only", help="es. stt,writing")
    p.add_argument("--models", help="solo Gemini: elenco separato da virgole")
    p.add_argument("--free-tier-verified", action="store_true")
    a = p.parse_args()
    if a.cmd == "check":
        res = {"cloudflare": check_cloudflare(list(CF_STT) + list(CF_CHAT)) if get_secret("cloudflare") else "no key",
               "gemini": "no key"}
        if get_secret("gemini"):
            g = check_gemini()
            if g.get("ok"):
                wanted = GEMINI_CHAT + GEMINI_STT + ["gemini-3.5-transcribe-live"]
                g["benchmark_models"] = {m: g["models"].get(m) for m in wanted}
                g["models"] = sorted(g["models"])
            res["gemini"] = g
        if get_secret("cloudflare"):
            res["cloudflare_neurons_today"] = cf_neurons_today()
        print(redact(json.dumps(res, indent=1, default=str)))
        print("salvato in", save("check", res))
        return
    res = cloudflare(a) if a.cmd == "cloudflare" else gemini(a)
    if not res.get("dry_run"):
        print("salvato in", save(a.cmd, res))


if __name__ == "__main__":
    main()
