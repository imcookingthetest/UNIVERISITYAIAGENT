# Prova reale dei provider, 5 dicembre 2026

Prova eseguita con le chiavi salvate nel Credential Manager (mai stampate), con dati sintetici (la frase «Reply with the single word OK.») e al massimo una richiesta di generazione per modello. Lo script è `app/backend/live/providers_smoke_live.py` (richiede `UA_ALLOW_LIVE_AI=1`); il risultato grezzo è in `results/live/providers_smoke/20261205_124336/summary.json`. Lo script lavora su una cartella dati temporanea: le richieste di prova non compaiono nel registro dei Neurons dell'app in uso.

## Esito per provider

| Provider | Stato | Che cosa è stato provato davvero |
|---|---|---|
| Cloudflare Workers AI | provato con provider reale: funziona | Token attivo, tutti e 5 i modelli presenti nel catalogo dell'account. GPT-OSS 120B ha risposto «OK» in 1,76 s con 74 token in ingresso e 36 in uscita, costo misurato 4,8 Neurons. |
| Google AI Studio | chiave valida, modello non raggiunto | La chiave vede 67 modelli (compresi Gemma 4 31B IT, Gemini 3.5 Flash-Lite e 3.6 Flash). La richiesta a Gemma 4 31B IT ha ricevuto HTTP 503 «high demand» da Google, senza token. Il cancello di fatturazione era aperto. Non è provato che Gemma risponda. |
| Router9 | bloccato dal provider | La chiave è accettata e `GET /v1/models` elenca `deepseek/deepseek-v4-pro`. Ma `GET /v1/billing/credits`, che la documentazione indica per le chiavi API, risponde HTTP 403 «This endpoint is only accessible from the web application» (stessa risposta per `/v1/account`, `/v1/usage`, `/v1/billing`). Senza piano e saldo prepagato la guardia anti-addebito resta chiusa: nessuna richiesta di generazione è partita. |
| BlazeAPI | rotta scomparsa | La chiave funziona e `GET /paid/v1/usage` risponde: piano free, 550.000 token al giorno, 10 richieste al minuto, 0 usati. Ma `free/qwen3.8-27b` non è più nell'elenco pubblico: esiste solo `payg/qwen3.8-27b`, a pagamento e con saldo zero, che l'app non usa mai. La guardia l'ha bloccato (`not_listed`) e non è partito nulla. |
| BazaarLink | bloccato per progetto | Chiave salvata, ma nessun modello è verificato come gratuito: mai chiamato. |

## Che cosa è cambiato nell'app

Il formato di `usage` di BlazeAPI, prima non confermato, è ora noto (`token_limit`, `tokens_used_today`, `tokens_remaining`, `rpm_limit`) e il parser già lo leggeva: il limite reale è 550.000 token al giorno, non 200.000.

Router9 non ha più il messaggio circolare «esegui il controllo dell'account» quando il controllo non può riuscire: la guardia spiega che le chiavi API non possono leggere piano e saldo e chiede di guardare Studio > Billing. La guardia non è stata allentata.

Nella schermata Usage ogni provider ha ora una scheda come Cloudflare e Google (stato calcolato adesso, numeri nella sua unità, tabella per modello, tabella per agente, note di integrazione chiuse in un riquadro): Router9 in crediti, BlazeAPI in token, BazaarLink in richieste. Il filtro delle chiamate recenti ha un pulsante per ogni provider.

Accanto al profilo, nella barra laterale, c'è il riquadro «Quota» con una riga per provider (Neurons, richieste, crediti, token: mai sommati), un clic apre la schermata Usage. A barra chiusa resta l'icona con un puntino del colore dello stato peggiore. Dati da `GET /usage/summary`, senza rete.

## Limiti e consumi della prova

Il primo lancio dello script è caduto dopo la risposta di Cloudflare (errore dello script nel leggere il risultato, corretto), quindi a GPT-OSS sono state inviate due richieste invece di una: circa 10 Neurons in totale, fuori dal registro dell'app. Verso Google è partita una sola richiesta. Verso Router9, BlazeAPI e BazaarLink nessuna richiesta di generazione: solo letture, senza crediti né token.

## Dichiarazione per Router9 (aggiunta lo stesso giorno)

Su richiesta dell'utente, Router9 si può sbloccare con una dichiarazione scritta in Settings > AI providers > Router9 account: «My Router9 plan is Free and my prepaid balance is zero», da dare dopo aver guardato Studio > Billing. La dichiarazione non invia nulla, è legata alla chiave (una chiave nuova la annulla), scade dopo 30 giorni e non sostituisce nessun altro controllo: serve ancora la prova di accesso al modello (una delle 5 richieste gratuite ogni 4 ore), restano i limiti della finestra di 4 ore e dei crediti (intestazioni `X-Credits-*`) e, se un giorno l'endpoint di fatturazione tornasse leggibile, i dati veri del provider hanno sempre la precedenza. Con saldo prepagato zero, finiti i crediti gratuiti Router9 risponde 429 invece di addebitare.

