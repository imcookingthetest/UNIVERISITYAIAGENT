"""SQLite (WAL): sessioni, blocchi audio, trascrizione, appunti, task, quote, chiamate ai provider.

Politica delle migrazioni (vedi docs/DATABASE.md):
- ogni cambiamento di schema è una migrazione ESPLICITA e numerata (MIGRATIONS), registrata in `schema_migrations`;
- solo modifiche additive e idempotenti: nessuna cancellazione di dati, nessun DROP, nessun reset;
- prima di applicare migrazioni a un database che contiene già dati, si crea una copia di sicurezza con la backup API
  di SQLite in `<cartella dati>/backups/` (se ne conservano le ultime 10);
- se una migrazione fallisce, la sua transazione viene annullata e l'applicazione non parte con uno schema a metà.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, course_id INTEGER REFERENCES courses(id), title TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'created',            -- created|recording|stopping|processing|reviewing|completed|interrupted
  language TEXT NOT NULL DEFAULT 'en', data_mode TEXT NOT NULL DEFAULT 'synthetic',
  started_at TEXT, ended_at TEXT, recorded_seconds REAL NOT NULL DEFAULT 0,
  merged_through INTEGER NOT NULL DEFAULT -1,       -- ultimo blocco audio unito nella trascrizione
  notes_cursor INTEGER NOT NULL DEFAULT -1,         -- ultimo blocco già usato per gli appunti
  notes_version INTEGER NOT NULL DEFAULT 0,
  topic TEXT NOT NULL DEFAULT '', rolling_summary TEXT NOT NULL DEFAULT '',
  last_notes_enqueued REAL NOT NULL DEFAULT 0, image_cursor INTEGER NOT NULL DEFAULT 0,
  stop_requested INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS audio_chunks(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), idx INTEGER NOT NULL,
  start_s REAL NOT NULL, end_s REAL NOT NULL, path TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',           -- pending|done|failed
  result_json TEXT, provider TEXT, model TEXT, is_mock INTEGER NOT NULL DEFAULT 0, error TEXT,
  UNIQUE(session_id, idx));
CREATE TABLE IF NOT EXISTS transcript(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), chunk_idx INTEGER NOT NULL,
  start_s REAL NOT NULL, end_s REAL NOT NULL, text TEXT NOT NULL,
  provider TEXT, model TEXT, is_mock INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_transcript ON transcript(session_id, chunk_idx);
CREATE TABLE IF NOT EXISTS materials(
  id INTEGER PRIMARY KEY, course_id INTEGER REFERENCES courses(id), session_id TEXT REFERENCES sessions(id),
  kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', pages INTEGER);
CREATE TABLE IF NOT EXISTS images(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), at_s REAL NOT NULL, path TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', description TEXT NOT NULL DEFAULT '', latex_json TEXT NOT NULL DEFAULT '[]',
  uncertain_json TEXT NOT NULL DEFAULT '[]', provider TEXT, model TEXT, is_mock INTEGER NOT NULL DEFAULT 0, used_in_notes INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes_blocks(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), position INTEGER NOT NULL,
  heading TEXT NOT NULL, markdown TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'ai',  -- ai|user
  locked INTEGER NOT NULL DEFAULT 0, uncertain INTEGER NOT NULL DEFAULT 0, is_mock INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS notes_log(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, block_id TEXT, op TEXT NOT NULL, result TEXT NOT NULL,
  old_md TEXT, new_md TEXT, by TEXT NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS quality_findings(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, block_id TEXT, kind TEXT NOT NULL, detail TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, session_id TEXT, kind TEXT NOT NULL, priority INTEGER NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
  dedupe_key TEXT, once INTEGER NOT NULL DEFAULT 1,
  state TEXT NOT NULL DEFAULT 'pending',            -- pending|running|done|failed|cancelled
  attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5,
  not_before REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0, last_error TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_tasks_claim ON tasks(state, priority, id);
CREATE INDEX IF NOT EXISTS ix_tasks_dedupe ON tasks(dedupe_key);
CREATE TABLE IF NOT EXISTS quota_usage(
  day TEXT NOT NULL, provider TEXT NOT NULL, unit TEXT NOT NULL, used REAL NOT NULL DEFAULT 0,
  PRIMARY KEY(day, provider, unit));
CREATE TABLE IF NOT EXISTS provider_calls(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, session_id TEXT, provider TEXT NOT NULL, model TEXT NOT NULL, stage TEXT NOT NULL,
  ok INTEGER NOT NULL, seconds REAL, cost_json TEXT, is_mock INTEGER NOT NULL DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, session_id TEXT, level TEXT NOT NULL, message TEXT NOT NULL);
"""

