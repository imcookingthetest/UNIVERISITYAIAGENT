"""Percorsi, registro dei provider, ledger dei consumi e Free Gate."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = ROOT / "config" / "providers.json"
TESTDATA = ROOT / "testdata"
MANIFEST = TESTDATA / "manifest.json"
RESULTS = ROOT / "results"
REPORTS = ROOT / "reports"

SAFE_ORIGINS = {"synthetic", "self_recorded", "self_made"}
BLOCK_MARKERS = ("Secure Web Gateway", "Internet Filtering Policy", "Blocked by URL Filter")
KEYRING_SERVICE = "UniversityAgent-M0"


class GateError(Exception):
    """La chiamata non e' autorizzata e non deve partire."""


class BudgetError(GateError):
    """Il tetto di consumo dei test per oggi e' raggiunto."""


class NetworkBlocked(GateError):
    """La rete ha bloccato la richiesta: niente tentativi alternativi."""


def load_config(path: Path = CONFIG_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_manifest(path: Path = MANIFEST) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["files"]


def save_manifest(entries: list[dict], path: Path = MANIFEST) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"files": entries}, indent=2, ensure_ascii=False), encoding="utf-8")


def register_file(entry: dict) -> None:
    entries = [e for e in load_manifest() if e["path"] != entry["path"]]
    entries.append(entry)
    save_manifest(entries)


def get_secret(name: str) -> str | None:
    import keyring

    return keyring.get_password(KEYRING_SERVICE, name)


def utc_day() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def estimate_neurons(model_cfg: dict, audio_s: float = 0, in_tok: int = 0, out_tok: int = 0) -> float:
    total = audio_s / 60 * model_cfg.get("neurons_per_audio_min", 0)
    total += in_tok * model_cfg.get("neurons_per_m_in", 0) / 1e6
    total += out_tok * model_cfg.get("neurons_per_m_out", 0) / 1e6
    return total


class Ledger:
    COLUMNS = (
        "ts_utc day provider model stage test case_id ok status latency_ms audio_s in_tok out_tok "
        "reasoning_tok neurons_est routed_via error output_path extra"
    ).split()

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        cols = ", ".join(self.COLUMNS)
        self.db.execute(f"CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, {cols})")
        self.db.commit()

    def add(self, **row) -> None:
        row.setdefault("ts_utc", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
        row.setdefault("day", utc_day())
        if isinstance(row.get("extra"), (dict, list)):
            row["extra"] = json.dumps(row["extra"], ensure_ascii=False)
        unknown = set(row) - set(self.COLUMNS)
        if unknown:
            raise ValueError(f"colonne sconosciute: {unknown}")
        keys = list(row)
        self.db.execute(
            f"INSERT INTO calls ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
            [row[k] for k in keys],
        )
        self.db.commit()

    def done(self, case_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM calls WHERE case_id = ? AND ok = 1 ORDER BY id DESC LIMIT 1", (case_id,)
        ).fetchone()

    def rows(self, where: str = "1", params: tuple = ()) -> list[sqlite3.Row]:
        return self.db.execute(f"SELECT * FROM calls WHERE {where} ORDER BY id", params).fetchall()

    def used_today(self, provider: str, model: str | None = None) -> dict:
        sql = (
            "SELECT COUNT(*) n, COALESCE(SUM(neurons_est),0) neurons, COALESCE(SUM(audio_s),0) audio_s, "
            "COALESCE(SUM(in_tok),0)+COALESCE(SUM(out_tok),0) tokens FROM calls WHERE day = ? AND provider = ?"
        )
        params: list = [utc_day(), provider]
        if model:
            sql += " AND model = ?"
            params.append(model)
        return dict(self.db.execute(sql, params).fetchone())


class FreeGate:
    """Nega tutto cio' che non e' esplicitamente autorizzato."""

    def __init__(self, config: dict, ledger: Ledger, dry_run: bool = False):
        self.config = config
        self.ledger = ledger
        self.dry_run = dry_run
        self.blocked: set[str] = set()

    def model_cfg(self, provider: str, model: str) -> dict:
        return self.config["providers"][provider]["models"][model]

    def enabled_models(self, stage: str) -> list[tuple[str, str]]:
        out = []
        for name, prov in self.config["providers"].items():
            if not (prov["enabled_on_this_pc"] or self.dry_run):
                continue
            out += [(name, m) for m, c in prov["models"].items() if stage in c["stages"]]
        return out

    def check_url(self, provider: str, url: str) -> None:
        host = urlparse(url).hostname
        via = self.config["providers"][provider]["via"]
        local = host in ("127.0.0.1", "localhost")
        if self.dry_run:
            if not local:
                raise GateError("prova a secco: sono ammessi solo indirizzi locali")
        elif via == "router" and not local:
            raise GateError(f"{provider} si raggiunge solo tramite il router locale, non {host}")
        elif provider == "wit" and url.split("/")[2] != "api.wit.ai":
            raise GateError(f"indirizzo Wit.ai non ammesso: {host}")

    def check_files(self, files: list[Path]) -> None:
        listed = {(ROOT / e["path"]).resolve(): e for e in load_manifest()}
        for f in files:
            f = Path(f).resolve()
            entry = listed.get(f)
            if TESTDATA.resolve() not in f.parents or entry is None:
                raise GateError(f"file non registrato come materiale di prova: {f.name}")
            if entry.get("origin") not in SAFE_ORIGINS:
                raise GateError(f"origine non ammessa per {f.name}: {entry.get('origin')}")

    def check(self, provider: str, model: str, stage: str, files: list[Path] = (), *,
              audio_s: float = 0, tokens: int = 0, out_tokens: int = 0) -> None:
        prov = self.config["providers"].get(provider)
        if prov is None:
            raise GateError(f"provider non in elenco: {provider}")
        if provider in self.blocked:
            raise NetworkBlocked(f"{provider} bloccato dalla rete in questa esecuzione")
        if not prov["enabled_on_this_pc"] and not self.dry_run:
            raise GateError(f"{provider} disattivato su questo PC: {prov.get('disabled_reason', 'non autorizzato')}")
        cfg = prov["models"].get(model)
        if cfg is None or stage not in cfg["stages"]:
            raise GateError(f"modello o funzione non autorizzati: {provider}/{model} per {stage}")
        self.check_files(list(files))
        budget = prov.get("daily_test_budget", {})
        if "neurons" in budget:
            cost = estimate_neurons(cfg, audio_s, tokens, out_tokens)
            used = self.ledger.used_today(provider)["neurons"]
            if used + cost > budget["neurons"]:
                raise BudgetError(f"tetto di test {budget['neurons']} neuroni: usati {used:.0f}, richiesta {cost:.0f}")
        if "requests" in budget and self.ledger.used_today(provider)["n"] >= budget["requests"]:
            raise BudgetError(f"tetto di test di {budget['requests']} richieste raggiunto per {provider}")
        if "audio_seconds" in budget and audio_s:
            if self.ledger.used_today(provider, model)["audio_s"] + audio_s > budget["audio_seconds"]:
                raise BudgetError(f"tetto di test audio raggiunto per {model}")
        if "tokens_per_model" in budget and tokens:
            if self.ledger.used_today(provider, model)["tokens"] + tokens + out_tokens > budget["tokens_per_model"]:
                raise BudgetError(f"tetto di test token raggiunto per {model}")

    def inspect_response(self, provider: str, text: str) -> None:
        if any(marker in text for marker in BLOCK_MARKERS):
            self.blocked.add(provider)
            raise NetworkBlocked(f"il filtro di rete ha bloccato {provider}; non verranno fatti altri tentativi")
