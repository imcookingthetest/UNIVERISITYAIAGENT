# University Agent — architettura multi-agente (2026-12-02)

L'app è una squadra di agenti specializzati, coordinati da **un solo orchestratore** deterministico, quello esistente esteso, senza un secondo orchestratore in concorrenza.

Regole:
- **Ruoli:** un agente non chiama mai un altro agente. Ogni passaggio di lavoro è un **task tracciato** in coda, con contratto dati validato.
- **Modelli:** nessun LLM decide il flusso. I modelli fanno solo compiti delimitati (trascrivere, leggere un'immagine, scrivere una patch, revisionare, correggere un blocco).
- **Framework:** nessun framework di agenti esterno: il backend Python esistente basta, e un framework non porterebbe benefici concreti.
- **Riferimenti di progetto:**
  - [Anthropic, Building Effective Agents](https://www.anthropic.com/research/building-effective-agents): workflow semplici, evaluator-optimizer;
  - [OpenAI, Agent Orchestration](https://developers.openai.com/api/docs/guides/agents/orchestration): controllo centralizzato e handoff espliciti;
  - [Google, Multi-Agent Patterns](https://developers.googleblog.com/developers-guide-to-multi-agent-patterns-in-adk/): pipeline sequenziale, parallelo, coordinatore.

## Diagramma

```mermaid
flowchart LR
    MIC[Recorder<br/>mai dipendente da modelli o code] -->|blocco 45 s + full.wav| Q[(Coda SQLite<br/>task tracciati)]
    UI[Foto / PDF / PPTX] --> Q
    Q --> ORC{{Session Orchestrator<br/>deterministico}}
    ORC -->|stt| AUD[Audio Agent]
    ORC -->|vision| VIS[Vision Agent]
    ORC -->|document| DOC[Document Agent<br/>PDF/PPTX deterministico]
    AUD -->|AudioResult| TR[Unione in ordine<br/>+ lacune dichiarate]
    TR --> CM[Context Manager<br/>deterministico, budget fisso]
    VIS -->|VisualEvidence| CM
    DOC -->|DocumentEvidence| CM
    ORC -->|notes| WR[Writing Agent]
    CM --> WR
    WR -->|NotesPatch| NA[Note Applier<br/>NoteStore: versione, blocchi utente protetti]
    ORC -->|quality, bassa priorità| QA[Quality Agent<br/>solo segnalazioni]
    NA --> QA
    QA -->|QualityReport| ORC
    ORC -->|correction| WR2[Writing Agent<br/>correzione mirata]
    WR2 -->|CorrectionPatch| NA
    NA --> MD[notes.md]
    subgraph Gateway / Model Router
      GW[allowlist · test reali passed · modalità · quote · RPM/TPM/RPD · circuit breaker · registro]
    end
    AUD -.-> GW
    VIS -.-> GW
    WR -.-> GW
    QA -.-> GW
    WR2 -.-> GW
```

## Agenti (`app/backend/universityagent/registry.py`)
| Agente | Task | Modello | Ingresso → Uscita (contratto) | Timeout / tentativi | Quota max | Concorrenza |
|---|---|---|---|---|---|---|
| Audio | `stt` | stadio `stt`, modalità audio | blocco audio → `AudioResult` (tempi assoluti, `audio:<sid>:<n>`, incertezze) | 180 s / 5 | 90% | 2 |
| Vision | `vision` | stadio `vision`, modalità immagine | foto → `VisualEvidence` (testo, LaTeX, diagramma, incertezze) | 150 s / 4 | 80% | 1 |
| Document | `document` | nessuno per PDF/PPTX; visione per immagini importate | materiale → `DocumentEvidence` (parti con `page N` / `slide N`) | 120 s / 3 | — | 1 |
| Writing | `notes` | stadio `notes` | contesto → `NotesPatch` (add/append/update, fonti, termini) | 300 s / 5 | 90% | 1 |
| Correction | `correction` | stadio `notes` | finding + blocco + trascrizione → `CorrectionPatch` | 240 s / 3 | 75% | 1 |
| Quality | `quality` | stadio `quality` | blocchi + trascrizione → `QualityReport` (gravità, proposta, evidenza) | 240 s / 3 | 60% | 1 |
| Finalizer / Completer | `finalize` / `complete` | nessuno | sessione → stato | brevi, molti rinvii | — | 1 |

**Componenti deterministici, non agenti LLM:**
- **Context Manager:** sintesi progressiva, argomento, termini definiti, trascrizione nuova con tempi, immagini `[img:N]` e materiali `[doc:N/slide K]`, con budget di caratteri fisso. Nelle lezioni lunghe si manda solo il nuovo testo, mai tutta la trascrizione: provato su 3 ore simulate.
- **Note Applier (`NoteStore`):** unico scrittore degli appunti.
  - Controlla la versione: una patch su una versione vecchia viene rifiutata e rifatta.
  - Non tocca mai i blocchi scritti dall'utente.
  - Registra ogni modifica in `notes_log` e scrive in modo atomico (transazione SQLite).
  - La rimozione di un blocco è ammessa solo nel ciclo di correzione e solo per blocchi dell'IA; il testo resta nel registro.
- **Controlli sull'output dei modelli**, prima di ogni patch:
  - riparazione degli escape LaTeX nel JSON;
  - estrazione robusta anche con blocchi di codice negli appunti;
  - controllo di integrità: niente caratteri di controllo né a capo dentro `$...$`.

  Sono tutti nati da difetti osservati con modelli reali (report, sezione 6).

## Orchestratore (`orchestrator.py`)
- **Pipeline sequenziale:** blocco audio → Audio Agent → unione in ordine → Context Manager → Writing Agent ogni `notes_interval_s` (7 min) o a un evento importante (nuova foto) → Note Applier.
- **Parallelo:** 3 worker. Ogni agente ha un limite di concorrenza; per esempio la trascrizione di due blocchi procede mentre si analizza una foto. Lo slot si prende in modo atomico.
- **Dispatcher:** il tipo di task decide l'agente. Il Model Router del Gateway sceglie il modello.
- **Evaluator-optimizer:**
  - durante la lezione il Quality Agent rivede gli ultimi blocchi ogni 3 giri di appunti, a priorità bassa;
  - i finding gravi o medi e correggibili diventano task `correction` (al massimo 5 per revisione);
  - il Writing Agent propone una correzione su un solo blocco, usando solo la trascrizione;
  - il Note Applier la applica se la versione è valida e il blocco non è dell'utente;
  - un finding senza fonte sufficiente resta `unresolved`;
  - il Quality Agent non scrive mai negli appunti.
- **STOP:**
  1. `finalize` attende trascrizione, appunti, immagini e documenti. **Dal consolidamento del 2026-12-02** un task obbligatorio in attesa di quota o di provider (stato "Waiting for provider quota"/"Waiting for provider") **non** viene più saltato: la lezione resta `processing` con l'audio salvato e riprende da sola; l'unica uscita è l'annullamento esplicito del task da parte dell'utente;
  2. fa i giri finali di appunti ed esporta `notes.md`;
  3. stato `reviewing`, revisione finale su tutti i blocchi e correzioni;
  4. `complete` riesporta e mette lo stato `completed`.

  Questo vale solo per la **revisione di qualità**: se non può partire (quota o nessun modello), dopo `review_timeout_s` (15 min) la lezione si chiude comunque, con un avviso visibile, e la revisione resta in coda. Le lacune di trascrizione sono sempre elencate.
- **Affidabilità:**
  - coda persistente con lease e ripresa dopo un riavvio;
  - deduplica;
  - backoff esponenziale con jitter (0,5–1,5×), con base e tetto per agente;
  - annullamento (`POST /tasks/{id}/cancel`, ma mai per trascrizione e chiusura);
  - circuit breaker per provider;
  - limiti per modello;
  - un errore di output non valido ha il codice `invalid_output` e viene ritentato.
- **Tracciamento** (`GET /sessions/{sid}/trace`):
  - ogni task registra id, sessione, agente, modello usato, task padre, fonti (`audio:`, `img:`, `doc:`, `finding:`), inizio e fine, tentativi, uso (Neurons o token), codice e testo dell'errore;
  - ogni chiamata a un provider è legata a task e agente, con token, codice di errore e modello saltato (`fallback_from`);
  - le chiavi sono tolte da ogni messaggio (`redact`).

## Fase 2: orchestrazione in tempo reale e ingressi visivi (2026-12-02)

Stato di ogni funzione: vedi `reports/FASE2_REPORT.md` (Implemented / Locally verified / Mock tested / Awaiting the user's real lecture test).

- **Contratti espliciti** (`contracts.py`, mappa `AGENT_CONTRACTS`): per ogni agente sono dichiarati ingresso, uscita tipizzata e dove scrive.
  L'unico che scrive in `notes_blocks` è il Note Applier (verificato da un test). Il **Context Manager** non usa modelli e produce un
  `ContextBundle` validato: trascrizione nuova con tempi `[MM:SS]`, foto (`img:N`), materiali (`doc:N/parte`), riassunto progressivo,
  indice dei blocchi, **registro delle formule** (massimo 30 formule, 1500 caratteri, una per derivazione = ultimo passo, senza doppioni)
  e **dubbi aperti** (massimo 15, 1000 caratteri: blocchi segnati incerti, elementi `uncertainty`, parti illeggibili delle foto).
  Così audio, visione e documenti arrivano nello stesso contesto con il loro ID fonte, e il Writing Agent mantiene lo stesso simbolismo.
- **Aggiornamento incrementale degli appunti.** Ogni `notes_interval_s` (7 min). **Prima**, ma mai prima di `notes_early_min_s` (2 min)
  dall'ultimo giro, se nel testo nuovo compare un segnale verbale importante (`IMPORTANT_CUES`: es. "will be on the exam", "remember
  that", "important"; deterministico, nessun modello) o se è stata elaborata una foto. L'evento è scritto nel registro della lezione
  ("early notes update: …"). Il task porta la fonte `event:important`.
- **Indicatori di stato** (`sessions.py::_phases`, campo `phases` di `GET /sessions/{sid}`): *Listening*, *Transcribing*, *Analyzing visual
  input*, *Writing notes*, *Reviewing*, *Waiting for provider quota*, *Processing incomplete sections*. Derivati dalla coda: nessun dato
  nuovo, nessuna tabella. Più fasi possono essere attive insieme; la prima dell'elenco è quella principale.
- **Foto** (`photos.py`): una foto aggiunta (pulsante, trascinamento, Ctrl+V, Ctrl+Maiusc+P; più foto di seguito) resta `staged` per
  `photo_stage_s` (10 s). In quel tempo si vede l'anteprima, si può **sostituire** (`PUT /images/{id}`, stesso ID e stesso momento della
  lezione), **togliere** (`DELETE /images/{id}`) o inviare subito (`POST /images/{id}/analyze`). Poi passa a `pending` e il task `vision`
  è in coda: da quel momento tocca/sostituzione danno `409`. Allo STOP le foto ancora parcheggiate partono subito; una sessione non più in
  registrazione le invia al giro successivo dell'orchestratore. Stato per foto (`phase`): staged · queued · reading · waiting_for_quota ·
  waiting_for_provider · retrying · done · failed, con l'errore leggibile e `POST /images/{id}/retry` per le fallite. Un task di
  visione in attesa di quota **resta in coda** e riparte da solo (`finalize` non chiude la lezione finché una foto è in attesa).
  L'interfaccia mostra descrizione, formule (KaTeX) e parti poco chiare lette dal modello; dalle note, `img:N` apre la foto con gli stessi dati.

## Registro modelli e router (`config/app_providers.json`, `registry.py`, `gateway.py`)
**Ogni modello registra:**
- provider, ID API verificato e nome visualizzato;
- modalità e stadi;
- livello gratuito verificato;
- limiti RPM/TPM/RPD, contesto e vincoli;
- esito dei test reali **per stadio** (`passed`/`failed`/`untested`);
- stato (attivo/deprecato) e punteggi del benchmark.

**Regole deterministiche del router.** Si usa un modello solo se tutte queste condizioni valgono:
- è nella catena del profilo attivo, in quell'ordine;
- il suo stadio ha esito `passed`;
- il livello gratuito è verificato;
- supporta la modalità richiesta (audio o immagine);
- il provider è abilitato e la credenziale c'è e non è stata rifiutata dal provider (401/403: non più usata finché non viene sostituita);
- il provider non è sospeso;
- per Gemini: il gate di fatturazione è aperto (`docs/PROTEZIONI_QUOTE_E_CREDENZIALI.md`);
- c'è quota (con il tetto dell'agente); per Cloudflare la quota in Neurons è **prenotata prima dell'invio** e rispetta le soglie 75/80/85%;
- c'è margine nei limiti del modello (80% di RPM/TPM/RPD).

Se nessun modello va bene, il task resta in coda (`Deferred`) con il motivo, visibile nell'interfaccia. Se si usa un modello di riserva, l'evento viene scritto nel registro della lezione: non ci sono cambi silenziosi. In Settings, "Agents and model routing" mostra per ogni agente la catena, il modello in uso e il motivo per cui gli altri sono esclusi.

## Catene per agente, classificazione degli errori e Quality incrementale (2026-12-04)
**Catene.** Precedenza per ogni stadio/agente: scelta dell'utente (Custom) > `agent_chains` del profilo > `chains` del profilo > `stage_chains`.
**Aggiornamento 2026-12-04 (espansione provider):** il profilo "Best Settings" ora mette GPT-OSS 120B (Cloudflare) come primo modello di Writing, Correction,
Chat e Quality, e Gemma 4 31B IT (Google AI Studio, `gemma-4-31b-it`) come PRIMA riserva; seguono Gemma 4 26B (Cloudflare) e, per Quality, Mistral Small 3.1
e Gemini Flash-Lite. Qwen 3.8 27B (BlazeAPI) e DeepSeek V4 Pro (Router9) sono selezionabili ma non compaiono in nessuna catena di default (test in `tests/test_phase5.py`).
Prima di questo aggiornamento Gemma 4 31B IT era il primo modello e GPT-OSS non era una riserva automatica. Audio: Cloudflare Whisper Large v3 Turbo, senza riserva Gemini.
Gemma 4 31B IT è dichiarato in `trial_models` del profilo: il router lo accetta anche con test `untested`, ma non viene mai marcato `passed`
senza un benchmark. Un modello `failed`, deprecato o non gratuito non è mai instradabile.
L'agente a cui si attribuisce una chiamata è `ACTING_AGENT` (parametro `agent=` di `Gateway.chat/transcribe`), altrimenti l'agente del task in corso:
così anche i giri di scrittura del task di chiusura usano la catena di Writing.

**Classi di errore** (`provider_calls.error_class`): `provider_unavailable` (502/503/UNAVAILABLE), `timeout`, `network`, `rate_limited` (429),
`quota_exhausted` (429 di giornata), `auth` (401/403), `payment_required` (402), `invalid_request` (400/404/413/422),
`invalid_output` (HTTP 200 ma contenuto inutilizzabile: vuoto, troncato, JSON non valido), `provider_error`. Un 503 non è mai un problema di quota.
- Interruttore di circuito per modello: solo `provider_unavailable`/`timeout`/`network` lo contano; ≥3 errori e ≥50% in 20 minuti → pausa 300 s,
  che raddoppia fino a 1800 s (con jitter 0,85–1,15); dopo la pausa passa una sola richiesta di prova.
- 503 → pausa del solo modello 30·2^(n−1) s con jitter (max 600 s); 429 rispetta `Retry-After`; 400/413/422 non fermano il modello (si contano per task).
- Tetto per task: al massimo 2 errori per modello (`MAX_FAILS_PER_MODEL_PER_TASK`), poi il task passa alla riserva o resta in attesa con la causa visibile.
- Guardia di dimensione: una richiesta più grande del TPM del modello non viene nemmeno inviata.
- Un tentativo fallito non è mai un successo: `ok=0` con la sua classe; un `invalid_output` rilevato dopo la risposta corregge la riga (`mark_invalid_output`) e i token restano contati.
- Token Google: i token di ragionamento (`thoughtsTokenCount`) sono fatturati ma fuori da `candidatesTokenCount`: l'uscita registrata è la somma.

**Quality Agent (`quality.py`).** Per ogni blocco la revisione usa: contesto di lezione compatto (≤2.600 caratteri), il blocco, gli estratti di
trascrizione scelti dagli istanti citati e dalle parole rare in comune (tutta la trascrizione solo se ≤6.000 caratteri), l'elenco di ciò che è già
stato segnalato. Lotti da ≤4 blocchi e ≤5.000 caratteri. L'hash del contenuto (`quality_reviews`) evita di rivedere blocchi invariati. Un passo
di completezza separato guarda solo i tratti di trascrizione con <30% di vocabolario in comune con gli appunti (≤3 per passata, solo alla chiusura).
Un'incoerenza senza citazione verificabile (≥80% delle parole negli estratti inviati) diventa `uncertain`, non correggibile in automatico.
Tetto di 12 richieste per task, poi un task di continuazione. Commit per lotto: un nuovo tentativo riparte da dove si era fermato.

## Espansione provider: Qwen 3.8 27B via BlazeAPI e DeepSeek V4 Pro via Router9 (2026-12-04)
**Qwen 3.8 27B passa solo da BlazeAPI** (`blazeapi`, API compatibile OpenAI, `https://api.blazeapi.org/paid/v1`, modello `free/qwen3.8-27b`, chiave `blaze-…` in Windows Credential Manager).
Per scelta dell'utente non passa più da Cloudflare: la rotta `@cf/qwen/qwen3.8-27b` era stata integrata e provata con 16 richieste reali (circa 1.121 Neurons), poi è stata rimossa dal
catalogo e da ogni catena. Il modello è solo testo (visione, strumenti e streaming non sono verificati su questa rotta), contesto 128.000, uscita massima 16.000, `limits.rpm` 10.
Il tetto gratuito è di 200.000 token al giorno, condivisi da tutte le rotte gratuite e da tutte le chiavi dell'account (il FAQ di BlazeAPI parla di 550.000: l'app usa il valore più basso finché `usage` non riporta quello reale).
Le rotte gratuite passano da fornitori terzi e senza promessa di zero conservazione dei dati: per questo `real_data_allowed` resta falso e non si usa per contenuti privati delle lezioni.
Groq è bloccato dalla rete aziendale e non viene aggirato; OVH resta disabilitato; ElectronHub non ha dato una rotta verificata.

`blazeapi.BlazeGuard` impone a ogni richiesta che il modello sia gratuito, e nel dubbio blocca (modello `free_tier: "account"`). Si fonda sull'elenco pubblico `GET /paid/v1/models` (campi `is_free`, `price_in_per_m`,
`price_out_per_m`, `min_charge_usd`, `request_cost`, `price_per_req_usd`, `min_plan`, `free_until`, `available`, `available_for_account`, `status`, `unavailable_reason`) e su `GET /usage`. Codici del verdetto:
- `no_key` / `unverified` / `stale`: nessuna chiave, nessuna verifica o elenco più vecchio di 6 verifiche (600 s ciascuna) → nessuna richiesta;
- `not_listed` / `not_free` / `paid_plan`: il modello non compare, non è marcato gratuito, ha un prezzo diverso da zero, richiede un piano diverso da quello gratuito o `free_until` è scaduto → nessuna richiesta;
- `not_available` / `provider_down`: non disponibile per l'account, oppure `status` fermo o `unavailable_reason` presente → nessuna richiesta, riletto ogni 120 s (al 2026-12-04 la rotta Qwen risulta `degraded` / `provider_currently_down` nell'elenco pubblico di BlazeAPI);
- `billed_to_balance`: un'intestazione `x-blaze-billing` / `x-blaze-plan` indica addebito fuori dall'allowance → blocco persistente finché l'utente non lancia «Check account»;
- `daily_exhausted` / `tokens_low`: 429 di giornata (`QuotaExhausted`, fino al rinnovo) oppure token del giorno al 90% del tetto (rapporto usati/limite riportato dal provider, altrimenti conteggio locale su 200.000) → nessuna richiesta;
- `rpm`: almeno 8 richieste negli ultimi 60 s (limite gratuito 10 al minuto) → attesa.
Piano e saldo sono mostrati ma non bloccano da soli: con prezzo zero una richiesta non può spendere il saldo, e la guardia controlla il prezzo e l'avviso di addebito a ogni richiesta. Il formato di `/usage` e delle intestazioni `x-blaze-*`
non è documentato: l'analisi è tollerante e **non è stata confermata con una chiave vera**. Lo stato dell'account è in `prefs.json` (chiave `blazeapi_state`): nessuna nuova migrazione del database.
L'unità del provider sono i **token**, mai sommati a Neurons o crediti. «Check account» (`POST /providers/blazeapi/verify`) legge solo; «Test access» invia UNA richiesta minima (al più 64 token) e solo se la guardia la ammette.

