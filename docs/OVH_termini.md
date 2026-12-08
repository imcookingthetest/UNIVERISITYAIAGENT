# OVH AI Endpoints — termini e prova reale (2026-12-02)

Autorizzazione dell'utente: provider **sperimentale**, solo Speech-to-Text, **solo audio sintetico**, mai principale, nessun pagamento. Esito: **disabilitato** (vedi sotto).

## Termini letti
Fonte: *OVHcloud Public Cloud Special Conditions*, Appendice 10 "Specific Conditions – AI Endpoints" (PDF v27.0), più le pagine docs.ovhcloud.com (capabilities, getting started) e la scheda del modello whisper-large-v3.

| Tema | Cosa dicono i termini |
|---|---|
| Uso dei contenuti | "Inputs and Outputs are not used to train, retrain, or improve a Model, including an OVHcloud Model." OVHcloud "does not access the content of Inputs and Outputs". |
| Ubicazione | Modelli "hosted and executed in Datacentres located in the European Union". |
| Conservazione | Input e output non conservati; **eccezione**: per i modelli speech-to-text l'audio è tenuto solo il tempo dell'elaborazione, mentre "Transcriptions are kept for ninety (90) days, then deleted". Log API (progetto, chiave, modello, ora, durata audio, **IP**) per 1 anno; non contengono input né output. |
| Responsabilità | "The Client is responsible for the content of the Inputs"; per l'audio di terzi è il cliente a dover informare le persone e garantire la liceità della registrazione. |
| Fair use | "A Client is only limited in their number of Requests when the functioning of the AI Endpoints Service is at risk of being degraded". |
| Costi | Il servizio è fatturato a consumo ("invoiced as soon as it is used"); la scheda whisper-large-v3 indica 0,1626 $/ora. Le chiavi di progetti Discovery (senza pagamento) non possono usarlo. |
| **Uso anonimo** | **Non è disciplinato dal contratto**: l'Appendice parla solo di "Client". L'unico riferimento è nella documentazione tecnica (2 richieste/min per IP e per modello). |

## Valutazione
Per audio sintetico i termini non pongono ostacoli (nessun addestramento, UE, nessun dato personale). Restano ambigui l'uso anonimo e l'assenza di un contratto con noi, per cui **non** sarebbe adatto a registrazioni reali.

## Prova reale (audio sintetico, nessun dato reale)
Script: `app/backend/live/ovh_stt_live.py` (audio `testdata/audio/synthetic/calculus_clean.wav`, blocchi dal registratore reale).

| Richiesta | Esito |
|---|---|
| 1ª, whisper-large-v3, blocco da 45 s | Dopo 83 s `ConnectionError` (nessuna risposta utile) |
| Elenco pubblico `GET /v1/models` | HTTP 200, 33 modelli, prezzi tutti a 0 |
| POST di un file silenzioso di 2 s, whisper-large-v3 | **HTTP 429** |
| POST come sopra, whisper-large-v3-turbo | **HTTP 429**, intestazioni `ratelimit-limit: 1`, `x-ratelimit-limit-year: 1`, `retry-after: 2536208` (≈ 29 giorni) |

Il limite effettivo sull'IP di questa rete (eduroam, indirizzo probabilmente condiviso) per la trascrizione è **una richiesta all'anno**, non due al minuto. Non posso sapere se quell'unica richiesta l'abbia consumata la mia prima chiamata o altri utenti dello stesso IP. Non ho insistito.

**Decisione:** OVH resta **disabilitato** (`config/app_providers.json`), come previsto dalle tue condizioni, e la mancanza non blocca lo sviluppo. Può essere riprovato da un'altra rete.

## Altri modelli nel listino pubblico OVH (non autorizzati finora)
`gpt-oss-120b`, `gpt-oss-20b`, `Qwen3.8-27B`, `gemma-4-26b-a4b`, `qwen3-vl-30b-a3b`, `nemotron3-omni-30b`, `Mistral-Small-3.2-24B`, `Meta-Llama-3_3-70B`, `solaria-3`, `bge-m3`... Per la scrittura/revisione servirebbe una tua autorizzazione specifica, perché l'attuale riguarda solo STT, e andrebbe verificato il limite anonimo anche per la chat.