Attenzione: la pagina pubblica dei modelli di Router9 (www.router9.com/models) non segna alcun modello di testo come «Free Tier», e la documentazione dice che da un account Free un modello non incluso risponde 403 `model_requires_upgrade`. DeepSeek V4 Pro (5.100 crediti per milione di token) potrebbe quindi non essere accessibile; lo dirà la prova di accesso, e un 403 non consuma crediti.

## Modelli gratuiti di BlazeAPI (elenco pubblico del 2026-12-05, prezzo 0, piano free)

Dei 240 modelli elencati, 43 sono a prezzo zero (42 di chat, 1 di immagini). Sono tutti serviti da fornitori terzi senza promessa di zero data retention: solo dati sintetici. Stato «healthy» (13 di chat): `free/qwen3-8b`, `free/qwen3.5-4b`, `free/qwen2.5-7b-instruct`, `free/deepseek-r1-0528-qwen3-8b`, `free/glm-4-9b-0414`, `free/glm-z1-9b-0414`, `free/hunyuan-mt-7b`, `free/k-exaone-v2.5` (tutti con contesto 32.768 e uscita 8.192), `free/minimax-m2.5`, `free/minimax-m2.5-highspeed`, `free/minimax-m2.7`, `free/minimax-m2.7-highspeed` (contesto 1.000.000, uscita 16.000), `free/minimax-m3` (128.000, 16.000) e `free/minimax-m3.1-flash` (solo 4.096). Stato «degraded», instabili: tra gli altri `free/mistral-large-4`, `free/kimi-k3.1-pro`, `free/nemotron-3-ultra`, `free/gpt-oss-20b`, `free/glm-5.3-flash`, `free/deepseek-v4.1-flash` e diversi `free/gemini-*`. Fermi: `free/glm-5.3`, `free/qwen3.7-max`, `free/qwen3.8-max-preview`. Nessuno di questi è stato valutato dal benchmark dell'app: sono tutti «non valutati».

## MiniMax M2.7 al posto di Qwen 3.8 27B su BlazeAPI

L'utente ha scelto il modello gratuito con più contesto e più simile a GPT-OSS 120B: `free/minimax-m2.7` (stato «healthy», contesto 1.000.000, uscita massima 16.000, prezzo 0, piano free). È nel catalogo come primo modello di BlazeAPI; la voce di Qwen 3.8 27B resta solo perché i profili esistenti si carichino ancora, marcata come rotta rimossa (la guardia la blocca con `not_listed`). Nel profilo dell'utente (HUSTLERPROFILE1) la voce `blazeapi:free/qwen3.8-27b` della catena Writing è stata sostituita in posto con `blazeapi:free/minimax-m2.7`; copia di prima in `backups/prefs_before_minimax_*.json` nella cartella dati.

Prova reale con la guardia attiva: prova di accesso HTTP 200 in 6,4 s (200 token in ingresso, 3 in uscita) e una richiesta vera HTTP 200 in 2,3 s (11 token in uscita, 7 di ragionamento). BlazeAPI ha dichiarato `blaze_billing: plan` e `blaze_plan: free`: nessun addebito. Consumo totale: 60 token su 550.000 del giorno. Il modello non è stato valutato dal benchmark: resta «non valutato» e mai in una catena predefinita.

Scoperta: MiniMax mette il ragionamento dentro il contenuto, tra `<think>` e `</think>` («<think>We need obey single word OK.</think>

OK»). L'adapter OpenAI-compatibile ora toglie questi blocchi (`strip_think` in `providers/http.py`); un blocco rimasto aperto per troncamento vale come risposta vuota (`invalid_output`), non come appunti. Tre test nuovi in `tests/test_http_adapters.py`.

## BazaarLink: DeepSeek Flash Free e Qwen 3.7 Flash Free

L'utente ha scelto di collegare due dei 10 modelli a prezzo zero di BazaarLink: `deepseek/deepseek-flash-free:free` (contesto 1.048.576) e `qwen/qwen3.7-flash:free` (contesto 1.000.000). Prima di collegarli è stata scritta una guardia a chiuso (`universityagent/bazaarlink.py`, `BazaarGuard`): una richiesta parte solo se `GET /v1/models` elenca il modello con prezzo zero in ogni campo di prezzo E l'id finisce in `:free`; se il prezzo cambia o l'id sparisce, la guardia blocca. BazaarLink non ha un endpoint di consumo: i limiti sono un conto locale prudente (al massimo 5 richieste al minuto, 90 su 100 al giorno), non quelli ufficiali. Sono modelli serviti da terzi: solo testo sintetico o non privato.

Prova reale con la guardia attiva: per ciascun modello una prova di accesso (HTTP 200, risposta «OK», 6,3 s per DeepSeek e 2,1 s per Qwen) e una richiesta vera (HTTP 200). In tutto 4 richieste, circa 60 token, nessun addebito. Entrambi restano «non valutati» dal benchmark e fuori da ogni catena predefinita: si scelgono nel proprio profilo. Il vecchio `deepseek/deepseek-v4-flash` (a pagamento) resta bloccato (`not_listed` / `not_free`). L'interruttore del provider è stato acceso nelle preferenze dell'utente e lo stato verificato salvato (mai la chiave).
