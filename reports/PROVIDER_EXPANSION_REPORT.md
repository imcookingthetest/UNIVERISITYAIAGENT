# University Agent: espansione provider (Qwen 3.8 27B via BlazeAPI e DeepSeek V4 Pro via Router9)

Data: 2026-12-04. Questo report distingue sempre cinque stati: **integrato nel codice**, **provato con provider finti (mock)**, **provato con il provider reale**, **bloccato dal provider o dall'account**, **bloccato dalla rete**, e ciò che **non è implementato**. Una prova con provider finti non dimostra mai che un provider reale funzioni.

Aggiornamento dello stesso giorno, su tua richiesta: Qwen 3.8 27B **non passa più da Cloudflare** ma solo da **BlazeAPI**. La rotta Cloudflare era stata integrata e provata con richieste reali (vedi punto 7); è stata rimossa dal catalogo e da ogni catena di agenti.

## Dove si inserisce la chiave di BlazeAPI (e di ogni altro provider)

Nell'app: **Settings → AI providers → «API keys and status» → riga «BlazeAPI» → «Add key»**, incolla la chiave (inizia con `blaze-`) e premi «Store key». La chiave va solo in **Windows Credential Manager**: non è scritta in file, in log o nel database, non viene mai riletta né mostrata (l'interfaccia sa solo «salvata» sì o no) ed è oscurata in ogni messaggio. Lo stesso vale per Cloudflare, Google AI Studio, Router9 e BazaarLink: tutte si inseriscono da quella schermata, «Replace» la sostituisce e «Remove» la cancella; un test automatico verifica che ogni credenziale dei provider reali abbia un nome noto, un controllo di formato e una voce nella schermata. Subito sotto il campo la schermata mostra un suggerimento per provider.

Per BlazeAPI conviene creare nella dashboard di BlazeAPI una **chiave dedicata** limitata ai modelli `free/*`, con limite di spesa 0 e 10 richieste al minuto: così, anche in caso di errore dell'app, la chiave non può spendere nulla. Non caricare mai un saldo.

## Sintesi

| Voce | Integrato nel codice | Provato con mock | Provato con provider reale | Stato |
|---|---|---|---|---|
| Qwen 3.8 27B via BlazeAPI (`free/qwen3.8-27b`) | sì | sì | **no** | **bloccato dall'account e dal provider**: nessuna chiave BlazeAPI salvata, e al 2026-12-04 l'elenco pubblico di BlazeAPI dà la rotta `degraded` / `provider_currently_down` (0 percorsi) |
| Qwen 3.8 27B via Cloudflare Workers AI | rimossa su tua richiesta | sì (prima della rimozione) | sì: 16 richieste reali, poi rimossa | non più selezionabile |
| DeepSeek V4 Pro via Router9 | sì | sì | **no** | **bloccato dall'account**: nessuna chiave Router9 salvata; accesso al piano Free non verificato |
| Profilo Best: GPT-OSS primario, Gemma 4 31B IT prima riserva | sì | sì | già provati in precedenza | attivo |
| Cruscotto con crediti Router9 e token BlazeAPI | sì | sì | no | attivo |
| Qwen su Groq | no | no | no | **bloccato dalla rete** (la rete Tenaris blocca `groq.com`; non aggirato) |
| Qwen su OVH, ElectronHub | no | no | no | OVH resta disabilitato; ElectronHub: nessuna rotta verificata, non integrato |

## 1. Perché Qwen e DeepSeek non erano stati integrati prima

Per Qwen 3.8 27B il catalogo di partenza elencava più rotte, ma nessuna era verificata: mancavano l'identificatore esatto del modello per rotta, i limiti gratuiti reali e la conferma che il modello fosse quello ufficiale e non una variante riaddestrata. Aggiungere un nome al frontend senza queste verifiche avrebbe creato una scelta che poteva fallire o consumare quota a pagamento. Per DeepSeek V4 Pro non esisteva alcun provider Router9 nell'app (indirizzo base, autenticazione, modello e condizioni del piano Free non erano verificati), e l'allowance gratuita di Router9 è condivisa con Studio e con ogni altra chiave, quindi un conteggio solo locale non poteva garantire l'assenza di addebiti.

## 2. Rotte Qwen scoperte