# Colonne aggiunte nel tempo (database esistenti): solo ALTER TABLE ADD COLUMN, mai cancellazioni.
ADDITIVE_COLUMNS = {
    "tasks": {"agent": "TEXT", "parent_id": "INTEGER", "source_refs": "TEXT", "started_at": "REAL", "finished_at": "REAL",
              "model": "TEXT", "usage_json": "TEXT", "error_code": "TEXT"},
    "provider_calls": {"task_id": "INTEGER", "agent": "TEXT", "error_code": "TEXT", "in_tokens": "INTEGER",
                       "out_tokens": "INTEGER", "fallback_from": "TEXT"},
    "quality_findings": {"severity": "TEXT", "suggestion": "TEXT", "evidence": "TEXT", "status": "TEXT NOT NULL DEFAULT 'open'",
                         "round": "INTEGER NOT NULL DEFAULT 0", "task_id": "INTEGER"},
    "notes_blocks": {"sources_json": "TEXT NOT NULL DEFAULT '[]'"},
    "materials": {"parts_json": "TEXT NOT NULL DEFAULT '[]'", "status": "TEXT NOT NULL DEFAULT 'done'"},
    "sessions": {"quality_rounds": "INTEGER NOT NULL DEFAULT 0", "notes_rounds": "INTEGER NOT NULL DEFAULT 0",
                 "review_started": "REAL NOT NULL DEFAULT 0"},
}
MIGRATIONS = ADDITIVE_COLUMNS      # nome storico, usato da strumenti di audit

EXTRA = """
CREATE TABLE IF NOT EXISTS session_terms(
  session_id TEXT NOT NULL, term TEXT NOT NULL, definition TEXT NOT NULL, source TEXT,
  PRIMARY KEY(session_id, term));
CREATE TABLE IF NOT EXISTS model_usage(
  day TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, requests INTEGER NOT NULL DEFAULT 0,
  tokens INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, provider, model));
CREATE INDEX IF NOT EXISTS ix_tasks_session ON tasks(session_id, kind, state);
"""

# Registro dell'uso del provider (Neurons): una riga per chiamata, idempotente grazie a call_key.
USAGE = """
CREATE TABLE IF NOT EXISTS usage_ledger(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL, day TEXT NOT NULL, ts REAL NOT NULL,
  model TEXT NOT NULL, agent TEXT, session_id TEXT, task_id INTEGER, attempt INTEGER,
  unit TEXT NOT NULL DEFAULT 'neurons', amount REAL NOT NULL,
  source TEXT NOT NULL,                  -- measured | estimated | unknown
  basis TEXT NOT NULL,                   -- da dove viene il numero (usage.neurons, audio_seconds, tokens_reported, ...)
  ok INTEGER NOT NULL DEFAULT 1, superseded INTEGER NOT NULL DEFAULT 0,
  call_key TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS ix_ledger_day ON usage_ledger(provider, account, day);
CREATE INDEX IF NOT EXISTS ix_ledger_task ON usage_ledger(task_id);
CREATE TABLE IF NOT EXISTS usage_reservations(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL, day TEXT NOT NULL, amount REAL NOT NULL,
  created_at REAL NOT NULL, expires_at REAL NOT NULL, stage TEXT, agent TEXT, model TEXT, session_id TEXT,
  task_id INTEGER, attempt INTEGER, call_key TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS ix_resv_day ON usage_reservations(provider, account, day);
"""

