# Test reali dei provider — procedura e stato (2026-12-02)

> **Dal 2026-12-02 (consolidamento):** gli script di questa procedura rifiutano di partire senza `UA_ALLOW_LIVE_AI=1` (impostata per una sola esecuzione) e non passano dal Quota Manager dell'app. Gemini resta bloccato dal gate di fatturazione. Fino alla lezione reale dell'utente non vanno eseguiti altri test con provider esterni.

Solo **materiali sintetici**: testi inventati, voce sintetica di Windows (System.Speech, locale), immagini generate al computer. Nessuna registrazione reale, nessuna voce reale, nessun dato personale.

## Stato attuale
| Test | Stato |
|---|---|
| Cloudflare: STT, scrittura, visione, revisione | **REALE**, eseguito il 2026-12-02: `reports/BENCHMARK_PROVIDER.md` |
| Catena completa con Cloudflare | **REALE**, 3 esecuzioni; 2 difetti trovati e corretti, riprovati con il provider vero |
| Gemini: inventario e benchmark v2 | **REALE**, eseguito il 2026-12-02 (livello gratuito verificato in AI Studio): `reports/BENCHMARK_PROVIDER.md`, script `app/backend/live/bench_v2.py`, `live_stt.py`, `live_disconnect.py`, `correction_live.py`, `report_v2.py` |
| Gemini 3.5 Transcribe Live | **NON ESEGUITO**: solo analisi della documentazione (sotto) |
| Protezione delle chiavi, validazione del formato, segmenti con tempi da Gemini | provati con **test automatici** (42 test, server finti) |
| Modulo chiavi in Settings (Account ID + token, rifiuto di un formato non valido) | **provato a mano** nel browser integrato con backend vero, solo valori finti |

## Verifiche fatte sulla documentazione ufficiale (2026-12-02)
**Cloudflare Workers AI** ([pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/))
- Piano Free: 10.000 Neurons/giorno, azzeramento alle 00:00 UTC; oltre il limite le richieste **falliscono** (nessun addebito). I 10.000 Neurons gratuiti valgono anche nel piano Paid: restando sotto i 10.000/giorno non c'è addebito in nessun caso.
- Modelli che richiedono il piano Paid o crediti AI Gateway: kimi-k2.6, kimi-k2.7-code, glm-5.2, glm-5.3, glm-5.3-flash, deepseek-v4-*, inkling-2-small. **Nessuno è nel nostro elenco.**
- `@cf/openai/whisper-large-v3-turbo`: `POST /accounts/{id}/ai/run/...`, audio base64; risposta con `text`, `segments[start,end,text,words]`, `transcription_info`, `vtt`. 46,63 Neurons per minuto di audio. L'adapter corrisponde allo schema ufficiale.
- Chat: endpoint compatibile `POST /accounts/{id}/ai/v1/chat/completions`. `gpt-oss-120b/20b` accettano `messages` (anche Responses API). `gemma-4-26b-a4b-it`: 256k di contesto, visione, modello con ragionamento.
- Consumo reale: Cloudflare non lo riporta nella risposta. Lo script prova a leggerlo dal GraphQL Analytics (`aiInferenceAdaptiveGroups`, serve il permesso *Account Analytics: Read* sul token). Se non disponibile, il consumo è **stimato** dai token restituiti e dai prezzi ufficiali e così indicato nel report.