- **BlazeAPI**: `free/qwen3.8-27b`, base `https://api.blazeapi.org/paid/v1`, 200.000 token al giorno condivisi, limiti di richieste non pubblicati nella scheda (il FAQ dichiara 10 al minuto per il piano gratuito), verifica dell'email, contesto 128.000, uscita massima 16.000; strumenti, visione e streaming non verificati; saldo e piani a pagamento fuori dall'allowance. Nella prima versione di questo report BlazeAPI non risultava nelle directory pubbliche: la scheda che hai fornito ha dato l'identificatore e le condizioni.
- **Cloudflare Workers AI**: `@cf/qwen/qwen3.8-27b`. Era nel catalogo reale dell'account ed è stata provata con 16 richieste reali. Rimossa su tua richiesta.
- **ElectronHub** (`qwen3.8-27b-arliai`, variante di terzi): nessun endpoint o ID verificabile, quindi nessuna chiamata. La variante `arliai` non sarebbe comunque stata assunta identica al modello ufficiale.
- **Groq**: compare come rotta nel catalogo, ma `groq.com` è bloccato dalla rete aziendale. Non è stato tentato nulla per aggirare il blocco.
- **OVH**: già disabilitato per quota gratuita esaurita su questa rete; non riattivato senza una nuova verifica.

## 3. Rotta Qwen implementata

**BlazeAPI**, provider a sé (`blazeapi`, API compatibile OpenAI con autenticazione Bearer), modello `free/qwen3.8-27b`, solo testo, contesto 128.000, uscita massima 16.000, `limits.rpm` 10, adattatore `openai_chat` senza parametri extra. Assegnato a Writing, Quality, Correction e Assistant; non alla visione (non verificata) né all'audio. Nel catalogo resta `untested` e `free_tier: "account"` (gratuito solo finché BlazeAPI lo dichiara tale, controllato a ogni richiesta, vedi punto 6); non compare in nessuna catena di default. Le rotte gratuite di BlazeAPI passano da **fornitori terzi** e senza promessa di zero conservazione dei dati: `real_data_allowed` resta falso e la schermata lo dice, quindi non va usata per contenuti privati delle lezioni.

## 4. DeepSeek V4 Pro: disponibilità su Router9 Free

**Non verificata.** `GET https://api.router9.com/v1/models` è pubblico (non richiede chiave) e lo elenca, ma un elenco pubblico non prova che il piano Free dell'utente possa chiamarlo: sui piani senza accesso Router9 risponde HTTP 403 `model_requires_upgrade`. Nessuna chiave Router9 è salvata nell'app, quindi l'accesso reale, le intestazioni di quota e le risposte di una richiesta non sono stati osservati. Stato: **bloccato dall'account**.

## 5. Identificatore esatto restituito da `GET /v1/models`

Router9: `deepseek/deepseek-v4-pro`: testo → testo, contesto 1.048.576 token, senza indicazione di gratuità nel catalogo pubblico. L'app lo registra come solo testo (nessuna visione), senza modalità JSON garantita.
BlazeAPI: `free/qwen3.8-27b`, come dichiarato dalla scheda; l'elenco pubblico `GET /paid/v1/models` lo riporta con stato `degraded` e `provider_currently_down` al 2026-12-04. Il suo formato esatto con una chiave non è stato osservato.

## 6. Quota e limiti dei provider (dalla documentazione letta il 2026-12-04, non osservati su un account)

### Router9
Piano Free: 10.000 crediti per periodo (1 credito = $0,0001), 5 richieste ogni 4 ore, allowance condivisa fra Studio e tutte le chiavi, rinnovo all'anniversario dell'iscrizione, nessun riporto. L'eccedenza spende il **saldo prepagato**: l'unica configurazione che non può addebitare nulla è quindi piano FREE con saldo prepagato 0. L'app lo impone a ogni richiesta con `Router9Guard` (`router9.py`), che nel dubbio blocca:

- nessuna chiave, account non verificato o verifica scaduta → nessuna richiesta;
- piano diverso da FREE o saldo prepagato maggiore di 0 → nessuna richiesta;
- crediti sotto il 10% dell'allowance (minimo 200) → nessuna richiesta; i crediti si leggono da Router9 (`GET /v1/billing/credits` e intestazioni `X-Credits-*`), non da un conteggio locale, perché l'allowance è condivisa;
- finestra di 4 ore: al massimo l'80% del limite, con `X-RateLimit-*-4h` quando presenti e un contatore locale altrimenti;
- accesso al modello non ancora confermato → nessuna richiesta di lavoro; si conferma solo con l'azione esplicita «Test access» in Settings (una richiesta minima, 1 delle 5 gratuite).