# Salvaguardie a livello di database: nessun valore di stato inventato e nessun ritorno indietro di un task concluso.
GUARDS = """
CREATE TRIGGER IF NOT EXISTS trg_tasks_state_insert BEFORE INSERT ON tasks
WHEN NEW.state NOT IN ('pending','running','done','failed','cancelled')
BEGIN SELECT RAISE(ABORT, 'invalid task state'); END;
CREATE TRIGGER IF NOT EXISTS trg_tasks_state_update BEFORE UPDATE OF state ON tasks
WHEN NEW.state NOT IN ('pending','running','done','failed','cancelled')
BEGIN SELECT RAISE(ABORT, 'invalid task state'); END;
CREATE TRIGGER IF NOT EXISTS trg_tasks_no_reopen BEFORE UPDATE OF state ON tasks
WHEN OLD.state IN ('done','cancelled') AND NEW.state <> OLD.state
BEGIN SELECT RAISE(ABORT, 'a completed or cancelled task cannot change state'); END;
CREATE TRIGGER IF NOT EXISTS trg_sessions_state_insert BEFORE INSERT ON sessions
WHEN NEW.state NOT IN ('created','recording','stopping','processing','reviewing','completed','interrupted')
BEGIN SELECT RAISE(ABORT, 'invalid session state'); END;
CREATE TRIGGER IF NOT EXISTS trg_sessions_state_update BEFORE UPDATE OF state ON sessions
WHEN NEW.state NOT IN ('created','recording','stopping','processing','reviewing','completed','interrupted')
BEGIN SELECT RAISE(ABORT, 'invalid session state'); END;
"""


# ---- Migrazione 6: chiavi esterne mancanti -------------------------------------------------------------------------
# Mappa delle relazioni (vedi docs/DATABASE.md). Regole di cancellazione:
#  - dati di lavoro che dipendono dalla lezione, con valore storico (task, registro appunti, segnalazioni): RESTRICT, una
#    lezione con storia non si cancella per sbaglio;
#  - registri di uso e di audit (provider_calls, events, usage_ledger, usage_reservations): SET NULL, la riga sopravvive anche se
#    il task o la lezione spariscono: il consumo storico non si perde mai;
#  - dati derivati e rigenerabili (session_terms): CASCADE;
#  - notes_log.block_id resta senza chiave: registra anche operazioni rifiutate su blocchi inesistenti o rimossi.
FK_TABLES = {
    "tasks": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, session_id TEXT REFERENCES sessions(id) ON DELETE RESTRICT, kind TEXT NOT NULL,
  priority INTEGER NOT NULL, payload TEXT NOT NULL DEFAULT '{{}}', dedupe_key TEXT, once INTEGER NOT NULL DEFAULT 1,
  state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5,
  not_before REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0, last_error TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL,
  agent TEXT, parent_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL, source_refs TEXT, started_at REAL, finished_at REAL,
  model TEXT, usage_json TEXT, error_code TEXT, wait_reason TEXT)""",
    "notes_log": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE RESTRICT, block_id TEXT,
  op TEXT NOT NULL, result TEXT NOT NULL, old_md TEXT, new_md TEXT, by TEXT NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')))""",
    "quality_findings": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE RESTRICT,
  block_id TEXT REFERENCES notes_blocks(id) ON DELETE SET NULL, kind TEXT NOT NULL, detail TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (datetime('now')), severity TEXT, suggestion TEXT, evidence TEXT,
  status TEXT NOT NULL DEFAULT 'open', round INTEGER NOT NULL DEFAULT 0,
  task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL)""",
    "provider_calls": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
  provider TEXT NOT NULL, model TEXT NOT NULL, stage TEXT NOT NULL, ok INTEGER NOT NULL, seconds REAL, cost_json TEXT,
  is_mock INTEGER NOT NULL DEFAULT 0, error TEXT, task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL, agent TEXT,
  error_code TEXT, in_tokens INTEGER, out_tokens INTEGER, fallback_from TEXT)""",
    "events": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
  level TEXT NOT NULL, message TEXT NOT NULL)""",
    "session_terms": """CREATE TABLE {n}(
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, term TEXT NOT NULL, definition TEXT NOT NULL,
  source TEXT, PRIMARY KEY(session_id, term))""",
    "usage_ledger": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL, day TEXT NOT NULL, ts REAL NOT NULL,
  model TEXT NOT NULL, agent TEXT, session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
  task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL, attempt INTEGER,
  unit TEXT NOT NULL DEFAULT 'neurons', amount REAL NOT NULL, source TEXT NOT NULL, basis TEXT NOT NULL,
  ok INTEGER NOT NULL DEFAULT 1, superseded INTEGER NOT NULL DEFAULT 0, call_key TEXT NOT NULL UNIQUE)""",
    "usage_reservations": """CREATE TABLE {n}(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL, day TEXT NOT NULL, amount REAL NOT NULL,
  created_at REAL NOT NULL, expires_at REAL NOT NULL, stage TEXT, agent TEXT, model TEXT,
  session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL, task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
  attempt INTEGER, call_key TEXT NOT NULL UNIQUE)""",
}
# (tabella, colonna, tabella padre): riferimenti NULLABILI. Un riferimento orfano preesistente viene azzerato (la riga resta).
FK_NULLABLE = [("tasks", "session_id", "sessions"), ("tasks", "parent_id", "tasks"),
               ("quality_findings", "block_id", "notes_blocks"), ("quality_findings", "task_id", "tasks"),
               ("provider_calls", "session_id", "sessions"), ("provider_calls", "task_id", "tasks"),
               ("events", "session_id", "sessions"), ("usage_ledger", "session_id", "sessions"),
               ("usage_ledger", "task_id", "tasks"), ("usage_reservations", "session_id", "sessions"),
               ("usage_reservations", "task_id", "tasks")]
