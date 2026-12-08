# Protezioni: gate Gemini, quota Cloudflare, credenziali, coda (2026-12-02)

Nessuna delle funzioni descritte qui è stata provata con un provider reale: sono verificate da test automatici con provider
finti e rete chiusa. La verifica sul campo è la lezione reale dell'utente.

## 1. Gate di fatturazione Gemini (fail-closed)

Obiettivo: nessuna richiesta a Google finché l'utente non ha verificato che il progetto Google **non ha un account di
fatturazione**. La chiave nelle impostazioni **non** autorizza nulla da sola.

- Stato in `%LOCALAPPDATA%\UniversityAgent\provider_gates.json`. Predefinito: **chiuso**. File mancante, corrotto o con campi
  sconosciuti = chiuso.
- Si apre solo con la dichiarazione esplicita dell'utente (Impostazioni → *Gemini billing protection*): nome del progetto e frase
  esatta `NO BILLING ACCOUNT IS LINKED TO THIS PROJECT`. Il programma non può vedere né cambiare la fatturazione Google.
- La dichiarazione è legata alla chiave salvata (impronta SHA-256): **cambiando chiave il gate si chiude**. Scade dopo 30 giorni.
- Messaggio mostrato: `Gemini unavailable – billing verification required`.
- Punti di controllo indipendenti (basta che uno funzioni): (1) router (`Gateway.why_unusable`), (2) creazione dell'adapter nel
  Gateway, (3) adapter `GeminiChat`/`GeminiStt`, (4) `GuardedSession`: blocca **qualsiasi** richiesta a
  `generativelanguage.googleapis.com`, anche la lista dei modelli e il "Check" delle impostazioni, (5) client WebSocket Live.
- Registro modelli, benchmark e integrazioni Gemini restano nel codice; sono semplicemente non utilizzabili finché il gate è chiuso.
  I modelli bloccati dal gate non compaiono come "fallback".
- Azione manuale richiesta: creare/scegliere un progetto Google **senza fatturazione**, verificarlo in AI Studio, salvare la sua
  chiave, poi dichiarare il gate. Fino ad allora il profilo *Cloudflare-only* è l'unico attivo.

## 2. Quota Manager Cloudflare (`neurons.py`)

- **Registro** (`usage_ledger`): una riga per chiamata con account (solo impronta del Account ID), provider, modello, agente,
  sessione, task, istante, quantità e **fonte**: `measured` (la risposta riporta `usage.neurons`), `estimated` (prezzi ufficiali
  + margine 10%: per esempio Whisper, che non restituisce Neurons), `unknown` (richiesta rifiutata o esito non confermato).
  Una stima non viene mai mostrata come misura; la schermata separa Measured / Estimated / Reserved / Rejected.
- **Un solo conteggio per tentativo**: un nuovo tentativo dello stesso task sostituisce le righe precedenti non confermate o
  interrotte (stesso modello); il recupero dopo crash converte le prenotazioni rimaste in stime `interrupted`.
  Nel dubbio si sovra-conta (direzione sicura).
- **Giorno e reset**: giorno UTC, reset alle 00:00 UTC (confermato dalla pagina prezzi ufficiale Cloudflare).
- **Assegnazione**: 10.000 Neurons/giorno, valore massimo del piano Free; l'utente può solo abbassarlo. Il piano non è
  rilevabile dall'app: si conferma con una dichiarazione (pulsante nelle impostazioni). Senza conferma si usa comunque 10.000 come
  tetto (sicuro per entrambi i piani).
- **Soglie** (configurabili, massimo 95%): 75% avviso · 80% stop dei lavori discrezionali (quality, correction, vision) · 85% stop
  di ogni richiesta. I tetti per stadio già esistenti restano validi.
- **Prenotazione prima dell'invio**: dentro `BEGIN IMMEDIATE` (atomica tra thread) si somma consumo + prenotazioni + costo stimato
  della richiesta; se supererebbe la soglia la richiesta **non parte**. Prenotazione scade dopo 600 s.
- **Priorità**: registrazione > trascrizione > appunti > immagini > qualità. Alla soglia dell'80% si fermano per primi i lavori
  discrezionali, la trascrizione e gli appunti proseguono fino all'85%.
- **Quota esaurita o soglia raggiunta**: la registrazione non si ferma mai; i task restano in coda come
  **"Waiting for provider quota"**, ricontrollati al massimo ogni 15 minuti e ripresi dopo il reset. Una lezione non diventa
  mai "completed" con task obbligatori in coda (resta `processing`). L'unica uscita è l'annullamento esplicito del task da parte
  dell'utente (la revisione di qualità può invece scadere con avviso).
- **Fallimenti**: richiesta rifiutata prima dell'esecuzione → costo 0 (fonte `unknown`); esito non confermato → stima prudente
  contata; errore di quota dal provider → il consumo viene portato al 100%; risposta fallita con `usage.neurons` → misurata.
