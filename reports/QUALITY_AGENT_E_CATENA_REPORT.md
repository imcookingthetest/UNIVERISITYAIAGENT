# Correzione: audit del Quality Agent e riconfigurazione della catena degli agenti (2026-12-04)

Questo report segue i dodici punti richiesti. Ogni risultato è marcato come **Mock** (adapter finti, rete chiusa), **Locale** (codice ed
endpoint locali, database di prova) o **Reale** (chiamata vera a un provider). Non si dichiara "funziona" per nulla che non sia stato
provato nel modo indicato.

**Limite di partenza dell'audit.** Il database reale dell'app non era leggibile dalla sessione di lavoro (la cartella dati dell'app
installata è virtualizzata): la base di partenza dei numeri viene dai valori misurati dalla dashboard che hai riportato (5.243–8.115 token
in ingresso per richiesta, 4 richieste riuscite, 4 errori HTTP 503, circa 29.582 token misurati) e dall'analisi del codice. Per misurare la
base di partenza anche sui dati veri è stato aggiunto uno strumento di sola lettura: `app\backend\tools\export_provider_calls.py`
(sezione 12).

## 1. Problemi del Quality Agent individuati

Cause trovate nel codice (non solo "Gemini era occupato"):

1. **Contesto enorme e sempre uguale.** Ogni revisione inviava fino a 20.000 caratteri di appunti più 20.000 di trascrizione (testa e coda
   della lezione intera). La parte centrale della lezione non arrivava mai al modello, quindi la revisione era insieme costosa e cieca.
   Questo spiega i 5.243–8.115 token in ingresso per richiesta.
2. **Nessuna revisione incrementale.** I blocchi non cambiati venivano rivisti a ogni passata e i problemi aperti venivano ricalcolati da zero.
3. **La correzione usava la stessa trascrizione troncata**, quindi poteva "correggere" un blocco senza vedere il passaggio a cui si riferiva.
4. **Ritentativi non limitati e non distinti per causa.** Il contatore e la pausa del modello si azzeravano a ogni successo; 400/404 contavano
   contro il provider; un JSON non valido contava come chiamata riuscita; nessun jitter; nessun tetto di fallimenti per task. Da qui "più
   tentativi sullo stesso task".
5. **I giri di scrittura del task di chiusura ignoravano la catena di Writing** e passavano dalle catene per stadio (cioè da GPT-OSS).

Sul 503: il messaggio reale di Google (verificato oggi, vedi punto 3) è `"This model is currently experiencing high demand… status UNAVAILABLE"`.
È indisponibilità temporanea del provider, non quota e non un errore della richiesta.

## 2. Ottimizzazioni esatte di contesto e token (`quality.py`, `agents.py`)

- **Contesto di lezione compatto**: al massimo 2.600 caratteri (argomento, riassunto, termini), persistente.
- **Solo il blocco da verificare**, in lotti da massimo 4 blocchi e 5.000 caratteri (un blocco lungo sta da solo).
- **Estratti di trascrizione pertinenti**: scelti dagli istanti citati dal blocco (`sources`, `elements`) e dalle parole rare in comune
  (peso IDF), entro un tetto per richiesta; la trascrizione intera viene inviata solo se sta sotto i 6.000 caratteri. La parte centrale
  della lezione ora arriva davvero al modello.
- **Elenco di ciò che è già stato segnalato**, per non ripetere le stesse osservazioni.
- **Revisione incrementale**: tabella `quality_reviews` con l'hash del contenuto di ogni blocco; un blocco invariato non viene rivisto di
  nuovo. Commit dopo ogni lotto: un nuovo tentativo riparte da dove si era fermato.
- **Passo di completezza separato**: guarda solo i tratti di trascrizione con meno del 30% di vocabolario in comune con gli appunti
  (al massimo 3 per passata, solo alla chiusura e quando non restano blocchi).
- **Rigore accademico mantenuto**: un'incoerenza senza citazione verificabile (almeno l'80% delle parole presente negli estratti inviati)
  diventa `uncertain`, non correggibile in automatico. La correzione usa gli stessi estratti pertinenti, non la testa e la coda.
- **Tetto di 12 richieste per task**, poi un task di continuazione (nessuna crescita illimitata).

### Misure (Mock, lezione sintetica di 1 ora, token = caratteri/3,6, **stima**)