# Riferimenti NON nullabili: un orfano blocca la migrazione (nulla viene cancellato né inventato).
FK_REQUIRED = [("notes_log", "session_id", "sessions"), ("quality_findings", "session_id", "sessions"),
               ("session_terms", "session_id", "sessions")]
FK_INDEXES = """
CREATE INDEX IF NOT EXISTS ix_tasks_claim ON tasks(state, priority, id);
CREATE INDEX IF NOT EXISTS ix_tasks_dedupe ON tasks(dedupe_key);
CREATE INDEX IF NOT EXISTS ix_tasks_session ON tasks(session_id, kind, state);
CREATE INDEX IF NOT EXISTS ix_tasks_parent ON tasks(parent_id);
CREATE INDEX IF NOT EXISTS ix_notes_log_session ON notes_log(session_id, id);
CREATE INDEX IF NOT EXISTS ix_findings_session ON quality_findings(session_id, status);
CREATE INDEX IF NOT EXISTS ix_findings_block ON quality_findings(block_id);
CREATE INDEX IF NOT EXISTS ix_findings_task ON quality_findings(task_id);
CREATE INDEX IF NOT EXISTS ix_calls_session ON provider_calls(session_id, ts);
CREATE INDEX IF NOT EXISTS ix_calls_task ON provider_calls(task_id);
CREATE INDEX IF NOT EXISTS ix_events_session ON events(session_id, ts);
CREATE INDEX IF NOT EXISTS ix_ledger_day ON usage_ledger(provider, account, day);
CREATE INDEX IF NOT EXISTS ix_ledger_task ON usage_ledger(task_id);
CREATE INDEX IF NOT EXISTS ix_ledger_session ON usage_ledger(session_id);
CREATE INDEX IF NOT EXISTS ix_resv_day ON usage_reservations(provider, account, day);
CREATE INDEX IF NOT EXISTS ix_resv_task ON usage_reservations(task_id);
CREATE INDEX IF NOT EXISTS ix_images_session ON images(session_id, at_s);
CREATE INDEX IF NOT EXISTS ix_blocks_session ON notes_blocks(session_id, position);
CREATE INDEX IF NOT EXISTS ix_materials_course ON materials(course_id);
CREATE INDEX IF NOT EXISTS ix_materials_session ON materials(session_id);
CREATE INDEX IF NOT EXISTS ix_sessions_course ON sessions(course_id);
"""

