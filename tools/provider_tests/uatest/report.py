"""Compone il report M0 dalle sole misure registrate. Cio' che manca e' scritto 'non misurato'."""
from __future__ import annotations

import datetime as dt
import json
import statistics
from pathlib import Path

from . import simulate
from .core import Ledger, ROOT

NOT_MEASURED = "_Non misurato._"


def read_metrics(path: Path) -> list[dict]:
    """Ultima misura per ogni caso."""
    if not path.exists():
        return []
    latest: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            latest[record["case"]] = record
    return list(latest.values())


def table(headers: list[str], rows: list[list]) -> str:
    if not rows:
        return NOT_MEASURED
    clean = lambda v: str(v).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(clean(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def pct(value) -> str:
    return f"{value:.1%}" if isinstance(value, (int, float)) else "—"


def _percentile(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def build(ledger: Ledger, results: Path, out: Path, config: dict, dry_run: bool = False) -> Path:
    data = read_metrics(results / "metrics.jsonl")
    calls = ledger.rows()
    by_test = lambda name: [r for r in data if r["test"] == name]
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    text = ["# Report M0 — verifica dei provider", "", f"Generato il {now}.", ""]
    if dry_run:
        text += ["> **PROVA A SECCO con un finto router: nessun numero qui sotto è reale.**", ""]
    findings = ROOT / "reports" / "findings.md"
    if findings.exists() and not dry_run:
        text += [findings.read_text(encoding="utf-8").strip(), ""]

    text += ["## Stato dei provider", "", table(
        ["Provider", "Su questo PC", "Chiamate riuscite", "Chiamate fallite", "Note"],
        [[name, "attivo" if p["enabled_on_this_pc"] else "disattivato",
          sum(1 for c in calls if c["provider"] == name and c["ok"]),
          sum(1 for c in calls if c["provider"] == name and not c["ok"]),
          p.get("disabled_reason", "")] for name, p in config["providers"].items()]), ""]

    lectures = [r for r in by_test("stt") if "wer" in r]
    text += ["## Trascrizione", "",
             "Lingua principale: inglese. La voce sintetica è più facile di un docente reale: "
             "contano soprattutto le righe con voce reale.", "", table(
                 ["Modello", "File", "Condizione", "Errori (WER)", "Termini tecnici", "Mediana ms",
                  "Velocità", "Neuroni"],
                 [[f"{r['provider']} {r['model']}", Path(r["file"]).name, r["condition"], pct(r["wer"]),
                   pct(r["term_recall"]), r["latency_median_ms"], f"{r['speed_x']}×", r["neurons"]]
                  for r in lectures]), "",
             "### Errori e termini mancati", "", table(
                 ["Modello", "File", "Termini mancati", "Primi errori"],
                 [[r["model"], Path(r["file"]).name, ", ".join(r["missing_terms"]) or "nessuno",
                   "; ".join(r["errors"][:10]) or "nessuno"] for r in lectures]), "",
             "### Silenzio (frasi inventate)", "", table(
                 ["Modello", "Parole inventate", "Testo"],
                 [[r["model"], r["invented_words"], r["invented_text"]] for r in by_test("stt")
                  if "invented_words" in r]), "",
             "### Durata dei segmenti e glossario", "", table(
                 ["Modello", "Secondi", "Glossario", "WER", "Termini", "Richieste"],
                 [[r["model"], r["segment_s"], "sì" if r["glossary"] else "no", pct(r.get("wer")),
                   pct(r.get("term_recall")), r["requests"]] for r in by_test("segmenti")]), ""]

    writing = by_test("writing")
    text += ["## Scrittura degli appunti", "",
             "I controlli sono automatici: la qualità didattica va letta nei file in `results/notes/`.", "", table(
                 ["Modello", "Prova", "JSON", "Fatti chiave", "Senza fonte", "Fonti inesistenti", "LaTeX",
                  "Numeri non presenti", "Fine", "ms"],
                 [[r["model"], r["input"] + (f" ({r['effort']})" if r.get("effort") else ""),
                   "ok" if r["json_ok"] else "non valido",
                   f"{r.get('facts_covered', '—')}/{r.get('facts_total', '—')}", r.get("unsourced_blocks", "—"),
                   len(r.get("unknown_sources", [])) if r["json_ok"] else "—",
                   {True: "ok", False: "errato"}.get(r.get("latex_ok"), "—"),
                   ", ".join(r.get("numbers_not_in_source", [])) or "nessuno", r.get("finish"), r["latency_ms"]]
                  for r in writing]), ""]

    vision = by_test("vision")
    text += ["## Immagini", "", "Le immagini sintetiche sono più facili di foto vere di lavagne e appunti.", "", table(
        ["Modello", "Immagine", "Lato", "Elementi letti", "Mancati", "Dubbi dichiarati", "Token", "Neuroni", "ms"],
        [[r["model"], r["image"] + (" (degradata)" if r["degraded"] else ""), r["size"],
          f"{r['found']}/{r['total']}", ", ".join(r["missing"]) or "nessuno", r["declared_uncertain"],
          f"{r['in_tok']}+{r['out_tok']}", r["neurons"], r["latency_ms"]] for r in vision]), ""]

    ok = [c for c in calls if c["ok"]]
    groups = sorted({(c["provider"], c["model"], c["stage"]) for c in ok})
    usage, latency = [], []
    for provider, model, stage in groups:
        sel = [c for c in ok if (c["provider"], c["model"], c["stage"]) == (provider, model, stage)]
        total = lambda col: sum(c[col] or 0 for c in sel)
        usage.append([provider, model, stage, len(sel), f"{total('audio_s') / 60:.1f}", total("in_tok"),
                      total("out_tok"), total("reasoning_tok") or "non indicati", f"{total('neurons_est'):.0f}"])
        times = [c["latency_ms"] for c in sel]
        latency.append([provider, model, stage, int(statistics.median(times)), _percentile(times, 0.95), max(times)])
    days = sorted({c["day"] for c in ok if c["provider"] == "cloudflare"})
    observed = results / "neurons_observed.json"
    seen = json.loads(observed.read_text(encoding="utf-8")) if observed.exists() else {}
    text += ["## Consumi effettivi", "",
             "I token sono quelli dichiarati dal provider. I neuroni sono **calcolati** con le tariffe pubblicate; "
             "il valore reale è quello della dashboard Cloudflare.", "",
             table(["Provider", "Modello", "Funzione", "Richieste", "Minuti audio", "Token in", "Token out",
                    "di cui ragionamento", "Neuroni calcolati"], usage), "",
             "### Neuroni: calcolo contro dashboard (giorni UTC)", "",
             table(["Giorno", "Calcolati", "Letti sulla dashboard"],
                   [[d, f"{sum(c['neurons_est'] or 0 for c in ok if c['day'] == d):.0f}",
                     seen.get(d, "non inserito")] for d in days]), "",
             "## Latenza (ms)", "",
             table(["Provider", "Modello", "Funzione", "Mediana", "95° percentile", "Massimo"], latency), ""]

    errors = [c for c in calls if not c["ok"]]
    headers = []
    for c in calls:
        extra = json.loads(c["extra"]) if c["extra"] else {}
        quota = {k: v for k, v in (extra.get("headers") or {}).items() if "ratelimit" in k.lower()}
        if quota:
            headers.append([c["provider"], c["model"], json.dumps(quota)])
    text += ["## Limiti realmente incontrati", "",
             table(["Ora (UTC)", "Provider", "Modello", "Stato", "Errore"],
                   [[c["ts_utc"], c["provider"], c["model"], c["status"] or "—", (c["error"] or "")[:200]]
                    for c in errors[-40:]]) if errors else "_Nessun errore registrato._" if calls else NOT_MEASURED,
             "", "### Intestazioni di quota (ultime)", "",
             table(["Provider", "Modello", "Valori"], headers[-6:]), ""]

    routed = sorted({(c["provider"], c["model"], c["stage"], c["routed_via"] or "intestazione assente")
                     for c in ok if c["provider"] != "wit"})
    text += ["## Compatibilità con FreeLLMAPI", "",
             table(["Provider", "Modello", "Funzione", "Ha risposto"], [list(r) for r in routed]), ""]

    sim = simulate.markdown(simulate.measured(data))
    text += [sim.replace("\n## ", "\n### ").replace("# Simulazione", "## Simulazione", 1)]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(text), encoding="utf-8")
    return out
