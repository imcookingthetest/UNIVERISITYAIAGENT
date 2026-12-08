"""Comando principale delle prove M0.  Esempio:  python tools/provider_tests/run.py preflight"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import requests

from uatest import audio, images, mock, report, simulate, suites
from uatest.clients import Client
from uatest.core import (REPORTS, RESULTS, ROOT, TESTDATA, FreeGate, Ledger, get_secret, load_config,
                         load_manifest, utc_day)


def lectures() -> dict:
    return json.loads((TESTDATA / "lectures.json").read_text(encoding="utf-8"))


def make_context(dry_run: bool) -> tuple[suites.Context, dict]:
    config = load_config()
    results = RESULTS / "dryrun" if dry_run else RESULTS / "real"
    ledger = Ledger(results / "ledger.sqlite")
    gate = FreeGate(config, ledger, dry_run)
    if dry_run:
        _, url = mock.start()
        client = Client(gate, ledger, "mock-key", "mock-token", url, url)
    else:
        client = Client(gate, ledger, get_secret("router"), get_secret("wit"),
                        config["router_base_url"], config["wit_base_url"])
    return suites.Context(client, results, lectures()), config


def preflight(config: dict) -> int:
    problems = 0

    def line(ok: bool | None, text: str):
        nonlocal problems
        problems += ok is False
        print({True: "[ok]   ", False: "[MANCA]", None: "[info] "}[ok], text)

    for name, prov in config["providers"].items():
        line(None, f"{name}: {'attivo' if prov['enabled_on_this_pc'] else prov.get('disabled_reason', 'disattivato')}")
    session = requests.Session()
    session.trust_env = False
    key = get_secret("router")
    line(bool(key), "chiave del router salvata in Gestione credenziali")
    try:
        resp = session.get(config["router_base_url"] + "/v1/models",
                           headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=10)
        line(True, "router acceso")
        if key:
            line(resp.status_code == 200, f"il router accetta la chiave (HTTP {resp.status_code})")
    except requests.RequestException:
        line(False, "router spento: avvialo con tools\\router\\start_router.py")
    check = subprocess.run([sys.executable, str(ROOT / "tools" / "router" / "lock_down_router.py"), "--check"],
                           capture_output=True, text=True)
    line(check.returncode == 0, "nel router e' attivo solo cio' che e' in elenco")
    if check.returncode:
        print(check.stdout)
    cf_key = False
    db = Path(os.environ.get("LOCALAPPDATA", "")) / "UniversityAgent" / "freellmapi" / "freeapi.db"
    if db.exists():
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        cf_key = bool(con.execute("SELECT 1 FROM api_keys WHERE platform='cloudflare' AND enabled=1").fetchone())
        con.close()
    line(cf_key, "chiave Cloudflare inserita nel router")
    line(True if get_secret("wit") else None, "token Wit.ai " + ("salvato" if get_secret("wit") else "assente (prova saltata)"))
    files = load_manifest()
    line(bool(files), f"materiale di prova registrato: {len(files)} file")
    own = sum(1 for f in files if f.get("origin") in ("self_recorded", "self_made"))
    line(None, f"registrazioni e foto tue: {own}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="usa un finto router: verifica solo gli script")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preflight", help="controlla che tutto sia pronto (nessuna quota consumata)")
    sub.add_parser("make-data", help="genera audio e immagini di prova")
    sub.add_parser("add-images", help="registra le tue foto in testdata/images/user")
    rec = sub.add_parser("record", help="registra la tua voce mentre leggi un testo di prova")
    rec.add_argument("lecture", choices=sorted(lectures()))
    rec.add_argument("label", help="per esempio 1m, 3m, 6m")
    for name in ("audio", "segments", "writing", "vision"):
        p = sub.add_parser(name)
        p.add_argument("--only", nargs="*", help="limita a questi provider")
    lec = sub.add_parser("lecture", help="lezione di prova in sequenza")
    lec.add_argument("--minutes", type=int, default=15)
    lec.add_argument("--stt", nargs=2, default=["cloudflare", "@cf/openai/whisper-large-v3-turbo"])
    lec.add_argument("--writer", nargs=2, default=["cloudflare", "@cf/google/gemma-4-26b-a4b-it"])
    neur = sub.add_parser("neurons", help="annota i neuroni letti sulla dashboard Cloudflare")
    neur.add_argument("value", type=float)
    neur.add_argument("--day", default=None, help="giorno UTC AAAA-MM-GG (predefinito: oggi)")
    sub.add_parser("simulate", help="simulazione delle 20 ore (nessuna quota consumata)")
    sub.add_parser("report", help="rigenera il report")
    args = parser.parse_args()

    if args.command == "preflight":
        return preflight(load_config())
    if args.command == "make-data":
        print("Audio:", ", ".join(audio.build_synthetic_audio(lectures())))
        print("Immagini:", len(images.build_images()))
        return 0
    if args.command == "add-images":
        print("Registrate:", ", ".join(images.register_user_images()) or "nessuna (servono foto + file .txt)")
        return 0
    if args.command == "record":
        audio.record(args.lecture, args.label, lectures()[args.lecture]["text"])
        return 0

    if args.command in ("audio", "segments", "writing", "vision", "lecture") and not args.dry_run \
            and os.environ.get("UA_ALLOW_LIVE_AI") != "1":
        print("Rifiutato: questo comando chiama provider AI reali e consuma quota.\n"
              "Per autorizzarlo in questa esecuzione imposta UA_ALLOW_LIVE_AI=1. Nessuna richiesta inviata.", file=sys.stderr)
        return 2

    ctx, config = make_context(args.dry_run)
    out = (ctx.results / "report.md") if args.dry_run else REPORTS / "M0_report.md"
    if args.command == "neurons":
        path = ctx.results / "neurons_observed.json"
        seen = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        seen[args.day or utc_day()] = args.value
        path.write_text(json.dumps(seen, indent=2), encoding="utf-8")
    elif args.command == "simulate":
        data = report.read_metrics(ctx.metrics_path)
        text = simulate.markdown(simulate.measured(data))
        (REPORTS / "M0_simulazione.md").parent.mkdir(parents=True, exist_ok=True)
        (REPORTS / "M0_simulazione.md").write_text(text, encoding="utf-8")
        print(text)
    elif args.command in ("audio", "segments", "writing", "vision"):
        only = set(args.only) if args.only else None
        {"audio": suites.run_audio, "segments": suites.run_segments,
         "writing": suites.run_writing, "vision": suites.run_vision}[args.command](ctx, only)
    elif args.command == "lecture":
        suites.run_lecture(ctx, tuple(args.stt), tuple(args.writer), args.minutes)
    report.build(ctx.ledger, ctx.results, out, config, args.dry_run)
    shutil.rmtree(ctx.results / "work", ignore_errors=True)
    print(f"Report aggiornato: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