# Migrazione 7: origine del consumo (app / importazione storica) e baseline esterna della dashboard Cloudflare.
BASELINES = """
CREATE TABLE IF NOT EXISTS quota_baselines(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL, day TEXT NOT NULL,
  dashboard_total REAL NOT NULL,        -- consumo del giorno letto dall'utente sulla dashboard del provider
  app_recorded REAL NOT NULL,           -- quanto l'app aveva già registrato (misurato + stimato) in quel momento
  external REAL NOT NULL,               -- dashboard_total - app_recorded (>= 0): consumo che l'app non ha generato
  entered_at REAL NOT NULL, note TEXT, superseded INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_baseline_day ON quota_baselines(provider, account, day);
"""


def _exec_script(conn: sqlite3.Connection, script: str) -> None:
    """Esegue più istruzioni DENTRO la transazione corrente (executescript farebbe un COMMIT implicito)."""
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                conn.execute(buf)
            buf = ""
    if buf.strip():
        conn.execute(buf)


def _add_columns(conn: sqlite3.Connection, table: str, cols: dict[str, str]) -> None:
    have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for col, decl in cols.items():
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def _m1_baseline(conn): _exec_script(conn, SCHEMA)
def _m2_multiagent_columns(conn):
    for table, cols in ADDITIVE_COLUMNS.items():
        _add_columns(conn, table, cols)
    _exec_script(conn, EXTRA)
def _m3_task_wait_reason(conn):
    _add_columns(conn, "tasks", {"wait_reason": "TEXT"})     # quota | provider | retry (stato di attesa leggibile)
def _m4_usage_ledger(conn): _exec_script(conn, USAGE)
def _m5_state_guards(conn): _exec_script(conn, GUARDS)


def _m6_foreign_keys(conn: sqlite3.Connection) -> None:
    """Aggiunge le chiavi esterne mancanti ricostruendo le tabelle (procedura ufficiale SQLite: copia, sostituzione,
    ricreazione di indici e trigger). Gira con foreign_keys=OFF (impostato da migrate()) dentro UNA transazione: se
    qualcosa non torna, tutto viene annullato. Nessuna riga viene cancellata."""
    cleared: list[str] = []
    for table, col, parent in FK_NULLABLE:       # riferimenti orfani nullabili: azzerati, la riga resta
        n = conn.execute(f"UPDATE {table} SET {col}=NULL WHERE {col} IS NOT NULL AND {col} NOT IN (SELECT id FROM {parent})").rowcount
        if n:
            cleared.append(f"{table}.{col}: {n}")
    for table, col, parent in FK_REQUIRED:       # riferimenti obbligatori orfani: non si tocca nulla, si ferma la migrazione
        n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} NOT IN (SELECT id FROM {parent})").fetchone()[0]
        if n:
            raise RuntimeError(f"Migration 6 stopped: {n} rows in {table}.{col} refer to a missing {parent} row. "
                               "Nothing was changed (the pre-migration backup is in the backups folder).")
    for table, ddl in FK_TABLES.items():
        have = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
        conn.execute(f"DROP TABLE IF EXISTS {table}__new")
        conn.execute(ddl.format(n=f"{table}__new"))
        new = [r["name"] for r in conn.execute(f"PRAGMA table_info({table}__new)")]
        common = ", ".join(c for c in new if c in have)
        before = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        conn.execute(f"INSERT INTO {table}__new({common}) SELECT {common} FROM {table}")
        if conn.execute(f"SELECT COUNT(*) FROM {table}__new").fetchone()[0] != before:
            raise RuntimeError(f"Migration 6 stopped: row count of {table} changed during the copy")
        conn.execute(f"DROP TABLE {table}")
        conn.execute(f"ALTER TABLE {table}__new RENAME TO {table}")
    _exec_script(conn, FK_INDEXES)
    _exec_script(conn, GUARDS)                   # i trigger di `tasks` sono spariti con la vecchia tabella
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"Migration 6 stopped: {len(bad)} foreign key violations, first: {tuple(bad[0])}")
    if cleared:
        conn.execute("INSERT INTO events(ts,session_id,level,message) VALUES(?,NULL,'warn',?)",
                     (time.time(), "Migration 6 cleared orphan references (rows kept): " + ", ".join(cleared)))