| Grandezza | Prima | Dopo |
|---|---|---|
| Caratteri per richiesta | fino a ~40.000 (20.000 appunti + 20.000 trascrizione) | media 7.814, massimo 7.830 (lezione di 69.201 caratteri, 20 blocchi) |
| Token in ingresso per richiesta | **5.243–8.115 misurati** (tuo test reale) | ~2.170 stimati (massimo ~2.175) |
| Richieste per una passata completa | non limitate (ripetute a ogni revisione) | 5, poi 0 se nulla cambia |
| Dopo la modifica di 1 blocco | rivede tutto | 1 richiesta da 3.045 caratteri |
| Dimensione richiesta al crescere della lezione | cresce fino al tetto di 40.000 caratteri | limitata (<16.000 caratteri, provato su una lezione sintetica di ~5 ore) |

Calibrazione reale: una richiesta di Quality da 2.233 caratteri è costata 559–560 token in ingresso misurati su Cloudflare (circa 4 caratteri per token),
coerente con la stima. Le stime del "dopo" non sono misure del provider: i token reali dipendono dal tokenizer del modello.
Il confronto "prima" usa i tuoi numeri misurati; il confronto completo (successo, latenza, 503, riserve) sul database vero si ottiene con
lo strumento del punto 12.

## 3. Indagine sull'HTTP 503 e miglioramenti ai ritentativi

**Classi di errore** (`provider_calls.error_class`): `provider_unavailable` (502/503/UNAVAILABLE), `timeout`, `network`, `rate_limited` (429),
`quota_exhausted` (429 di giornata), `auth` (401/403), `payment_required` (402), `invalid_request` (400/404/413/422), `invalid_output`
(HTTP 200 ma contenuto vuoto, troncato o JSON non valido), `provider_error`.

**Politica** (Mock + Locale, `tests/test_retry_health.py`):
- 503 → pausa del solo modello, 30·2^(n−1) secondi con jitter (massimo 600), senza intaccare gli altri modelli del provider.
- 429 → rispetta `Retry-After`; la quota di giornata è distinta dal limite al minuto.
- Interruttore di circuito per modello: solo `provider_unavailable`, `timeout` e `network` lo contano; almeno 3 errori e almeno il 50% in 20 minuti
  → pausa di 300 s che raddoppia fino a 1.800 s (jitter 0,85–1,15); alla fine passa una sola richiesta di prova.
- Al massimo 2 errori per modello per task; poi si passa alla riserva configurata o il task resta in attesa con la causa visibile.
- Richieste più grandi del limite TPM del modello non vengono inviate.
- Un tentativo fallito è sempre `ok=0` con la sua classe; un output inutilizzabile scoperto dopo la risposta corregge la riga e i token restano contati.
- Nessuna riserva nascosta: ogni passaggio a una riserva è registrato (`fallback_from`) e GPT-OSS non è mai una riserva automatica.

**Prova reale (oggi, dati sintetici).** Google AI Studio ha risposto 503 "high demand" alla stragrande maggioranza delle richieste a
`gemma-4-31b-it`: vedi il punto 11 per i conteggi. Dopo un 503 il modello entra in pausa; la chiamata successiva è andata direttamente alla riserva
**senza altre richieste a Google** (riga con `fallback_from = "gemini:gemma-4-31b-it (temporarily unavailable (503) – retry in 53 s)"`).

**Due difetti reali trovati dalla prova e corretti subito:**
- I token di ragionamento di Google (`thoughtsTokenCount`) non erano nel conteggio dell'uscita: una risposta reale è costata 59 token in ingresso,
  44 di risposta e **346 di ragionamento** (totale 449) ma risultava 44 di uscita. Ora l'uscita registrata è la somma e il TPM viene stimato correttamente.
- Una risposta HTTP 200 con testo vuoto (il ragionamento di Gemma 26B su Cloudflare ha esaurito `max_tokens`) veniva classificata come errore di rete.
  Ora è `invalid_output`, non fa scattare l'interruttore e non conta come quota.

## 4. Modelli integrati

