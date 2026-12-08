"""Simulazione del carico di 20 ore settimanali con i limiti gratuiti giornalieri.

Usa consumi misurati quando disponibili, altrimenti le ipotesi dichiarate. Non chiama nessun servizio.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

DAYS = [("Lunedì", 2), ("Martedì", 6), ("Mercoledì", 5), ("Giovedì", 3), ("Venerdì", 4),
        ("Sabato", 0), ("Domenica", 0)]
WINDOWS_PER_HOUR = 6
AUDIO_OVERHEAD = 1.05
CF_DAILY = 10000
GROQ_AUDIO_DAILY_S = 28800          # per modello Whisper
GROQ_TOKENS_DAILY = 200000          # per modello GPT-OSS
GROQ_SWITCH = 0.9
GEMMA_IN, GEMMA_OUT = 9091, 27273   # neuroni per milione di token
CF_STT_PER_MIN = 46.63


@dataclass
class Assumptions:
    writer_in: int = 4300
    writer_out: int = 2000
    consolidation_in: int = 2000
    consolidation_out: int = 1000
    photo_in: int = 2000
    photo_out: int = 1000
    photos_per_day: int = 20
    writer_source: str = "ipotesi"
    photo_source: str = "ipotesi"


def measured(metric_rows: list[dict]) -> Assumptions:
    """Sostituisce le ipotesi con le misure, se ci sono."""
    a = Assumptions()
    vision = [r for r in metric_rows if r.get("test") == "vision" and r.get("in_tok") and r.get("out_tok")]
    if len(vision) >= 4:
        a.photo_in = int(statistics.median(r["in_tok"] for r in vision))
        a.photo_out = int(statistics.median(r["out_tok"] for r in vision))
        a.photo_source = f"misurato su {len(vision)} immagini, mediana"
    long_runs = [r for r in metric_rows if r.get("test") == "writing" and r.get("input") == "finestra_lunga"
                 and r.get("in_tok") and r.get("out_tok")]
    if long_runs:
        # La finestra di prova non ha riassunto ne' slide: l'ingresso non scende sotto l'ipotesi.
        a.writer_in = max(a.writer_in, max(r["in_tok"] for r in long_runs))
        a.writer_out = max(r["out_tok"] for r in long_runs)
        a.writer_source = f"uscita massima misurata su {len(long_runs)} finestre; ingresso almeno pari all'ipotesi"
    return a


def writer_tokens_per_hour(a: Assumptions) -> tuple[int, int]:
    return (WINDOWS_PER_HOUR * a.writer_in + a.consolidation_in,
            WINDOWS_PER_HOUR * a.writer_out + a.consolidation_out)


def gemma_neurons(tokens_in: float, tokens_out: float) -> float:
    return tokens_in * GEMMA_IN / 1e6 + tokens_out * GEMMA_OUT / 1e6


def simulate(a: Assumptions, groq: bool, weeks: int = 2) -> list[dict]:
    """Coda a priorita' (trascrizione, scrittura, visione) con arretrato riportato al giorno dopo."""
    backlog_audio = backlog_write = backlog_photos = 0.0   # ore, ore, foto
    w_in, w_out = writer_tokens_per_hour(a)
    write_h_neurons = gemma_neurons(w_in, w_out)
    photo_neurons = gemma_neurons(a.photo_in, a.photo_out)
    stt_h_neurons = 60 * AUDIO_OVERHEAD * CF_STT_PER_MIN
    rows = []
    for week in range(weeks):
        for name, hours in DAYS:
            backlog_audio += hours
            backlog_write += hours
            backlog_photos += a.photos_per_day if hours else 0
            cf = float(CF_DAILY)
            row = {"week": week + 1, "day": name, "hours": hours}
            if groq:
                stt_cap = GROQ_AUDIO_DAILY_S / (3600 * AUDIO_OVERHEAD)
                done_audio = min(backlog_audio, stt_cap)
                row["groq_audio_pct"] = done_audio / stt_cap
            else:
                done_audio = min(backlog_audio, cf / stt_h_neurons)
                cf -= done_audio * stt_h_neurons
            backlog_audio -= done_audio
            # Gli appunti possono avanzare solo fin dove arriva la trascrizione.
            writable = max(backlog_write - backlog_audio, 0)
            done_write = 0.0
            if groq:
                groq_hours = GROQ_TOKENS_DAILY * GROQ_SWITCH / (w_in + w_out)
                done_write = min(writable, groq_hours)
                row["groq_writer_tokens"] = int(done_write * (w_in + w_out))
            extra = min(writable - done_write, cf / write_h_neurons)
            cf -= extra * write_h_neurons
            done_write += extra
            backlog_write -= done_write
            photos = min(backlog_photos, int(cf // photo_neurons))
            cf -= photos * photo_neurons
            backlog_photos -= photos
            row.update(cf_used=CF_DAILY - cf, audio_backlog_h=backlog_audio,
                       write_backlog_h=max(backlog_write, 0), photo_backlog=backlog_photos)
            rows.append(row)
    return rows


def weekly_cf_need(a: Assumptions) -> float:
    """Neuroni necessari in una settimana se tutto passa da Cloudflare."""
    w_in, w_out = writer_tokens_per_hour(a)
    photos = 5 * a.photos_per_day * gemma_neurons(a.photo_in, a.photo_out)
    return photos + 20 * (60 * AUDIO_OVERHEAD * CF_STT_PER_MIN + gemma_neurons(w_in, w_out))


def thousands(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def markdown(a: Assumptions) -> str:
    w_in, w_out = writer_tokens_per_hour(a)
    out = ["# Simulazione del carico (20 ore a settimana)", "",
           "È un calcolo, non una misura delle quote.",
           f"Foto: {a.photos_per_day} per giorno di lezione (caso pesante), {a.photo_in}+{a.photo_out} token "
           f"({a.photo_source}).",
           f"Scrittura: {w_in}+{w_out} token per ora ({a.writer_source}). Per Gemma si usano gli stessi volumi.",
           "Limiti: Cloudflare 10.000 neuroni al giorno; Groq 8 ore di audio e 200.000 token al giorno per modello. "
           "Il rinnovo giornaliero senza riporto è un'ipotesi. La revisione è esclusa (usa solo quota avanzata).", ""]
    for groq, title in ((True, "A. Groq disponibile (PC o rete senza blocco)"),
                        (False, "B. Questo PC: Groq bloccato, solo Cloudflare")):
        out += [f"## {title}", "",
                "| Sett. | Giorno | Ore | Audio Groq | Token scrittura Groq | Neuroni Cloudflare | "
                "Arretrato audio (h) | Arretrato appunti (h) | Foto in coda |",
                "|---|---|---|---|---|---|---|---|---|"]
        for r in simulate(a, groq):
            pct = f"{r['groq_audio_pct']:.0%}" if "groq_audio_pct" in r else "—"
            out.append(f"| {r['week']} | {r['day']} | {r['hours']} | {pct} | "
                       f"{r.get('groq_writer_tokens', '—')} | {r['cf_used']:.0f} | {r['audio_backlog_h']:.1f} | "
                       f"{r['write_backlog_h']:.1f} | {r['photo_backlog']:.0f} |")
        out.append("")
    need = weekly_cf_need(a)
    out.append(f"Senza Groq servono circa **{thousands(need)} neuroni a settimana** contro 70.000 gratuiti "
               f"({need / 70000:.0%}).")
    return "\n".join(out) + "\n"