- **Nessuna rotazione tra account, nessuna scorciatoia**: un solo account configurato.
- **Limiti noti**: il consumo di altri strumenti sullo stesso account non è visibile all'app (si recupera solo con la baseline
  qui sotto). Whisper è sempre una stima. La prenotazione di un modello di chat usa `max_tokens` come caso peggiore, quindi può
  essere prudente. Il conteggio effettivo va confrontato con la dashboard Cloudflare dopo la lezione reale.

### Riconciliazione con la dashboard (Fase 2, fase 1.2)

Formula: `usato = misurato + stimato + esterno`, con `esterno = max(0, totale_dashboard − registrato_dall'app)`.

1. **Importazione storica** (`python -m universityagent.usage_import [--apply]`, dry-run di default): ricostruisce dai file dei
   benchmark (`app/backend/live/results/`) il consumo Cloudflare reale, nei giorni UTC originali, con `origin='benchmark_import'`
   e chiave idempotente `hist:<percorso>#<n>` (rieseguire non duplica). Regole: solo Cloudflare; le prove con fallimento
   *simulato* sono escluse; `measured` da `usage.neurons` della risposta; tentativi precedenti non misurati sono `estimated`;
   la v2 riporta già la somma dei tentativi (nessun extra); Whisper è `estimated` (secondi di audio × prezzo ufficiale);
   una chiamata fallita davvero è `estimated unconfirmed_failure`. Mai azzerato in silenzio.
   Esito applicato al database reale: **71 righe, 6.373,7 Neurons** (misurati 5.607,5 · stimati 766,2) tutte nel giorno UTC
   2026-12-02. Il totale riferito dall'utente era circa 7.400: la differenza (~1.000) non è ricostruibile dai file e si recupera
   solo con la baseline manuale.
2. **Baseline manuale**: in Impostazioni → Cloudflare l'utente legge i Neurons di oggi (giorno UTC) sulla dashboard e li
   inserisce (`PUT /quota/cloudflare/baseline`). La baseline vale per il giorno UTC corrente; un valore inferiore al registro
   non riduce mai il consumo (flag `dashboard_below_ledger`). Un nuovo giorno UTC riparte da "Not reconciled" e `external=0`.
3. **Schermata**: assegnazione, baseline esterna, misurato (con quota importata dai benchmark), stimato, prenotato, rimanente,
   percentuale, ultima riconciliazione, reset UTC, avviso "Not reconciled" finché non c'è una baseline del giorno.
4. Soglie 75/80/85% invariate; la registrazione non si ferma; i task restano "Waiting for provider quota"; nessun piano a
   pagamento; nessuna rotazione di account.

**Azione manuale dell'utente prima della lezione reale:** inserire i Neurons di oggi dalla dashboard. Dopo le 00:00 UTC
(01:00 ora italiana) il conteggio ricomincia da zero e la storia del 2026-12-02 non pesa più sul nuovo giorno.

## 3. Credenziali

- Account ID e token Cloudflare in **due voci separate** del Windows Credential Manager (`cloudflare_account_id`,
  `cloudflare_token`); il backend le ricompone solo in memoria. La vecchia voce combinata `ACCOUNT:TOKEN` viene letta e migrata al
  primo avvio (rilettura verificata prima di cancellare quella vecchia). **Non ancora eseguita sul computer reale.**
- Nessuna chiave nel database, nei log, nelle esportazioni, nelle eccezioni, nei report o nel codice (`redact()` ripulisce errori,
  eventi e task; verificato con una scansione dei file del progetto: unico risultato, un valore finto in un test).
- Credenziale rifiutata dal provider (401/403): ne viene ricordata solo l'impronta e **non viene più usata** finché non viene
  sostituita; nessuna richiesta ripetuta.
- Le chiavi incollate in precedenza in chat vanno **ruotate dall'utente** (azione manuale).

## 4. Stati dei task e coda

Stati nel database: `pending | running | done | failed | cancelled` (invariati). Stato mostrato: pending, running, retrying,
completed, failed, waiting_for_quota ("Waiting for provider quota"), waiting_for_provider ("Waiting for provider"), cancelled.
Gli esiti (`complete/fail/defer`) funzionano solo sul task `running` con lo stesso numero di tentativo: un worker obsoleto non
può sovrascrivere il lavoro. `POST /tasks/{id}/retry` riporta un task `failed` in coda.

## 5. Routing dei modelli

Invariato rispetto ai test già validati: profili *Recommended* e *Cloudflare-only*; modelli a pagamento esclusi; nessuna
sostituzione automatica a pagamento; il Note Applier resta l'unico scrittore degli appunti. Cambia solo che il Gateway
prenota la quota prima di ogni richiesta Cloudflare e che Gemini è escluso quando il gate è chiuso.

## 6. Script che chiamano provider reali

`app/backend/live/*.py` (tranne `bench_assets.py` e `report_v2.py`, locali) e i comandi `audio|segments|writing|vision|lecture` di
`tools/provider_tests/run.py` escono con codice 2 se manca `UA_ALLOW_LIVE_AI=1`, senza leggere chiavi né aprire connessioni.
Non passano dal Quota Manager: i loro consumi non appaiono nel registro dell'app.
