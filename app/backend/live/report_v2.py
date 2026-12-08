"""Tabelle del benchmark v2 dai file JSONL (per ogni modello e compito vale l'ultima prova riuscita, altrimenti l'ultima)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "results" / "live" / "bench_v2"


def rescore(e: dict) -> dict:
    """Le risposte salvate (raw) vengono rianalizzate con il parser ATTUALE dell'app (stesso output del modello)."""
    if not e.get("raw") or not e["task"].startswith("writing"):
        return e
    sys.path[:0] = [str(ROOT / "app" / "backend"), str(ROOT / "app" / "backend" / "live"), str(ROOT / "tools" / "provider_tests")]
    import bench_v2 as b
    from provider_bench import score_writing
    msgs, meta = b.build_messages(e["task"])
    e["score"] = score_writing(e["raw"], {"text": msgs[-1]["content"], "key_facts": meta["facts"], "terms": meta["terms"]})
    e["rescored"] = True
    return e


def load() -> dict:
    best: dict = {}
    for f in sorted(OUT.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            e = rescore(json.loads(line))
            key = (e["provider"], e["model"], e["task"])
            prev = best.get(key)
            e["_tries"] = (prev or {}).get("_tries", 0) + 1
            e["_errors"] = (prev or {}).get("_errors", []) + ([str(e.get("error"))[:60]] if not e.get("ok") else [])
            if prev is None or e.get("ok") or not prev.get("ok"):
                best[key] = e
    return best


def fmt(v):
    return "—" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))


def main() -> None:
    best = load()
    rows = sorted(best.values(), key=lambda e: (e["task"], e["provider"], e["model"]))
    print("| Compito | Provider | Modello | Esito | HTTP | Tempo s | Uso | Misure | Prove | Errori |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for e in rows:
        s = e.get("score") or {}
        u = e.get("usage") or {}
        usage = (f"{float(u['neurons']):.0f} Neurons" if u.get("neurons") else
                 f"{u.get('promptTokenCount', '?')} in / {u.get('candidatesTokenCount', '?')} out"
                 + (f" (+{u['thoughtsTokenCount']} ragion.)" if u.get("thoughtsTokenCount") else "") if u.get("promptTokenCount")
                 else f"{u.get('prompt_tokens', '?')} in / {u.get('completion_tokens', '?')} out" if u.get("prompt_tokens") else "—")
        if e["task"].startswith("stt"):
            m = f"WER {fmt(s.get('wer'))} (grezzo {fmt(s.get('wer_raw'))}), CER {fmt(s.get('cer'))}" + \
                (f", copertura {fmt(s.get('coverage'))}" if s.get("coverage") else "")
        elif e["task"].startswith("writing"):
            m = (f"JSON {'ok' if s.get('json_ok') else 'NO'}; fatti {s.get('facts_covered')}/{s.get('facts_total')}; "
                 f"numeri nuovi {s.get('numbers_not_in_source')}; mancano {s.get('facts_missing')}") if s else "—"
        elif e["task"].startswith("vision"):
            m = (f"{s.get('found')}/{s.get('total')} elementi, relazioni {s.get('relations_found')}/{s.get('relations_total')}, "
                 f"{s.get('latex_items')} LaTeX, incerti {len(s.get('uncertain') or [])}") if s else "—"
        else:
            m = (f"recall {fmt(s.get('recall'))}, precision {fmt(s.get('precision'))}, trovati {s.get('detected')}, "
                 f"mancati {s.get('missed')}, falsi allarmi {len(s.get('false_positives') or [])}") if s else "—"
        print(f"| {e['task']} | {e['provider']} | `{e['model']}` | {'ok' if e.get('ok') else 'fallito'} | {fmt(e.get('http'))} | "
              f"{fmt(e.get('seconds_total') or e.get('seconds'))} | {usage} | {m} | {e['_tries']} | "
              f"{'; '.join(x for x in e['_errors'] if x and x != 'None')[:120] or '—'} |")
    if "--dump" in sys.argv:
        for e in rows:
            s = e.get("score") or {}
            print(f"\n### {e['task']} — {e['model']}\n")
            print((s.get("markdown") or json.dumps(s.get("answer") or s.get("raw") or e.get("transcript"), ensure_ascii=False,
                                                   indent=1) or "")[:6000])


if __name__ == "__main__":
    main()
