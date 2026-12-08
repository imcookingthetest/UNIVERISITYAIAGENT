# University Agent — fase M0 (verifica dei provider) — archivio

Strumenti di prova dei provider usati prima dello sviluppo dell'app (cartella `tools/`). Ancora funzionanti. Regole: solo quote gratuite, nessun metodo di pagamento, solo materiale di prova, nessun aggiramento dei filtri di rete. Groq è stato rimosso dal progetto (bloccato dal filtro aziendale).

Tutti i comandi in PowerShell dalla cartella del progetto.

## Chiavi
1. Avvia il router: `.venv\Scripts\python.exe tools\router\start_router.py`
2. In un browser apri `http://localhost:3001`, crea l'account locale del router.
3. Cloudflare: token con il solo permesso **Workers AI** + Account ID, inseriti nella pagina **Keys** come `ACCOUNT_ID:TOKEN`.
4. Copia la chiave del router e salvala: `.venv\Scripts\python.exe tools\provider_tests\setup_keys.py`

## Prove
`.venv\Scripts\python.exe tools\provider_tests\run.py preflight`, poi `vision`, `writing`, `audio`, `segments`.
Il report è in `reports/M0_report.md`. Tetto di test: 8.000 neuroni Cloudflare al giorno (reset 00:00 UTC).
Controllo senza consumare quote: `.venv\Scripts\python.exe -m unittest discover -s tools\provider_tests\tests` e `run.py --dry-run vision`.

## Struttura
`config/providers.json` (elenco M0), `tools/router/`, `tools/provider_tests/`, `testdata/`, `results/`, `reports/`.