**Gemini Developer API** ([modelli](https://aistudio.google.com/docs/models), [prezzi](https://aistudio.google.com/docs/pricing))
- Esistono tutti i modelli richiesti: `gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.5-transcribe`, `gemini-3.5-transcribe-live`. Tutti "Free of charge" nel livello gratuito, dove i dati **possono essere usati per migliorare i prodotti Google**.
- `gemini-4-carbon` e `gemini-4-argon`: non disponibili nel livello gratuito, esclusi dal codice.
- `gemini-2.5-flash` (finora in configurazione) è **deprecato**: le richieste vengono dirottate su `gemini-3.5-flash-lite`. Va sostituito dopo il benchmark.
- **Gemini 3.5 Transcribe** (a file): `generateContent` con `generationConfig.audioTranscriptionConfig` (`languageCodes`, `wordTimestamp`, `diarization`, `mode` VERBATIM/SMART). Fino a 1 h per richiesta, 30 min con tempi per parola o speaker. Oltre il limite l'audio viene **troncato senza errore**: per questo lo script misura la copertura (fine dell'ultimo segmento rispetto alla durata). Nuovo adapter `GeminiStt` (blocchi da 45 s, ben sotto i limiti).
- **Gemini 3.5 Transcribe Live** (analisi, non eseguito): solo WebSocket (Live API), sessioni di 10 min, **niente tempi per parola né speaker**, prezzo a pagamento più alto. La nostra architettura registra in locale e invia blocchi da 45 s con tempi e riprova i blocchi falliti. Il modello Live non aggiunge nulla di utile ed eliminerebbe tempi e recupero dei blocchi: **non compatibile senza riprogettare, non consigliato in V1.**
- Limiti per minuto e per giorno: si leggono solo nel progetto reale in [AI Studio → Rate limit](https://aistudio.google.com/rate-limit?timeRange=last-28-days) e valgono per progetto, non per chiave. Finché non li leggiamo restano **sconosciuti**. L'abbonamento Google AI Plus non va considerato.

## Protezioni nel codice
- Chiavi solo nel Windows Credential Manager (servizio `UniversityAgent`). Cloudflare si inserisce in due campi (Account ID + token) e il backend rifiuta un formato errato senza mai ripetere il valore.
- `redact()` toglie le chiavi (e le loro parti) da messaggi d'errore, eventi, task, registro delle chiamate e file dei risultati. Un test simula un provider che ripete la chiave nell'errore e verifica che non arrivi su disco.
- Pulsante **Check** in Settings / comando `check`: verifica la chiave ed elenca i modelli (token verify e ricerca nel catalogo per Cloudflare, ListModels per Gemini). **Non esegue modelli e non consuma quota.**
- Benchmark Cloudflare: allowlist propria, tetto di 6.000 Neurons stimati per esecuzione (caso peggiore del piano: circa 4.400). Si ferma prima di una chiamata che supererebbe il tetto, se la quota del giorno non basta, al primo 429/402 o all'errore di quota esaurita.
- Benchmark Gemini: non parte senza `--free-tier-verified`, da usare solo dopo aver visto in AI Studio che il progetto è nel livello gratuito, senza fatturazione. Si ferma al primo 429. Pausa di 4 s tra le chiamate.

## Procedura
Tutti i comandi dalla cartella del progetto, in PowerShell.

1. **Chiavi** (le inserisce l'utente): avviare l'app (`UniversityAgent.cmd`) → Settings → API keys.
   - Cloudflare: **Account ID** (32 caratteri, nella dashboard Cloudflare) + **API token** con permesso *Workers AI*. Facoltativo: *Account Analytics: Read* per leggere il consumo reale.
   - Gemini: chiave di Google AI Studio.
   - Premere **Check** su entrambe.
2. **Controllo senza consumo**: `.venv\Scripts\python.exe app\backend\live\provider_bench.py check`
3. **Cloudflare**: `... provider_bench.py cloudflare --dry-run`, poi `... provider_bench.py cloudflare`
4. **Catena completa**: `.venv\Scripts\python.exe app\backend\live\pipeline_live.py --provider cloudflare`. L'audio viene letto in tempo reale, a 50 s si aggiunge l'immagine. Il primo blocco riceve un errore 500 **simulato in locale** per provare che la registrazione continua e il blocco viene ritentato.
5. **Gemini**: verificare in AI Studio il livello gratuito e leggere i limiti, poi `... provider_bench.py gemini --free-tier-verified`
6. Risultati in `results/live/bench/` e `results/live/pipeline/<data>/` (con `notes.md`). Report in `reports/BENCHMARK_PROVIDER.md`.

## Materiali e misure
- `testdata/bench/incline_lecture.wav` (100 s, voce sintetica) e `bench.json` con il testo sorgente esatto, i termini e i fatti chiave (formule e numeri).
- `testdata/bench/incline_slide.png`: testo, formule (`N = mg cos θ`, `a = g(sin θ − μk cos θ)`, `tan θ > μs`), esempio numerico (a ≈ 2,36 m/s²) e diagramma delle forze.
- STT: WER sul testo sorgente, termini, segmenti, copertura temporale, ordine dei tempi.
- Scrittura: JSON valido, fatti chiave coperti, LaTeX bilanciato, numeri non presenti nella fonte (possibili invenzioni), assenza di italiano.
- Visione: elementi attesi trovati, formule LaTeX, descrizione del diagramma, parti dichiarate incerte.
- Revisione: appunti con 4 errori inseriti apposta (segno sbagliato, affermazione falsa sulla massa, numero sbagliato, condizione mancante). Conta quanti ne trova.
- I voti da 1 a 10 sono **soggettivi**, dati leggendo gli output, e tenuti separati dalle misure.