Errori gestiti senza ripetizioni infinite: 401 (chiave rifiutata, mai ritentata), 403 `model_requires_upgrade` (classe `plan_required`, pausa di 24 ore del solo modello, mai trattata come chiave rifiutata), 404 (modello non trovato), 429 di finestra a 4 ore (`quota_scope="window"`, rispetta `Retry-After`), 429 di crediti mensili (fino alla data di rinnovo), 503 (backoff e interruttore di circuito già esistenti). L'app non compra crediti, non fa upgrade e non passa a un modello a pagamento. Limite residuo: l'app non può vedere né cambiare i controlli di spesa lato Router9; la protezione è applicativa e si fonda sullo stato letto dal provider.

### BlazeAPI
Tetto gratuito: 200.000 token al giorno, condivisi da tutte le rotte gratuite e da tutte le chiavi dell'account (il FAQ di BlazeAPI parla di 550.000; l'app usa il valore più basso finché `GET /usage` non riporta quello reale), 10 richieste al minuto. L'app lo impone con `BlazeGuard` (`blazeapi.py`), che nel dubbio blocca e si fonda sull'elenco pubblico `GET /paid/v1/models` (campi `is_free`, `price_in_per_m`, `price_out_per_m`, `min_charge_usd`, `request_cost`, `price_per_req_usd`, `min_plan`, `free_until`, `available`, `available_for_account`, `status`, `unavailable_reason`):

- nessuna chiave, nessuna verifica o elenco più vecchio di 6 verifiche (600 s ciascuna) → nessuna richiesta;
- modello assente dall'elenco, non marcato gratuito, con un qualsiasi prezzo diverso da zero, con piano minimo diverso da quello gratuito o con `free_until` scaduto → nessuna richiesta;
- modello non disponibile per l'account, oppure `status` fermo o `unavailable_reason` presente → nessuna richiesta, con nuova lettura ogni 120 s: oggi è il caso della rotta Qwen;
- un'intestazione `x-blaze-billing` / `x-blaze-plan` che indica addebito fuori dall'allowance → blocco persistente finché l'utente non esegue «Check account»;
- token del giorno al 90% del tetto (rapporto usati/limite riportato dal provider, altrimenti conteggio locale su 200.000) o 429 di giornata (`QuotaExhausted` fino al rinnovo) → nessuna richiesta;
- almeno 8 richieste negli ultimi 60 s (l'app usa l'80% del limite di 10) → attesa.

Piano e saldo sono mostrati ma non bloccano da soli: con un prezzo zero una richiesta non può spendere il saldo, e la guardia controlla prezzo e avviso di addebito a ogni richiesta. «Check account» legge solo l'elenco dei modelli e `usage` (0 token); «Test access» invia UNA richiesta minima (al più 64 token) e solo se la guardia la ammette. L'app non carica saldo, non compra piani e non passa a un modello a pagamento. **Non confermato con una chiave vera:** il formato di `GET /usage` e delle intestazioni `x-blaze-*` non è documentato, quindi l'analisi è tollerante e, se non riconosce il formato, ripiega sul conteggio locale e sul blocco prudente. Limite residuo come per Router9: i controlli di spesa lato BlazeAPI (lista dei modelli consentiti, limite di spesa, richieste al minuto della chiave) può impostarli solo l'utente nella loro dashboard.

## 7. Chiamate reali eseguite

**BlazeAPI: nessuna richiesta reale** (nessuna chiave salvata, e la rotta risulta ferma lato BlazeAPI). Letta solo la parte pubblica: l'elenco dei modelli senza chiave, che non consuma token. `app/backend/live/qwen_routing_live.py` è ora puntato su `blazeapi:free/qwen3.8-27b`: con `--dry-run` mostra catene e stato della guardia senza rete né chiavi; senza `--dry-run` richiede `UA_ALLOW_LIVE_AI=1`, rilegge elenco e `usage` e si ferma senza inviare nulla se la guardia non ammette la rotta; ha un tetto di 30.000 token (15% del giorno) e conta solo i token riportati dal provider.

**Cloudflare (rotta Qwen poi rimossa)**, con dati sintetici e consenso esplicito (`UA_ALLOW_LIVE_AI=1`):