def _m8_rich_note_elements(conn: sqlite3.Connection) -> None:
    # NULL = blocco di solo testo (tutti i blocchi esistenti); altrimenti JSON con la lista di elementi tipizzati validati
    _add_columns(conn, "notes_blocks", {"elements_json": "TEXT"})


def _m9_photo_staging(conn: sqlite3.Connection) -> None:
    # release_at: quando una foto 'staged' viene inviata all'analisi (NULL = subito); added_at: momento reale dell'aggiunta
    _add_columns(conn, "images", {"release_at": "REAL", "added_at": "REAL"})


CHAT_SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_messages(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), role TEXT NOT NULL,   -- user|assistant
  text TEXT NOT NULL, image_ids TEXT NOT NULL DEFAULT '[]', task_id INTEGER, reply_to INTEGER,
  model TEXT, is_mock INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_chat_session ON chat_messages(session_id, id);
"""


def _m10_chat_and_material_time(conn: sqlite3.Connection) -> None:
    # chat_messages: domande dello studente e risposte dell'assistente, legate alla lezione; materials.added_at: quando è stato importato
    _exec_script(conn, CHAT_SCHEMA)
    _add_columns(conn, "materials", {"added_at": "REAL"})


def _m11_attempt_records(conn: sqlite3.Connection) -> None:
    # Ogni tentativo verso un provider è una riga di provider_calls (un nuovo tentativo di un task = un'altra riga). Colonne nuove:
    # attempt/seq = tentativo del task e numero della chiamata al suo interno; http_status = esito HTTP (NULL se non c'è stata
    # risposta); usage_source = 'measured' (token restituiti dal provider) o 'none' (mai inventati); total_tokens; retry_after.
    _add_columns(conn, "provider_calls", {"attempt": "INTEGER", "seq": "INTEGER", "http_status": "INTEGER",
                                          "usage_source": "TEXT", "total_tokens": "INTEGER", "retry_after": "REAL"})
    conn.execute("CREATE INDEX IF NOT EXISTS ix_calls_model_ts ON provider_calls(provider, model, ts)")


QUALITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_reviews(
  session_id TEXT NOT NULL REFERENCES sessions(id), block_id TEXT NOT NULL, content_hash TEXT NOT NULL,
  reviewed_at REAL NOT NULL, round INTEGER NOT NULL DEFAULT 0, task_id INTEGER, model TEXT,
  PRIMARY KEY(session_id, block_id));
"""


def _m12_quality_incremental(conn: sqlite3.Connection) -> None:
    # quality_reviews: per ogni blocco, l'impronta del testo che il Quality Agent ha già verificato (un blocco invariato non si
    # rimanda al modello). provider_calls.error_class: causa del fallimento (provider_unavailable, rate_limited, quota_exhausted,
    # timeout, network, auth, invalid_request, invalid_output, ...), distinta dallo stato HTTP; request_chars: dimensione della richiesta.
    _exec_script(conn, QUALITY_SCHEMA)
    _add_columns(conn, "provider_calls", {"error_class": "TEXT", "request_chars": "INTEGER"})


def _m7_baselines_and_origin(conn: sqlite3.Connection) -> None:
    _add_columns(conn, "usage_ledger", {"origin": "TEXT NOT NULL DEFAULT 'app'", "note": "TEXT"})
    _exec_script(conn, BASELINES)


# Migrazioni che richiedono foreign_keys=OFF per tutta la durata (DROP/RENAME di tabelle referenziate).
FK_OFF_MIGRATIONS = {6}