**Chiavi.** Ogni credenziale di provider si inserisce dall'app (Impostazioni → Providers AI → Chiavi API → «Add key») e finisce solo in Windows Credential Manager (`secrets_store.py`): non è scritta in file né in log, non si rilegge mai
(l'API riporta solo «stored» sì/no) ed è sempre oscurata nei messaggi (`redact`). Un test di invariante verifica che ogni credenziale reale dei provider abbia un nome noto, un controllo di formato e una voce tra quelle che l'API espone alla schermata delle chiavi.

**DeepSeek V4 Pro** è un provider a sé (`router9`, API compatibile OpenAI, `https://api.router9.com/v1`, modello `deepseek/deepseek-v4-pro`, chiave `sk-r9k-…` in Windows Credential Manager).
`GET /v1/models` è pubblico e lo elenca (solo testo, contesto 1.048.576), ma non prova che il piano Free dell'utente possa chiamarlo (HTTP 403 `model_requires_upgrade` sui piani senza accesso).
Il modello ha `free_tier: "account"`: gratis solo con un account Free, e questo è controllato a ogni richiesta da `router9.Router9Guard`, che è a prova di errore (nel dubbio blocca):
- nessuna chiave, account non verificato o verifica scaduta → nessuna richiesta;
- piano diverso da FREE, o saldo prepagato > 0 (l'eccedenza spenderebbe quel saldo) → nessuna richiesta;
- crediti sotto il 10% dell'allowance (minimo 200) → nessuna richiesta; i crediti sono condivisi con Studio e con ogni altra chiave, quindi si legge il valore del provider (`GET /v1/billing/credits` e intestazioni `X-Credits-*`), non un conteggio locale;
- finestra di 4 ore (5 richieste sul piano Free): al massimo l'80%, con `X-RateLimit-*-4h` quando presenti e un contatore locale altrimenti;
- accesso al modello non ancora confermato → nessuna richiesta di lavoro; la conferma si ottiene solo con l'azione esplicita "Test access" in Settings (UNA richiesta minima, 1 delle 5 gratuite).
Gli errori sono classificati: 401 → chiave rifiutata; 403 `model_requires_upgrade` → classe `plan_required` (pausa 24 h del solo modello, mai marcata come chiave rifiutata); 404 → modello non trovato;
429 della finestra di 4 ore → `quota_scope="window"` con `Retry-After`; 429 dei crediti mensili → `QuotaExhausted` fino alla data di rinnovo; 503 → il normale backoff. Nessun tentativo viene ripetuto all'infinito (tetto per task già esistente).
L'app non compra crediti, non fa upgrade e non passa a un modello a pagamento. Lo stato dell'account è in `prefs.json` (chiave `router9_state`): nessuna nuova migrazione del database.
Cruscotto: il pannello Router9 mostra piano, crediti rimanenti e rinnovo, finestra di 4 ore, saldo prepagato, accesso per modello e l'avviso dell'allowance condivisa; le unità (crediti, Neurons, token) non si sommano mai.

## Profili dell'utente (2026-12-04)

Ogni utente può farsi i propri profili: un profilo è un'impostazione completa e con un nome, cioè quali agenti sono accesi, quali modelli prova ciascuno e in quale ordine (catena, con tetti), e come lavora l'orchestratore. Si creano, si salvano, si rinominano, si cancellano e si cambiano da Settings → Models and agents; in Settings → AI providers la scheda "Your AI profile" mostra il profilo in uso e porta lì con "Manage profiles". I provider (chiavi, interruttori, protezione di fatturazione) sono condivisi da tutti i profili: un profilo sceglie fra i modelli, non cambia le regole di gratuità.

**Cosa non cambia.** I profili pronti (`best`, `recommended`, `cloudflare_only` in `config/app_providers.json`) non si modificano mai: si parte da uno di essi, si cambia, e si salva con un nome. Audio e Writing sono obbligatori: se ne può cambiare il modello ma non spegnerli, perché senza di loro non nascono gli appunti. Orchestrator, Context Manager e Note Applier sono componenti di sistema sempre accesi. Vision, Quality, Correction, Assistant e Document si possono spegnere (con l'effetto spiegato nell'editor). Ogni modello resta soggetto agli stessi controlli di sempre: solo piano gratuito, nessun cambio nascosto di provider, gate di Gemini, guardie di Router9 e BlazeAPI. Un profilo che nomina un modello non gratuito o non verificato come gratuito, uno sconosciuto, uno che non accetta il tipo di input dell'agente o uno marcato inutilizzabile è rifiutato (400). Un profilo valido ma rischioso (modello non ancora provato per quel compito, spesso non disponibile nel benchmark, con limiti stretti, senza riserva, o senza nessun modello eseguibile in questo momento) è accettato solo dopo un avviso esplicito: risposta 409 finché l'utente non conferma con `acknowledge`.

**Orchestratore.** L'orchestratore non ha un modello di IA, per scelta: è codice deterministico che crea e ordina i task. "Scegliere l'orchestratore" significa quindi scegliere le sue manopole reali, che sono parte del profilo e che l'orchestratore rilegge a ogni uso (`Orchestrator.opts()` → `Gateway.orchestrator_options()` → `profiles.effective`), per cui un cambio vale senza riavviare:

| Manopola | Intervallo | Predefinito | Effetto |
|---|---|---|---|
| `notes_interval_s` | 120–1800 s | 420 | ogni quanto il Writing Agent aggiorna gli appunti con nuova trascrizione |
| `notes_early_min_s` | 60–600 s | 120 | distanza minima dall'aggiornamento precedente per un aggiornamento anticipato |
| `quality_every_rounds` | 0–10 | 3 | ogni quanti giri di appunti il Quality Agent rivede durante la lezione (0 = solo a fine lezione) |
| `max_corrections` | 0–10 | 5 | correzioni mirate per revisione (0 = i problemi sono segnalati ma non corretti da soli) |
| `workers` | 1–6 | 3 | task eseguiti insieme; i 6 thread partono sempre e quelli oltre il valore restano fermi |
| `context_chars` | 8000–48000 | 24000 | budget di testo che il Writing Agent legge a ogni aggiornamento (più grande = più token per richiesta) |

I predefiniti vengono da `config.Settings`. Un valore lasciato vuoto usa il predefinito; un valore fuori intervallo è rifiutato in salvataggio (400) e, se già memorizzato, ignorato in lettura. Gli avvisi (per esempio aggiornamenti molto frequenti con la quota gratuita del Writing Agent, o correzioni attive con il Quality Agent spento) usano lo stesso meccanismo di conferma dei modelli.

**Archiviazione** (`profiles.py`, nessuna migrazione del database): i profili dell'utente stanno in `prefs.json`. Lo slot storico `custom_routing` è la chiave `"custom"` (resta valido e appare come profilo dell'utente); gli altri stanno in `user_profiles`, con chiave `"user:<8 esadecimali>"`; il profilo attivo è nella preferenza `routing_profile`. Massimo 12 profili, nome di 1–40 caratteri, unico e diverso dai nomi dei profili pronti. Cancellare il profilo in uso riporta a Best Settings; cambiare profilo non cancella mai gli altri.

**API.** `GET /config/agents` elenca profili, valori e manopole. `PUT /config/agents` salva: con `profile` aggiorna quel profilo, con `name` ne crea uno nuovo e lo attiva, senza nessuno dei due scrive lo slot storico `"custom"`. `PATCH /config/profiles/{key}` rinomina, `DELETE /config/profiles/{key}` cancella, `PUT /routing/profile` attiva qualunque chiave (pronta o dell'utente). Errori di validazione 400, avvisi 409 finché non c'è `acknowledge`.

**Interfaccia.** L'editor tiene una bozza (agenti più orchestratore) separata dal profilo salvato; le modifiche non salvate sono segnalate ("Unsaved changes"), si possono scartare, e cambiando "Start from" non vanno perse senza avviso. Salvare mostra la conferma con gli avvisi; cancellare e rinominare hanno la loro finestra di conferma.

## Log in tempo reale (2026-12-05)

La voce "Log" della barra laterale mostra ogni chiamata a un modello e ogni task ancora da fare, aggiornandosi mentre si guarda. Non scrive nulla e non chiama nessun provider: legge righe già registrate, per cui non serve alcuna migrazione. Le due fonti sono `provider_calls` (una riga per ogni tentativo verso un provider, riuscito o fallito; una risposta con contenuto non valido conta come fallita, `error_class='invalid_output'`) e `tasks` (i task non conclusi: in coda, in attesa di quota o di un provider, in nuovo tentativo, in esecuzione, falliti, annullati). Un task concluso non compare, perché le sue chiamate sono già righe di `provider_calls`.

**Un task che non è partito non ha un modello.** Lo sceglie il router nel momento in cui il task gira, quindi la schermata mostra per quei task l'agente, lo stato, il motivo dell'attesa e il tempo al prossimo tentativo, e dice "model chosen when it runs": non indica mai un modello presunto. Nella vista per modello stanno in un gruppo a parte ("No model yet").

**Che cosa si può fare:**
- vedere in cima il Pulse, quattro contatori (chiamate, percentuale riuscite, fallite, da fare) sopra una striscia di 48 colonne con le chiamate riuscite e fallite nel tempo; i contatori sono anche filtri;
- filtrare per stato (tutto, riuscite, fallite, da fare), per intervallo (1 ora, 24 ore, 7 giorni, sempre) e per modello dal pannello a sinistra, che per ogni modello mostra chiamate, quota di riuscite, fallite, durata media e token;
- cercare: ogni parola deve comparire in modello (anche il nome mostrato, come "Gemma 4 31B"), provider, agente, fase, testo dell'errore, codice HTTP, titolo della lezione o stato; `%` e `_` sono caratteri normali; il tasto `/` porta nel campo, `Esc` lo svuota;
- scegliere fra "Timeline" (tutto in ordine di tempo, con i giorni separati) e "By model" (un gruppo per modello con le ultime 5 chiamate e il rimando alla timeline completa);
- aprire una riga per vedere tutti i campi, l'errore completo (selezionabile) e copiare i dettagli;
- mettere in pausa l'aggiornamento: in pausa non parte nessuna richiesta.

**Raggruppamento degli stati.** `ok` sono le chiamate riuscite; `failed` le chiamate fallite più i task falliti; `todo` i task in coda, in attesa o in esecuzione; i task annullati compaiono solo in "tutto". Un task aperto è sempre mostrato, qualunque sia l'intervallo; l'intervallo limita solo ciò che è già finito.

**API.** `GET /logs?q=&status=&range=&model=&agent=&sid=&limit=&per_model=`. `status` in `all|ok|failed|todo`, `range` in `1h|24h|7d|all` (altrimenti 400), `limit` da 1 a 1000, `per_model` da 1 a 50 per avere le ultime N chiamate di ogni modello invece delle ultime `limit` in assoluto (serve alla vista per modello, perché un modello poco usato di recente non resti vuoto solo perché altri riempiono il limite). La risposta contiene contatori per stato (che seguono i filtri tranne lo stato), la coda, i riquadri per modello (che ignorano il filtro del modello, così si può cambiare scelta), il Pulse, le righe, `latest_call_id` e `has_more`. Gli errori sono già ripuliti dalle chiavi alla scrittura e lo sono di nuovo in uscita, con un tetto di 400 caratteri.

**Tempo reale.** L'interfaccia interroga `GET /logs` ogni 2 secondi mentre la schermata è aperta, non lo fa quando la finestra è nascosta, scarta le risposte che appartengono a filtri precedenti, e evidenzia per un attimo le righe nuove o che hanno cambiato stato. Non c'è un canale push: per un'app locale con una sola persona il polling è più semplice e robusto, e costa poche query su SQLite.

Codice: `logs.py`, endpoint in `api.py`, interfaccia in `screens/LogScreen.tsx` e `styles/log.css`.

## Test
`tests/test_logs.py` (11 casi, provider FINTI; le righe sono scritte a mano in `provider_calls` e `tasks`, quindi si prova la lettura e non i provider): schermata vuota, chiamate riuscite e fallite in ordine e filtro per stato, pannello per modello con quota di riuscite, token e ultimo errore, ricerca con tutte le parole (errore, codice HTTP, titolo della lezione, nome mostrato, maiuscole) e contatori che seguono la ricerca, `%` e `_` come caratteri normali, intervalli con task aperto sempre visibile, task da fare con stato, attesa e nessun modello inventato, unione di chiamate e task in ordine di tempo con limite, vista per modello, Pulse, errori lunghi e chiamate di prova segnalate. L'interfaccia non ha test automatici: è stata guardata a mano in un browser su un backend di prova con righe inventate.

`tests/test_profiles.py` (23 casi, provider FINTI): due profili con agenti e modelli propri e cambio che non cancella mai l'altro; profili che sopravvivono a un riavvio; cancellazione del profilo in uso con ricaduta sul predefinito e cancellazione di un altro profilo senza effetti sul profilo in uso; aggiornamento che mantiene nome e data di creazione, con lo slot storico `"custom"` ancora valido; nomi validati e unici, limite di 12, rinomina; profilo sconosciuto non attivabile; manopole fuori intervallo o di tipo sbagliato rifiutate; manopole salvate con il profilo e subito attive; avvisi che spiegano le conseguenze; valore modificato a mano fuori intervallo che non arriva mai all'orchestratore; intervallo degli appunti del profilo attivo che decide quando si chiede un aggiornamento; worker oltre il numero del profilo che restano fermi; descrizione dell'orchestratore come codice senza modello.

`tests/test_multiagent.py` più i test esistenti, tutti con provider FINTI:
- contratti, router (mai modelli non testati, falliti, a pagamento o con modalità sbagliata), cambio di modello visibile;
- limiti RPM e RPD, backoff con jitter, annullamento e tracciamento;
- passaggi sequenziali tracciabili, worker paralleli con limiti di concorrenza;
- quota esaurita con registrazione intatta, modifica dell'utente durante la scrittura;
- contesto limitato su 3 ore;
- revisione → correzione → Note Applier, nessuna correzione sui blocchi dell'utente;
- revisione finale non disponibile ma lezione completata, Document Agent con riferimenti.

`tests/test_safety.py` (consolidamento, 38 test, rete chiusa da `conftest.py`): gate Gemini, registro e soglie dei Neurons, prenotazioni concorrenti, classificazione dei fallimenti, credenziale rifiutata, protezione dalle scritture obsolete, stati dei task, lezione non completata con lavoro obbligatorio in coda, migrazioni con backup, audit in sola lettura, credenziali divise e senza fughe, script reali che rifiutano di partire senza `UA_ALLOW_LIVE_AI=1`.

Fase 2 (tutti con provider FINTI, rete chiusa): `tests/test_richnotes.py` (appunti ricchi, validazione, grafici, diagrammi, esportazione),
`tests/test_orchestration2.py` (contratti, contesto limitato con formule e dubbi, aggiornamento anticipato, indicatori di stato),
`tests/test_photos.py` (parcheggio, rimozione/sostituzione, invio, quota, riprova, endpoint).

Correzione del 2026-12-04 (provider FINTI): `tests/test_quality_context.py` (dimensione della richiesta limitata, blocchi invariati non rivisti,
ripresa dopo output non valido, tetto di richieste, citazioni) e `tests/test_retry_health.py` (classificazione, 503, riserva senza GPT-OSS, backoff con jitter,
interruttore, tetto per task, catene di default, validazione di compatibilità, indipendenza degli agenti, dashboard con fallimenti e statistiche per agente).

Espansione provider (2026-12-04, provider FINTI su un server HTTP locale): `tests/test_provider_expansion.py` (guardia Router9: piano, saldo prepagato, crediti, finestra, chiave cambiata;
errori 401/403/404/429/503; verifica senza completamento; test di accesso esplicito; Qwen via BlazeAPI nel catalogo e nell'adattatore; opzioni e avvisi della configurazione agenti; cruscotto; endpoint) e
`tests/test_blazeapi.py` (BlazeGuard: elenco pubblico, prezzo, piano, disponibilità, rotta ferma, token del giorno, 429 di giornata, richieste al minuto, avviso di addebito, chiave cambiata o rifiutata, endpoint di verifica e test di accesso,
credenziali di ogni provider). Questi test NON dimostrano che Router9 o BlazeAPI rispondano: la prova reale richiede la chiave dell'utente (vedi `reports/PROVIDER_EXPANSION_REPORT.md`).

Le prove con provider reali sono a parte: `app/backend/live/` (richiedono `UA_ALLOW_LIVE_AI=1`) e `reports/BENCHMARK_PROVIDER.md`.

## Limiti noti
- La trascrizione in streaming (Live API) non è integrata nell'app: vedi il report per il motivo.
- PDF scansionati, cioè senza testo, non vengono ancora passati al modello di visione pagina per pagina.
- La revisione durante la lezione guarda solo gli ultimi 4 blocchi; quella finale tutti.
- Il prompt di scrittura dell'app ora chiede anche fonti e termini. Il benchmark v2 ha usato la versione precedente, identica nelle regole.