| Modello | Stato |
|---|---|
| **Gemma 4 31B IT** (`gemma-4-31b-it`, Google AI Studio, generateContent diretto) | Integrato. ID verificato con Google ListModels (2026-12-04: generateContent, ingresso 262.144, uscita 32.768). Limiti dichiarati 30 RPM, 16.000 TPM, 14.400 RPD (modificabili). Solo testo finché l'immagine non è verificata. JSON non richiesto come modalità (il prompt chiede solo JSON). Dichiarato "in valutazione" (`trial_models`): mai marcato "passed" senza benchmark. |
| GPT-OSS 120B (Cloudflare) | Resta nel catalogo, selezionabile a mano; non è più il primo modello e non è mai una riserva automatica. |
| Qwen 3.8 27B (BlazeAPI) | Al momento di questo report **non integrato** (nessun endpoint né ID verificabili). **Aggiornamento successivo dello stesso giorno:** integrato solo tramite BlazeAPI (`free/qwen3.8-27b`) con una guardia dedicata, non ancora provato con una chiave reale; vedi `reports/PROVIDER_EXPANSION_REPORT.md`. |
| DeepSeek V4 Flash (BazaarLink) | Presente nel catalogo ma **bloccato**: il livello gratuito non risulta verificato (indicato a pagamento), quindi non è instradabile. |

## 5. Provider integrati

- **Google AI Studio**: chiamate dirette all'endpoint `generativelanguage.googleapis.com`; il cancello di fatturazione resta fail-closed
  (attestazione legata alla chiave, scadenza 30 giorni). Non passa da intermediari.
