# Struttura del progetto (2026-12-02)

Questa struttura è stata **verificata, non riorganizzata**: nessun file è stato spostato o eliminato nel consolidamento, perché
i percorsi sono usati da script, report e test (vedi "Riferimenti verificati"). Codice dell'app, strumenti di prova e dati
sono già separati.

```
UNIVERSITYAI/
├─ UniversityAgent.cmd         Punto d'ingresso dell'utente: costruisce l'interfaccia (prima volta) e apre Electron
├─ README.md                   Avvio rapido, test, mappa
├─ requirements.txt            Dipendenze Python del progetto
├─ config/
│  ├─ app_providers.json       UNICA configurazione dell'app: modelli, stadi, profili, soglie di quota, nota sul gate Gemini
│  └─ providers.json           Configurazione del vecchio banco di prova M0 (usata solo da tools/)
├─ app/
│  ├─ backend/                 Codice Python (FastAPI)
│  │  ├─ universityagent/      CODICE DELL'APP (vedi sotto)
│  │  ├─ tests/                Test automatici: provider finti, server locali finti, rete chiusa (conftest.py)
│  │  ├─ live/                 Script di valutazione che chiamano provider REALI. Richiedono UA_ALLOW_LIVE_AI=1 (_guard.py)
│  │  └─ dev_server.py         Avvio del backend per sviluppo
│  └─ desktop/                 Electron + React + TypeScript (src/, electron/, dist/ generata)
├─ tools/
│  ├─ provider_tests/          Banco di prova M0 (chiamate reali con --dry-run per simulare). Richiede UA_ALLOW_LIVE_AI=1
│  └─ router/                  Avvio/blocco del router locale usato in M0
├─ testdata/                   Audio e immagini SINTETICI (non dati reali)
├─ docs/                       Documentazione (questa cartella)
├─ reports/                    Report storici dei benchmark: conservati senza modifiche
├─ results/                    Risultati grezzi dei benchmark (ignorata da .gitignore): conservati
└─ runtime/                    Node portatile, cache npm, router di terze parti. Non è codice dell'app
```

Dati di esecuzione (database, audio, backup, gate Gemini): **fuori dal repository**, in `%LOCALAPPDATA%\UniversityAgent\`:

| Percorso | Contenuto |
|---|---|
| `data\universityagent.db` (+ `-wal`, `-shm`) | Database SQLite (WAL) |
| `data\audio\` | Audio registrato a blocchi, per sessione |
| `backups\` | Copie del database prima di ogni migrazione (ultime 10) |
| `provider_gates.json` | Stato del gate Gemini (vedi `PROTEZIONI_QUOTE_E_CREDENZIALI.md`) |

## Codice dell'app (`app/backend/universityagent/`)

| Modulo | Responsabilità |
|---|---|
| `config.py` | Percorsi, impostazioni, caricamento di `config/app_providers.json` (unico punto di configurazione) |
| `db.py` | Schema, migrazioni numerate, backup automatico, trigger di stato |
| `dbaudit.py` | Audit del database in sola lettura (`python -m universityagent.dbaudit`) |
| `recorder.py` | Registrazione a blocchi con sovrapposizione; l'audio è su disco prima di ogni elaborazione |
| `transcript.py` | Unione dei blocchi trascritti, senza parole duplicate nelle sovrapposizioni |
| `taskqueue.py` | Coda dei task: stati, recupero dopo crash, protezione dalle scritture obsolete |
| `orchestrator.py` | Esegue i task, avvia agenti, finalizzazione/completamento della lezione |
| `agents.py`, `contracts.py`, `registry.py` | Agenti specialisti, schemi dei dati tra agenti, registro modelli/profili |
| `gateway.py` | UNICO punto verso i provider: allowlist, gate, quote, prenotazioni, fallback consentiti |
| `neurons.py` | Quota Manager Cloudflare (registro, prenotazioni, soglie) |
| `quota.py` | Contatori generici per gli altri provider (richieste/minuti), fermi prima del limite |
| `providers/` | Codice specifico dei provider, isolato: `http.py` (adapter), `check.py` (verifica chiavi), `gate.py` (gate Gemini), `base.py`, `mock.py` (solo sviluppo) |
| `secrets_store.py` | Credential Manager, `redact()`, migrazione credenziale Cloudflare combinata |
| `notes.py` | `NoteStore`: unico scrittore degli appunti (Note Applier), transazionale |
| `materials.py`, `prefs.py`, `memory.py` | Importazione materiali, preferenze locali (mai chiavi), memoria nulla di V1 |
| `server.py`, `sessions.py`, `api.py`, `runtime.py` | Avvio su 127.0.0.1, stato lezione, API locale, composizione dell'applicazione |

## Riferimenti verificati prima di decidere di non spostare

- `config.py` legge `config/app_providers.json`; `tools/provider_tests/uatest/core.py` e `tools/router/lock_down_router.py`
  leggono `config/providers.json` → entrambi i file restano dove sono.
- Gli script in `app/backend/live/` calcolano la radice come `parents[3]` e importano `tools/provider_tests`; i report in
  `reports/` e `results/` citano questi percorsi. Spostarli romperebbe gli script e la tracciabilità dei benchmark.
- `UniversityAgent.cmd` e `.claude/launch.json` usano `app\desktop`; `electron/main.cjs` avvia `python -m universityagent` dentro `app/backend`.
- Duplicazioni cercate: nessuna copia del codice dell'app fuori da `app/`. `results/**/data/universityagent.db` sono database
  di prove passate (dati sintetici), non usati dall'app.

## Separazione codice app / strumenti di prova / dati

- **Codice app**: `app/backend/universityagent`, `app/desktop/src`, `app/desktop/electron`.
- **Strumenti di prova**: `app/backend/tests` (nessuna rete), `app/backend/live` e `tools/` (chiamano provider reali, bloccati
  da `UA_ALLOW_LIVE_AI=1`).
- **Dati**: sintetici in `testdata/`, risultati in `results/` e `reports/`, dati dell'utente in `%LOCALAPPDATA%`.
- Il codice di ogni provider vive in `providers/` e nella voce corrispondente di `config/app_providers.json`.

## Cose da pulire a mano (non fatte, per prudenza)

- `.env.example` ora descrive solo che non servono chiavi in file.
- File temporanei rigenerabili: `__pycache__/`, `.pytest_cache/` (già in `.gitignore`).
- `results/` contiene 7 database di prove sintetiche passate; si possono archiviare quando non servono più ai report.
