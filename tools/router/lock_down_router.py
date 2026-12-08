"""Deny-by-default per il router: resta attivo solo cio' che e' elencato in config/providers.json.

Va eseguito con il router FERMO. Non legge ne' stampa chiavi. Con --check controlla soltanto
(il router puo' essere acceso) ed esce con errore se trova qualcosa fuori elenco.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = Path(os.environ.get("LOCALAPPDATA", "")) / "UniversityAgent" / "freellmapi" / "freeapi.db"
OVERRIDE_COLUMNS = {"enabled": "enabled", "supportsVision": "supports_vision"}


def allowed_models(cfg: dict) -> dict[tuple[str, str], dict]:
    return {
        (name, model): spec.get("router_overrides", {})
        for name, prov in cfg["providers"].items()
        if prov["via"] == "router" and prov["enabled_on_this_pc"]
        for model, spec in prov["models"].items()
    }


def violations(con: sqlite3.Connection, allowed: dict) -> list[str]:
    providers = {p for p, _ in allowed}
    out = [f"chiave attiva non ammessa: {p}" for (p,) in
           con.execute("SELECT DISTINCT platform FROM api_keys WHERE enabled = 1") if p not in providers]
    for table in ("models", "media_models", "embedding_models"):
        out += [f"{table}: attivo fuori elenco {p}/{m}" for p, m in
                con.execute(f"SELECT platform, model_id FROM {table} WHERE enabled = 1") if (p, m) not in allowed]
    for (platform, model), overrides in allowed.items():
        if overrides.get("supportsVision"):
            row = con.execute("SELECT supports_vision FROM models WHERE platform=? AND model_id=?",
                              (platform, model)).fetchone()
            if not row or not row[0]:
                out.append(f"visione non abilitata: {platform}/{model}")
    return out


def apply(con: sqlite3.Connection, allowed: dict) -> None:
    providers = sorted({p for p, _ in allowed})
    marks = ",".join("?" * len(providers)) or "''"
    con.execute(f"UPDATE api_keys SET enabled = 0 WHERE platform NOT IN ({marks})", providers)
    for table in ("models", "media_models", "embedding_models"):
        for rowid, platform, model in con.execute(f"SELECT id, platform, model_id FROM {table}").fetchall():
            wanted = (platform, model) in allowed
            con.execute(f"UPDATE {table} SET enabled = ? WHERE id = ?", (int(wanted), rowid))
    # Le scelte sui modelli dei provider ammessi devono sopravvivere agli aggiornamenti del catalogo.
    rows = con.execute(f"SELECT platform, model_id FROM models WHERE platform IN ({marks})", providers).fetchall()
    for platform, model in rows:
        wanted = (platform, model) in allowed
        patch = {"enabled": wanted, **(allowed.get((platform, model)) or {})}
        for key, value in patch.items():
            con.execute(f"UPDATE models SET {OVERRIDE_COLUMNS[key]} = ? WHERE platform = ? AND model_id = ?",
                        (int(value), platform, model))
        con.execute(
            "INSERT INTO model_overrides (platform, model_id, overrides_json, updated_at) "
            "VALUES (?, ?, ?, datetime('now')) ON CONFLICT(platform, model_id) "
            "DO UPDATE SET overrides_json = excluded.overrides_json, updated_at = excluded.updated_at",
            (platform, model, json.dumps(patch)),
        )


def main() -> int:
    check_only = "--check" in sys.argv
    if not check_only:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", 3001)) == 0:
                print("Il router e' in esecuzione: fermalo prima di eseguire questo script.")
                return 2
    if not DB.exists():
        print(f"Database del router non trovato: {DB}")
        return 2
    allowed = allowed_models(json.loads((ROOT / "config" / "providers.json").read_text(encoding="utf-8")))
    con = sqlite3.connect(DB)
    if not check_only:
        with con:
            apply(con, allowed)
    problems = violations(con, allowed)
    for p in problems[:20]:
        print(p)
    active = con.execute("SELECT platform, model_id FROM models WHERE enabled = 1 "
                         "UNION SELECT platform, model_id FROM media_models WHERE enabled = 1").fetchall()
    print("Attivi:", ", ".join(f"{p}/{m}" for p, m in sorted(active)) or "nessuno")
    print("Controllo superato." if not problems else f"{len(problems)} elementi fuori elenco.")
    con.close()
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