- **Cloudflare**: invariato (Whisper per l'audio, modelli Workers AI per le riserve), conteggio in Neurons separato.
- **BlazeAPI e BazaarLink**: predisposti come voci separate (credenziale, riga nel dashboard "Other providers"), **disattivati e senza chiamate**,
  con il motivo scritto in interfaccia.
- Ogni provider ha credenziali, endpoint, registro modelli, limiti e conteggio d'uso propri; Neurons e token non si sommano mai.

## 6. Catena di default ("Best Settings")

| Agente | Primo modello | Riserve |
|---|---|---|
| Audio / STT | Cloudflare Whisper Large v3 Turbo | nessuna (Gemini 3.5 Transcribe **non** è una riserva automatica) |
| Writing | Gemma 4 31B IT (Google AI Studio) | Cloudflare Gemma 4 26B |
| Quality | Gemma 4 31B IT (Google AI Studio) | Cloudflare Mistral Small 3.1, poi Gemini 3.5 Flash Lite |
| Correction | Gemma 4 31B IT (Google AI Studio) | Cloudflare Gemma 4 26B |
| Chat | Gemma 4 31B IT (Google AI Studio) | Cloudflare Gemma 4 26B |
| Vision | **invariato**: Gemini 3.5 Flash Lite | Cloudflare Gemma 4 26B |
| Document | locale, deterministico (nessun LLM) | — |
| Orchestrator, Context Manager, Note Applier | obbligatori, non disattivabili | — |

Vision non è passato a Gemma 4 31B perché l'ingresso immagine non è verificato: tre richieste reali con un'immagine sintetica hanno ricevuto 503
(nessuna risposta utile). Finché non c'è una prova, resta il modello già collaudato, così le foto non si rompono.

## 7. Modelli disponibili ma non attivati

GPT-OSS 120B; Gemini 3.5 Transcribe (backup di trascrizione, 25 richieste al giorno e 3 RPM: insufficiente per ~80 chunk da 45 s);
Gemini 3.6 Flash, 3.8 Flash, 4 Hydrogen, 3.1 Flash Lite; Llama 4 Scout; DeepSeek V4 Flash (bloccato); i profili "Previous setup (GPT-OSS first)"
e "Cloudflare only". Tutti selezionabili a mano da Settings, nei limiti delle regole di compatibilità e di gratuità.

## 8. Modifiche alla dashboard e alle impostazioni

- Ogni tentativo è una riga: agente, provider, modello, task, numero del tentativo, esito, stato HTTP, classe d'errore, token in/out/totali,
  Neurons dove esistono, latenza, riserva usata, errore. Se il provider non restituisce i token: "Not reported" (mai inventati; le stime sono etichettate).
- Statistiche per agente: tentativi, riusciti, falliti, 429/503/timeout/output non valido, token, riserve usate, ultima esecuzione e ultimo modello.
- Sezione "Other providers" (BlazeAPI, BazaarLink, altri configurati) con unità e stato separati; Cloudflare in Neurons, Google in richieste e token.
- Impostazioni degli agenti: scelta del primo modello e delle riserve per agente con validazione di compatibilità (un modello solo-audio non va in
  Writing, uno solo-testo non va in Vision, un provider incompatibile non si salva come riserva, nessun modello a pagamento), modalità manuale,
  "BEST DEFAULT SETTINGS" e ripristino dei predefiniti, salvati in modo persistente; ogni agente è indipendente; i componenti obbligatori non compaiono
  come agenti opzionali; un provider bloccato spiega il motivo (per esempio il cancello Gemini chiuso).
- Limiti per modello Google (RPM/TPM/RPD) modificabili e mai globali.

## 9. Migrazioni del database

Tre migrazioni additive, **non ancora applicate al database reale**: partono da sole al primo avvio dell'app, con copia automatica in `backups\`
prima di toccare lo schema (se la copia fallisce, la migrazione non parte).
- **10**: tabella `chat_messages` e `materials.added_at`.
- **11**: `provider_calls.attempt`, `seq`, `http_status`, `usage_source`, `total_tokens`, `retry_after`.
- **12**: tabella `quality_reviews`, `provider_calls.error_class`, `provider_calls.request_chars`.
Le righe storiche restano leggibili (valori `NULL` nelle colonne nuove).

## 10. Esito dei test

Tutti con adapter FINTI o server locali, rete chiusa dal `conftest.py` (**Mock/Locale**: non provano i provider reali).

- **Suite backend completa: 230 test passati, 0 falliti** (`pytest tests`, 8 min 14 s), eseguita dopo tutte le modifiche. Durante il lavoro un test
  era fallito (`test_router_never_uses_gemini_while_closed…`) perché la riserva di Quality di Best ora è Mistral Small 3.1 e non più GPT-OSS:
  il test è stato aggiornato e verifica anche che GPT-OSS non venga chiamato.
- Nuovi: `tests/test_quality_context.py` (richiesta di dimensione limitata su lezioni da ~5 ore, blocchi invariati non rivisti, estratti dalla parte
  centrale, ripresa dopo output non valido, tetto di richieste, citazioni non verificabili → `uncertain`); `tests/test_retry_health.py` (36 test:
  classificazione degli errori, 503 e riserva senza GPT-OSS, backoff con jitter, interruttore di circuito, 400/404 che non lo fanno scattare, tetto per task,
  guardia di dimensione, catene di default, modello in valutazione instradabile solo dove dichiarato, cancello chiuso che blocca Gemma, validazione di
  compatibilità audio/immagine/a pagamento, indipendenza degli agenti, dashboard con fallimenti, altri provider e statistiche per agente); più un test
  per la risposta 200 vuota (`invalid_output`) e uno per i token di ragionamento di Google.
- Controllo dei tipi TypeScript (`tsc --noEmit`): esito 0. Build di produzione Vite: riuscita.
- Non eseguito: test grafici dell'interfaccia dopo l'ultima correzione e test su una lezione vera.

## 11. Chiamate reali eseguite (sintetiche, gratuite)

Dati: una lezione sintetica di 4 segmenti sul calcolo di derivate, in una cartella dati isolata (il database dell'utente non è stato toccato).
Nessuna lezione vera, nessuna chiave stampata. Cancello Gemini reale: aperto e attestato.

| Provider / modello | Richieste | Esito |
|---|---|---|
| Google `gemma-4-31b-it`, sonda diretta di testo | 5 | **1 riuscita** (62,8 s; 59 in, 44 uscita, 346 ragionamento), 4 × HTTP 503 |
| Google `gemma-4-31b-it`, tramite il Gateway (Writing 1, Quality 6, Correction 2: sempre il primo tentativo) | 8 | 8 × HTTP 503 |
| Google `gemma-4-31b-it`, immagine sintetica | 3 | 3 × HTTP 503 (ingresso immagine **non verificato**) |
| Cloudflare Mistral Small 3.1 (riserva di Quality) | 6 | 6 riuscite, 128,6 Neurons |
| Cloudflare Gemma 4 26B (riserva di Writing/Correction) | 3 | 2 riuscite (61,9 Neurons); 1 risposta vuota, `finish_reason=length` (111,4 Neurons spesi senza un risultato) |
| GPT-OSS 120B | **0** | non chiamato |
| Altri modelli Gemini, provider a pagamento | **0** | non chiamati |

Totale: 25 richieste, di cui 16 a Gemma 4 31B IT (1 riuscita, 15 × 503) e circa 302 Neurons Cloudflare (su 10.000 al giorno).

**Provato con provider reale:** il modello `gemma-4-31b-it` esiste ed è raggiungibile con la chiave e il cancello reali; Writing, Quality e Correction
tentano Gemma 4 31B IT per primi (righe `agent` = writing/quality/correction, `provider` = gemini, `model` = gemma-4-31b-it); dopo un 503 la riserva
configurata prende il lavoro e un secondo agente non invia altre richieste a Google durante la pausa; nessuna chiamata a GPT-OSS; le statistiche per
agente della dashboard si calcolano dalle righe reali; la risposta riuscita contiene il JSON atteso (l'errore "tre x" invece di "due x" è stato trovato).

**Non provato con provider reale:** un completamento riuscito di Gemma 4 31B IT *attraverso il Gateway* per Writing, Quality e Correction (0 su 8: tutti 503);
l'ingresso immagine; il comportamento di Writing con Gemma 4 31B su una lezione vera.

## 12. Limiti rimasti

1. **Disponibilità di Gemma 4 31B IT.** Oggi 1 richiesta riuscita su 16 (nel benchmark precedente 1 su 10). Come primo modello, la maggior parte
   delle richieste passerà per una pausa da 503 e poi per la riserva. Quando riesce, è lento (63 s per una risposta breve, per i 346 token di ragionamento):
   sui lotti di appunti reali conviene aspettarsi decine di secondi per richiesta.
2. **La riserva di Writing è fragile.** Cloudflare Gemma 4 26B, nel benchmark già "lento nella scrittura per il lungo ragionamento", ha consumato tutti i 3.000
   token di uscita in ragionamento su un giro di scrittura reale e non ha prodotto nulla (111 Neurons persi). Con Gemma 4 31B spesso in 503, il Writing può
   restare senza modello utilizzabile finché Google non si stabilizza. Non è stato inserito GPT-OSS come riserva perché la regola è di non usarlo
   in automatico: se vuoi una riserva affidabile per la scrittura, la scelta è tua e si fa da Settings (una riga per agente).
3. **Vision invariato**; Gemma 4 31B IT non ha l'ingresso immagine verificato.
4. **Qwen 3.8 27B (BlazeAPI) non integrato al momento di questo report** (poi integrato, vedi `reports/PROVIDER_EXPANSION_REPORT.md`); **DeepSeek V4 Flash (BazaarLink) bloccato** (livello gratuito non verificato).
5. **Limite di 16.000 TPM** di Gemma 4 31B: le richieste restano piccole di proposito; i lotti grandi vengono spezzati.
6. **Base di partenza sul database reale non vista da me**: confronta con `tools\export_provider_calls.py` (vedi sotto). I valori "prima" del punto 2
   sono quelli che hai misurato; i valori "dopo" sono stime su dati sintetici con provider finto, non misure di provider reale.
7. **Interfaccia**: controllo dei tipi e build di produzione riusciti; le schermate delle impostazioni non sono state riguardate a occhio dopo
   quest'ultima correzione.
8. **Migrazioni 10, 11 e 12** da applicare con l'avvio dell'app (automatiche, con backup).

### Misurare la base di partenza sul database vero (sola lettura)

```powershell
cd "C:\Users\lorenzo\Desktop\uni lorenzo\UNIVERSITYAI\app\backend"
..\..\.venv\Scripts\python.exe tools\export_provider_calls.py
```

Scrive `reports\provider_calls_export.json` e `.md` (aggregati per agente, provider e modello: tentativi, riusciti, 503, token medi, latenza, tentativi per
task); apre il database in sola lettura e non esporta contenuti di lezione né chiavi. Se non trova il database, passa il percorso come primo argomento.

## File modificati

Backend (`app\backend\universityagent\`): `quality.py` (nuovo), `agents.py`, `gateway.py`, `providers\base.py`, `providers\http.py`, `db.py` (migrazione 12),
`orchestrator.py`, `registry.py`, `agentcfg.py`, `usage.py`, `chat.py`, `secrets_store.py`, `api.py`. Strumento: `app\backend\tools\export_provider_calls.py` (nuovo).
Configurazione: `config\app_providers.json` (Gemma 4 31B IT, provider BlazeAPI e BazaarLink, profilo Best con catene per agente e `trial_models`).
Interfaccia (`app\desktop\src\`): `types.ts`, `screens\AgentsConfig.tsx`, `screens\UsageDashboard.tsx`, `screens\Settings.tsx`.
Test: `tests\test_quality_context.py` e `tests\test_retry_health.py` (nuovi); modificati `test_materials_vision_quality.py`, `test_multiagent.py`,
`test_phase5.py`, `test_safety.py`, `test_http_adapters.py`.
Documentazione: `docs\ARCHITETTURA_MULTIAGENTE.md`, `docs\DATABASE.md`, questo report.
