# University Agent (V1 prototype)

Windows desktop assistant that records a lecture, transcribes it and writes study notes while the lecture goes on.
**English only** (interface, lectures, notes). Prototype: **synthetic test data only**, free provider quotas only, no payment method.

## Run
Double-click `UniversityAgent.cmd` (or run it from PowerShell). It opens the desktop app, which starts and stops the local Python backend by itself.
User data lives in `%LOCALAPPDATA%\UniversityAgent\` (database, audio, backups, gate state), separate from this repository.

First use: open **Settings** and add the Cloudflare **Account ID** and **API token** (two separate fields, Workers AI permission only).
Keys go into Windows Credential Manager and never into the database, logs or exports.
Without a working provider the app still records and keeps sessions; transcription and notes wait in the queue as "Waiting for provider quota/provider".

**Gemini is off by default** (`Gemini unavailable – billing verification required`). Even with a valid key stored, no request is sent to Google until you
declare, in Settings, a Google project that has no billing account. See `docs/PROTEZIONI_QUOTE_E_CREDENZIALI.md`.

**Cloudflare quota:** Settings shows measured, estimated and reserved Neurons for the day (UTC), the remaining budget and the preventive stops
(75% warning, 80% pause of optional work, 85% stop). Recording never stops; blocked work waits and resumes after the 00:00 UTC reset.

## Develop and test
```powershell
cd app\backend
..\..\.venv\Scripts\python.exe -m pytest -q          # backend tests: mock providers, fake local servers, network closed (no AI calls)
..\..\.venv\Scripts\python.exe -m universityagent.dbaudit   # read-only database audit
cd ..\desktop
..\..\runtime\node\npx.cmd tsc --noEmit               # type-check the interface
..\..\runtime\node\npx.cmd vite build                 # build the interface
```
If `npx.cmd` reports that `node` is not found, put `runtime\node` on `PATH` first (`$env:PATH = "$PWD\..\..\runtime\node;$env:PATH"`).
Fake providers for development only: set `UA_ALLOW_MOCK=1` (optionally `UA_MOCK_TEXT`, `UA_NOTES_INTERVAL`). Anything they produce is flagged MOCK in the UI and in the exported Markdown.

Scripts that call **real** AI providers (`app/backend/live/*.py`, `tools/provider_tests/run.py audio|segments|writing|vision|lecture`) refuse to start unless
`UA_ALLOW_LIVE_AI=1` is set for that run. They do not go through the app's quota manager.

## Where things are
| Path | Content |
|---|---|
| `app/backend/universityagent/` | Backend: recorder, queue, agents, gateway, quota manager, notes, API |
| `app/backend/tests/` | Automatic tests (no network) |
| `app/backend/live/` | Evaluation scripts that call real providers (opt-in only) |
| `app/desktop/` | Electron + React + TypeScript interface (`src/styles/tokens.css` is the design system) |
| `config/app_providers.json` | The single app configuration: provider/model allowlist, per-stage chains, quota thresholds (deny by default) |
| `docs/STRUTTURA_PROGETTO.md` | Repository structure and what lives where |
| `docs/DATABASE.md` | Tables, migrations, backup policy, audit, data-safety guarantees |
| `docs/PROTEZIONI_QUOTE_E_CREDENZIALI.md` | Gemini gate, Cloudflare quota accounting, credentials, task states, known limits |
| `docs/ARCHITETTURA_V1.md`, `docs/ARCHITETTURA_MULTIAGENTE.md` | Architecture, status of every provider, what is tested and how |
| `docs/APPUNTI_RICCHI.md` | Rich notes: block types, validation rules, graphs and diagrams, Markdown export |
| `reports/FASE2_REPORT.md` | Phase 2 report: what is implemented, verified, mock tested, and still awaiting a real lecture |
| `docs/OVH_termini.md` | OVH terms and the real test (provider disabled) |
| `tools/` , `testdata/` , `reports/` , `results/` | Earlier M0 provider-test harness, synthetic data, benchmark reports and raw results (kept unchanged) |