- **7 richieste di sonda dirette** (testo, immagine, strumenti, JSON, streaming, varianti per spegnere il ragionamento): circa 115 Neurons.
- **9 richieste attraverso Gateway, Orchestratore e agenti veri** (risultati in `results/live/qwen_routing/20261204_192133/summary.json`), con un profilo Custom che fissa solo Qwen, senza riserva, su database isolato. Tutte HTTP 200, nessuna chiamata ad altri modelli, 0 righe Router9.

| Agente | Richieste | Token in / out | Latenza | Neurons misurati |
|---|---|---|---|---|
| Writing | 1 | 2.475 / 1.276 | 36,5 s | 472,4 |
| Quality | 3 | 2.227 / 690 | 3,5 – 8,4 s per richiesta | 291,8 |
| Correction | 4 | 2.590 / 322 | 1,7 – 2,7 s per richiesta | 199,6 |
| Assistant (chat) | 1 | 796 / 33 | 2,2 s | 42,2 |
| **Totale** | **9** | | | **1.006,1** |

Valutazione qualitativa (una sola prova sintetica, non un benchmark, e relativa al modello ospitato da Cloudflare, non a BlazeAPI): Writing ha prodotto 3 blocchi coerenti con la lezione; Quality ha segnalato tutte e cinque le categorie di errore inserite apposta; Correction ha corretto la formula e il valore numerico; il blocco modificato dall'utente è rimasto intatto; la chat ha risposto con la formula corretta. Su BlazeAPI la qualità non è stata misurata: il fornitore può servire un'altra variante o quantizzazione.

**Attenzione ai Neurons:** la prova su Cloudflare ha usato circa 1.121 Neurons (115 + 1.006) dell'account reale, circa l'11% dell'allocazione giornaliera gratuita di 10.000, e il database isolato della prova non è quello dell'app. Il registro dell'app non li conosce: per avere il saldo giusto inserisci in Settings → Usage → «Reconcile» il consumo di oggi (giorno UTC) letto sulla dashboard Cloudflare.

**Router9:** nessuna richiesta reale (nessuna chiave). Per verificarlo: salva la chiave in Settings, esegui «Check account (no credits)», poi, se piano FREE e saldo prepagato 0, «Test access (1 request)».

## 8. Modifiche alla configurazione degli agenti

- Profilo **Best**: Writing, Correction, Assistant e Quality partono da GPT-OSS 120B (Cloudflare), con Gemma 4 31B IT (Google AI Studio) come prima riserva, poi Gemma 4 26B (Cloudflare) e, per Quality, Mistral Small 3.1 e Gemini Flash-Lite. Audio e visione invariati. È la scelta che hai chiesto («tieni gemma come riserva, preferisci gpt oss»).
- Qwen 3.8 27B (BlazeAPI) e DeepSeek V4 Pro (Router9) sono selezionabili per Writing, Quality, Correction e Assistant, non per visione né audio, con avvisi espliciti: «non testato per questo compito» e un avviso proprio di ciascun provider (Router9: gratuito solo con un account Free, con piano e saldo letti prima di ogni richiesta; BlazeAPI: gratuito solo finché BlazeAPI lo dichiara a prezzo zero e disponibile, con elenco e consumo letti prima di ogni richiesta). Nessuno dei due compare in una catena di default (test dedicato).
- Le selezioni Custom dell'utente non vengono mai sovrascritte; il profilo Best resta ripristinabile.
- GPT-OSS, Gemma 4 31B IT e Whisper Large v3 Turbo restano nel catalogo; ogni coppia provider/modello è una rotta separata con quota propria.

## 9. Modifiche al cruscotto