# (versione, nome, funzione). MAI modificare una migrazione già rilasciata: se ne aggiunge una nuova.
SCHEMA_MIGRATIONS = [
    (1, "baseline schema", _m1_baseline),
    (2, "multi-agent columns and tables", _m2_multiagent_columns),
    (3, "tasks.wait_reason (waiting for quota/provider/retry)", _m3_task_wait_reason),
    (4, "usage_ledger and usage_reservations (Cloudflare Neurons accounting)", _m4_usage_ledger),
    (5, "state guards (valid states, no reopening of completed tasks)", _m5_state_guards),
    (6, "foreign keys and indexes (tasks, notes_log, findings, provider_calls, events, session_terms, usage records)",
     _m6_foreign_keys),
    (7, "usage_ledger.origin/note and quota_baselines (external dashboard baseline)", _m7_baselines_and_origin),
    (8, "notes_blocks.elements_json (typed rich-note elements)", _m8_rich_note_elements),
    (9, "images.release_at/added_at (photo staging before analysis)", _m9_photo_staging),
    (10, "chat_messages (lesson assistant) and materials.added_at", _m10_chat_and_material_time),
    (11, "provider_calls attempt records (attempt, seq, http_status, usage_source, total_tokens, retry_after)",
     _m11_attempt_records),
    (12, "quality_reviews (incremental review) and provider_calls.error_class/request_chars", _m12_quality_incremental),
]
KEEP_BACKUPS = 10


def backup_database(path: Path, label: str = "auto") -> Path | None:
    """Copia coerente con la backup API di SQLite (sicura anche con il database in uso). None se il file non c'è."""
    path = Path(path)
    if not path.exists():
        return None
    folder = path.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{path.stem}_{time.strftime('%Y%m%d_%H%M%S')}_{label}.db"
    src = sqlite3.connect(path)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    for old in sorted(folder.glob(f"{path.stem}_*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return dest


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.last_backup: Path | None = None
        self.migrate()

    # ---------- migrazioni ----------
    def migrate(self) -> list[int]:
        conn = self.connect()
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
                         " applied_at TEXT NOT NULL DEFAULT (datetime('now')))")
            done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
            pending = [m for m in SCHEMA_MIGRATIONS if m[0] not in done]
            if not pending:
                return []
            has_data = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone()[0]
        finally:
            conn.close()
        if has_data:        # database già in uso: copia di sicurezza PRIMA di toccare lo schema
            self.last_backup = backup_database(self.path, "pre-migration")
        applied: list[int] = []
        for version, name, fn in pending:
            conn = self.connect()
            try:
                if version in FK_OFF_MIGRATIONS:
                    conn.execute("PRAGMA foreign_keys=OFF")      # deve essere impostato FUORI da una transazione
                conn.execute("BEGIN IMMEDIATE")
                fn(conn)
                conn.execute("INSERT INTO schema_migrations(version,name) VALUES(?,?)", (version, name))
                conn.execute("COMMIT")
                applied.append(version)
                if version in FK_OFF_MIGRATIONS:
                    conn.execute("PRAGMA foreign_keys=ON")
                    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise RuntimeError(f"integrity_check failed after migration {version}")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()
        return applied

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    @contextmanager
    def tx(self):
        """Transazione che scrive (BEGIN IMMEDIATE): un solo scrittore alla volta."""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        conn = self.connect()
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        rows = self.query(sql, args)
        return rows[0] if rows else None

    def execute(self, sql: str, args: tuple = ()) -> int:
        with self.tx() as conn:
            return conn.execute(sql, args).lastrowid

    @staticmethod
    def known_refs(conn: sqlite3.Connection, session_id: str | None, task_id: int | None = None) -> tuple[str | None, int | None]:
        """Registri di audit e di consumo non devono MAI perdere una riga per un riferimento che non esiste (per esempio un
        task di prova senza lezione): un riferimento sconosciuto diventa NULL, il resto della riga viene scritto lo stesso."""
        if session_id is not None and not conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
            session_id = None
        if task_id is not None and not conn.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
            task_id = None
        return session_id, task_id

    def event(self, session_id: str | None, level: str, message: str, ts: float | None = None) -> None:
        from .secrets_store import redact
        with self.tx() as conn:
            sid, _ = self.known_refs(conn, session_id)
            conn.execute("INSERT INTO events(ts,session_id,level,message) VALUES(?,?,?,?)",
                         (ts if ts is not None else time.time(), sid, level, (redact(message) or "")[:2000]))
