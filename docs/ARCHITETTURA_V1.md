# University Agent V1 — stato dell'implementazione (aggiornato 2026-12-02)

> Architettura multi-agente (orchestratore, contratti, registro modelli, router, tracciamento): `docs/ARCHITETTURA_MULTIAGENTE.md`. Benchmark reali: `reports/BENCHMARK_PROVIDER.md`.

Prototipo, dati **solo sintetici**, lingua **solo inglese**. Backend Python 3.12 + FastAPI in `app/backend/universityagent/`, interfaccia Electron + React + TypeScript in `app/desktop/`. Dati dell'utente in `%LOCALAPPDATA%\UniversityAgent\data\` (fuori dal repository).

## Moduli
| Modulo | Funzione | Verifica |
|---|---|---|
| `db.py`, `dbaudit.py` | SQLite WAL: corsi, sessioni, blocchi audio, trascrizione, materiali, immagini, appunti, task, quote, registro Neurons, chiamate, eventi; migrazioni numerate con backup automatico, trigger di stato; audit in sola lettura (`docs/DATABASE.md`) | tutti i test, `test_safety` |
| `neurons.py`, `providers/gate.py` | Quota Manager Cloudflare e gate di fatturazione Gemini (`docs/PROTEZIONI_QUOTE_E_CREDENZIALI.md`) | `test_safety` |
| `taskqueue.py` | Coda persistente: priorità stt 1 → notes 2 → vision 3 → quality 4, dedupe, backoff, lease, ripresa dopo arresto | `test_core`, `test_materials_vision_quality` |
| `recorder.py` | Registrazione continua, file intero + blocchi 45 s con overlap 1,5 s, recupero dal file intero, STOP che termina con microfono reale | `test_core`, `test_pipeline`; **microfono reale provato a mano** |
| `transcript.py` | Unione in ordine, rimozione duplicati da overlap, lacune dichiarate | `test_core`, `test_pipeline` |
| `gateway.py` | Unico punto verso i provider: allowlist, modalità dati, credenziali, quote prima della chiamata, frequenza, circuit breaker, registro; nessun fallback non in elenco o a pagamento | `test_core` |
| `providers/http.py` | Adapter: OpenAI-compatibile, Cloudflare Workers AI diretto, Gemini chat e Gemini 3.5 Transcribe (tempi per parola); pagine di blocco aziendali riconosciute e mai aggirate; diagnostica per chiamata (HTTP, tempo, token) senza chiavi | `test_http_adapters` (server finto) |
| `providers/check.py`, `secrets_store.py` | Verifica delle chiavi senza inferenza; Credential Manager; `redact()` toglie le chiavi da errori, eventi, task e file | `test_http_adapters`, `test_materials_vision_quality` |
| `providers/mock.py` | Provider FINTI, solo con `UA_ALLOW_MOCK=1`; risultati marcati `is_mock`, appunti con `[MOCK]` | — |
| `agents.py` | Audio, Context Manager, Writing, Vision, Quality (il Quality Agent segnala, non riscrive) | `test_pipeline`, `test_materials_vision_quality` (mock) |
| `materials.py` | Import PDF (pypdfium2), PPTX (python-pptx), immagini (Pillow); originali conservati | `test_materials_vision_quality` con file sintetici |
| `notes.py` | Unico scrittore degli appunti: versione, blocchi dell'utente mai sovrascritti, registro, Markdown con avvisi di incertezza e lacune | `test_core`, `test_pipeline` |
| `orchestrator.py`, `sessions.py` | Esecuzione per priorità, retry, rinvii, START/STOP, recupero sessioni interrotte | `test_pipeline` |
| `api.py`, `server.py` | API locale su 127.0.0.1 con token casuale generato da Electron | `test_api`, `test_materials_vision_quality` |
| `memory.py` | `MemoryAdapter` astratto, solo `NullMemory` (V2 non implementata) | — |
| `app/desktop/electron/` | Avvio e chiusura del backend, finestra sicura (context isolation, sandbox, CSP), finestre di dialogo | **provato a mano**: finestra aperta, backend avviato, chiusura senza processi residui |
| `app/desktop/src/` | Design system (`styles/tokens.css`), Courses, Lesson (setup/live), Notes editor (KaTeX, autosalvataggio), Settings | type-check pulito, build, **provato a mano** nel browser integrato con backend vero |

## Cosa è stato provato davvero e cosa no
**Provato davvero (reale):** registrazione dal microfono del PC (test di livello; lezione di circa 2 minuti con provider finti, durante la quale è emerso un difetto: lo STOP non terminava con il microfono vero, corretto e riprovato: STOP in 0,8 s su una registrazione di 6 s), segmentazione e salvataggio dell'audio, import PPTX, scheda KaTeX, modifica e salvataggio di una sezione, recupero di una sessione rimasta in "stopping", avvio/chiusura di Electron con il backend, un tentativo reale verso OVH (fallito, `docs/OVH_termini.md`).
**Provato solo con provider finti o server locali finti, rete chiusa (105 test automatici dopo il consolidamento del 2026-12-02; erano 67):** tutta la catena trascrizione → appunti → immagini → revisione, errori di rete e provider, quote, registro dei Neurons, gate Gemini, recupero dopo crash, concorrenza sulle scritture, migrazioni con backup.
**Provato con provider reali solo su materiali sintetici brevi:** i benchmark in `reports/BENCHMARK_PROVIDER.md` (Cloudflare e, in precedenza, Gemini). **Mai provato** con una lezione reale lunga (circa un'ora): resta il test dell'utente. Procedura e script: `docs/TEST_PROVIDER_REALI.md`.
Consolidamento senza chiamate AI (2026-12-02): `docs/STRUTTURA_PROGETTO.md`, `docs/DATABASE.md`, `docs/PROTEZIONI_QUOTE_E_CREDENZIALI.md`.

## Provider
| Provider | Stato |
|---|---|
| Cloudflare | Adapter pronti, Quota Manager con registro e soglie 75/80/85%. Account ID e token in due campi separati in Settings (Credential Manager) |
| Gemini | Adapter pronto ma **bloccato dal gate di fatturazione** (`Gemini unavailable – billing verification required`) finché l'utente non dichiara un progetto senza fatturazione. Termini nel file di configurazione (clausola SEE sui servizi a pagamento, revisione umana nel livello gratuito) |
| OVH | **Disabilitato**: HTTP 429 con limite di 1 richiesta/anno su questo IP |
| Groq | Rimosso su decisione dell'utente |
| Mock | Solo sviluppo |

## Limiti noti
- Il Writing Agent riceve il testo nuovo in blocchi interi; sessioni molto lunghe con tanti arretrati richiederanno più giri (testato solo su sessioni brevi).
- Se il microfono si scollega, la registrazione si ferma con un errore visibile; non c'è riconnessione automatica.
- La lezione interrotta (crash) non riprende la registrazione: viene chiusa con l'audio salvato e riportata in elaborazione.
- Nessun installer: si avvia con `UniversityAgent.cmd`.
- Gli appunti con più provider alternati potrebbero variare di stile.