Nuovo file `screens/ProviderAccounts.tsx` con i pannelli di Router9 (piano, crediti rimanenti e rinnovo, finestra di 4 ore, saldo prepagato, accesso per modello, motivo del blocco, avviso dell'allowance condivisa) e di BlazeAPI (stato, motivo del blocco, token usati oggi su tetto con la fonte del dato, richieste al minuto, stato di ogni modello secondo BlazeAPI, eventuale avviso di addebito, avviso sui fornitori terzi). Compaiono in Settings, con le azioni «Check account» e «Test access», e nella dashboard di utilizzo. Le unità (crediti Router9, token BlazeAPI, Neurons) non si sommano mai e i token non riportati dal provider sono mostrati come tali, mai inventati. Settings mostra anche per ogni provider un suggerimento sulla chiave e, per BlazeAPI, l'avviso sui dati.

## 10. Migrazioni del database

**Nessuna nuova migrazione.** Lo stato degli account sta in `prefs.json` (`router9_state`, `blazeapi_state`), le chiamate nelle righe `provider_calls` esistenti. Le migrazioni 10, 11 e 12 non sono osservabili sul database reale da questa sessione (la copia visibile non è quella dell'app installata, che il file system MSIX nasconde): partono da sole al primo avvio con backup automatico in `backups\`, e se il backup fallisce la migrazione non parte. Sono provate su database di prova.

## 11. Risultati dei test

- `tests/test_blazeapi.py` (nuovo, 40 test, provider finti su server HTTP locale): elenco pubblico dei modelli e lettura di prezzi, piano e disponibilità; blocco per modello assente, non gratuito, con qualsiasi prezzo diverso da zero, con piano o scadenza non gratuiti, non disponibile o fermo; token del giorno (dal provider e dal conteggio locale), 429 di giornata, richieste al minuto; avviso di addebito persistente fino a «Check account»; chiave cambiata o rifiutata (401); formati di `usage` diversi letti in modo tollerante; endpoint di verifica e test di accesso (che non invia nulla se la guardia blocca); dashboard in token; invariante sulle credenziali di ogni provider reale.
- `tests/test_provider_expansion.py` (25 test): guardia Router9, errori 401/403/404/429/503, verifica senza completamento, test di accesso esplicito, Qwen via BlazeAPI nel catalogo e nell'adattatore (URL base, modello, chiave, solo testo, nessun parametro extra), opzioni e avvisi propri di ciascun provider, cruscotto ed endpoint.
- Suite backend completa (`pytest tests`, provider finti, rete chiusa da `conftest.py`): **296 test superati, 0 falliti**, uscita 0 (7 min 25 s). Dopo quella esecuzione ho cambiato solo il testo dell'avviso di BlazeAPI nella configurazione agenti; i tre file di test coinvolti (`test_blazeapi.py`, `test_provider_expansion.py`, `test_phase5.py`) sono stati rieseguiti: 89 superati, 0 falliti.
- `tsc --noEmit`: nessun errore. Build di produzione Vite: riuscita (entrambi eseguiti anche dopo l'ultima modifica).
- Script `qwen_routing_live.py --dry-run`: eseguito, nessuna rete, nessuna chiave letta, nessuna cartella lasciata in `results/`.
- Questi test usano provider finti: non dimostrano che Router9 o BlazeAPI rispondano (punti 4 e 6).

## 12. Limiti residui

- Qwen via BlazeAPI: chiave assente, rotta ferma lato BlazeAPI al 2026-12-04, formato di `usage` e delle intestazioni `x-blaze-*` non confermato, qualità non misurata (`untested`), nessuna richiesta reale. Finché la guardia non ammette la rotta nessuna richiesta di lavoro parte.
- BlazeAPI usa fornitori terzi senza promessa di zero conservazione dei dati: non è adatta a contenuti privati. Il tetto giornaliero è condiviso con ogni altro uso della stessa chiave o dello stesso account; il FAQ (550.000) e la scheda (200.000) non coincidono e l'app usa il valore più basso.
- DeepSeek V4 Pro su Router9: accesso al piano Free, quota reale, intestazioni e risposte **non verificati** (manca la chiave). Finché non lo sono, nessuna richiesta di lavoro parte.
- La protezione dagli addebiti di Router9 e di BlazeAPI è applicativa; l'app non può controllare i limiti di spesa sul loro lato. Verifica nelle loro dashboard che il saldo sia 0 e, per BlazeAPI, usa una chiave limitata a `free/*` con limite di spesa 0.
- Le allowance di Router9 e di BlazeAPI sono condivise con altri usi: l'app legge il valore dal provider ma può essere in ritardo rispetto a un uso esterno recente.
- Groq: bloccato dalla rete aziendale, non aggirato. OVH: disabilitato. ElectronHub: nessuna rotta verificata.
- I Neurons già spesi su Cloudflare dalla prova Qwen (circa 1.121) non sono nel registro dell'app: riconciliali come indicato al punto 7.
- Migrazioni 10–12 non osservabili sul database reale; provate solo su copie di test.
