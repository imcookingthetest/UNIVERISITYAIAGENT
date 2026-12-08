# Benchmark dei provider reali e scelta dei modelli — University Agent (2026-12-02)

**Materiali.** Tutti sintetici e in inglese:
- lezione di fisica inventata letta da una voce di Windows (100 s);
- slide del corso inventata (coefficienti d'attrito);
- lezione lunga di circa 1.100 parole (5 argomenti di 4 corsi);
- immagine generata con diagramma, frecce e formule;
- pagina scritta a mano generata;
- appunti con **5 errori inseriti apposta**.

Gli stessi materiali valgono per tutti i modelli dello stesso compito. Risultati grezzi:
- `results/live/bench/`, benchmark v1 su solo Cloudflare;
- `results/live/bench_v2/*.jsonl`, benchmark v2 su Cloudflare e Gemini, con la tabella completa in `table.md`;
- `results/live/pipeline/`, sessioni complete;
- `results/live/correction/`, ciclo revisione → correzione.

**Legenda.**
- **REALE**: chiamata vera al provider.
- **MOCK**: provider finto, solo nei test automatici.
- **NON VALUTATO**: il modello non ha risposto (503 o rete) nei tentativi previsti.

Le misure automatiche sono separate dai voti soggettivi.

## 1. Inventario verificato (Gemini, progetto "Default Gemini Project", livello gratuito)
**Fonti:**
- **ID e metodi:** `GET /v1beta/models` con la chiave dell'utente (`results/live/bench_v2/../bench/gemini_listmodels.json`).
- **Prezzi:** [pagina prezzi](https://aistudio.google.com/docs/pricing), letta il 2026-12-02.
- **Limiti:** AI Studio → Rate limit, letti il 2026-12-02 nel progetto reale e usati come tetto all'80%.

| Nome in AI Studio | ID API verificato | Metodo / endpoint | Gratuito (pagina prezzi) | RPM / TPM / RPD | Note |
|---|---|---|---|---|---|
| Gemini 4 Hydrogen | `gemini-4-hydrogen` | generateContent | sì | 5 / 250K / 20 | |
| Gemini 3.8 Flash | `gemini-3.8-flash` | generateContent | sì | 5 / 250K / 20 | |
| Gemini 3.6 Flash | `gemini-3.6-flash` | generateContent | sì | 5 / 250K / 20 | |
| Gemini 3 Flash | `gemini-3-flash-preview` | generateContent | sì | 5 / 250K / 20 | l'API espone solo questo "3 Flash" (anteprima) |
| Gemini 3.5 Flash Lite | `gemini-3.5-flash-lite` | generateContent | sì | 15 / 250K / 500 | |
| Gemini 3.1 Flash Lite | `gemini-3.1-flash-lite` | generateContent | sì | 15 / 250K / 500 | |
| Gemini 2.5 Flash Lite | `gemini-2.5-flash-lite` | generateContent | sì | 10 / 250K / 20 | non in lista di prova |
| Gemma 4 26B / 31B | `gemma-4-26b-a4b-it` / `gemma-4-31b-it` | generateContent (niente `systemInstruction`: l'adapter mette le istruzioni nel messaggio) | sì | 30 / **16K** / 14.4K | |
| Gemini 3.5 Transcribe | `gemini-3.5-transcribe` | generateContent + `audioTranscriptionConfig` | sì | 3 / 10K / 25 | |
| Gemini 3.5 Transcribe Live | `gemini-3.5-transcribe-live` | **solo** bidiGenerateContent (WebSocket) | sì | illimitato / 20K / illimitato | sessione 10 min |
| Gemini 4 Live | `gemini-4-live` | solo bidiGenerateContent | sì | illimitato / 65K / illimitato | accetta solo risposta AUDIO |
| Gemini 3.8 Live | `gemini-3.8-live` | solo bidiGenerateContent | sì | illimitato / 65K / illimitato | accetta solo risposta AUDIO |
| Gemini 3.8 Live Extended Thinking | `gemini-3.8-live-extended-thinking` | solo bidiGenerateContent | sì | illimitato / 65K / illimitato | non provato |
| Gemini 3 Flash Live | nessun ID con questo nome; l'API espone `gemini-3.1-flash-live-preview` | solo bidiGenerateContent | sì (stessa sezione prezzi di 3.8 Live) | illimitato / 65K / illimitato | **corrispondenza col nome di AI Studio non confermata**: provato `gemini-3.1-flash-live-preview` |
| Gemini 2.5 Flash Native Audio Dialog | `gemini-2.5-flash-native-audio-preview-12-2025` (anche `-latest`, `-09-2025`) | solo bidiGenerateContent | sì | illimitato / 1M / illimitato | |
| Gemini 4 Live Translate / 3.5 Live Translate | `gemini-4-live-translate` / `gemini-3.5-live-translate-preview` | solo bidiGenerateContent | sì | illimitato / 20K / illimitato | traduzione, non trascrizione: non pertinenti |
| TTS 2.5 / 3.1 / 3.8 / 3.8 Lite | `gemini-2.5-flash-preview-tts`, `gemini-3.1-flash-tts-preview`, `gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts` | generateContent (audio in uscita) | sì | 3 / 10K / 10 | sintesi vocale, **non** STT: forse in futuro per la lettura ad alta voce |
| Lyria Realtime | `lyria-realtime-exp` | bidiGenerateMusic | non indicato (Lyria 3/3.5 "Not available") | 15 / — / 1.5K | musica: non pertinente |
| Gemini Embedding 1 / 2 | `gemini-embedding-001` / `gemini-embedding-2` | embedContent | sì | 100 / 30K / 1K | utili per V2 (Obsidian/RAG), **non usati in V1** |
| Gemini Decision 1 | `gemini-decision-1` | createDecision (API diversa, 0 token in uscita) | sì | 200 / 50K / 10K | non è un modello di testo: non pertinente |
| Antigravity | `antigravity-preview-05-2026`, `-09-2026`, `-latest` | generateContent (agente) | inferenza a tariffa standard, livello gratuito non indicato | 60 / 100K / 100 | **escluso**: non si può dimostrare che sia gratuito |
| Gemini Robotics ER 2 Preview | `gemini-robotics-er-2-preview` | generateContent | sì | 5 / 250K / 20 | robotica: non pertinente |
| Gemini 4 Carbon / Argon / Neon | `gemini-4-carbon` / `gemini-4-argon` / `gemini-4-neon` | generateContent | **no** | 0 / 0 / 0 | mai chiamati |
| Gemini 2.5 Flash | `gemini-2.5-flash` | generateContent | — | — | **deprecato** (dirottato su 3.5 Flash Lite): tolto dalle catene |

**Cloudflare Workers AI** (catalogo dell'account verificato, piano Free, 10.000 Neurons al giorno, consumo restituito nella risposta):
- **Testati:** `@cf/openai/whisper-large-v3-turbo`, `@cf/openai/gpt-oss-120b`, `@cf/openai/gpt-oss-20b`, `@cf/google/gemma-4-26b-a4b-it`, `@cf/mistralai/mistral-small-3.1-24b-instruct`, `@cf/meta/llama-4-scout-17b-16e-instruct`.
- **Non trovato nell'account:** `@cf/qwen/qwen3-30b-a3b-fp8`.

## 2. Disponibilità reale (stesse ore, 2026-12-02, sera)
Per modello: richieste riuscite sul totale, nel benchmark v2.

| Disponibilità | Modelli |
|---|---|
| Sempre riuscite | Cloudflare 17/17; Gemini 3.5 Transcribe 1/1; tutti i modelli Live 1/1 ciascuno |
| Quasi sempre | 3.5 Flash Lite 5/6; 3.1 Flash Lite 4/5 (gli errori erano cadute della rete Wi-Fi della scuola, non del provider); 3.6 Flash 4/6 |
| Quasi mai | **4 Hydrogen 2/10, 3.8 Flash 1/10, Gemma 4 26B 1/10, Gemma 4 31B 1/10 e 3 Flash 0/8**: quasi sempre `503 "This model is currently experiencing high demand"` |

Secondo la metodologia si è fatto al massimo un secondo tentativo. I compiti che non hanno avuto risposta sono **NON VALUTATI**, non bocciati.

## 3. Risultati per compito (misure REALI)
### Trascrizione (stessa lezione da 100 s)
WER normalizzato = differenze di sola forma tolte (cifre e parole, "mg" e "m g", metres e meters). Il WER grezzo è in `table.md`.

| Modello | Modalità | WER | CER | Tempi | Note |
|---|---|---|---|---|---|
| `gemini-3.5-transcribe` | file, unario | **0,0%** | 0,0% | parola per parola | copertura 99,2%, 4,9 s; **25 richieste/giorno** |
| `@cf/openai/whisper-large-v3-turbo` | file (blocchi 45 s) | ~0% sui blocchi (solo forma) | — | segmenti e parole | sul file intero da 100 s una volta ha inventato una frase finale ripetuta; illimitato entro i Neurons (~47/min) |
| `gemini-3.8-live` | streaming | 2,6% | 1,8% | nessuno | risponde **parlando** (solo AUDIO), contro l'istruzione |
| `gemini-3.5-transcribe-live` | streaming | 6,0% | 6,6% | nessuno (solo per frase, non restituiti) | parole perse a fine frase ("perpendicular", "friction") |
| `gemini-4-live` | streaming | 10,5% | 9,9% | nessuno | solo AUDIO; ha omesso "against the motion" |
| `gemini-3.1-flash-live-preview` | streaming | 12,4% | 9,1% | nessuno | ha perso mezze frasi; artefatti "{open-bracket}" |
| `gemini-2.5-flash-native-audio-preview-12-2025` | streaming | 79% | 12% | nessuno | parole spezzate ("To day we loo k"): **inutilizzabile** |

**Risposte alle domande sui modelli Live** (documentazione e prove):
- **Audio registrato e diretto:** accettano solo streaming, mai un file registrato.
- **Durata:** sessioni di 10 minuti (Transcribe Live) o 15 minuti (audio).
- **Tempi e speaker:** nessun tempo per parola né diarizzazione nella Live API.
- **Modelli conversazionali** (4 Live, 3.8 Live, 3.1 Flash Live, Native Audio): producono una risposta parlata. Il testo trascritto è un servizio accessorio (`inputAudioTranscription`).
- **Disconnessione:** non c'è ripresa documentata per Transcribe Live. Una nuova sessione riparte da zero e l'audio in volo va re-inviato dal client. Nella prova con taglio pulito a 50 s non si sono perse parole, ma il formato è cambiato (θ e μ in simboli).

**Conclusione:** non sono compatibili con l'architettura a blocchi da 45 s con tempi e ripresa. Sono **esclusi in V1**. La registrazione locale con blocchi trascritti a file è più robusta e più precisa.

### Scrittura degli appunti (stesso prompt dell'app, stessa lezione con slide; poi lezione lunga)
"Fatti" = formule, numeri e affermazioni chiave presenti negli appunti. La lezione breve ne ha 10, di cui 3 solo nella slide; la lunga 39.

| Modello | Lezione + slide | Lezione lunga | Tempo | Uso | Note |
|---|---|---|---|---|---|
| `gemini-4-hydrogen` | **10/10** | **39/39** | 14–39 s | ~1.000–2.500 token in uscita + ragionamento | migliore misurato, ma 2/10 disponibilità e 20 richieste/giorno |
| `@cf/openai/gpt-oss-120b` | **10/10** | 37/39 | 29–61 s | 134 / 623 Neurons | il più affidabile; nella lezione lunga costa caro |
| `gemini-3.6-flash` | **10/10** | non valutato (rete) | 66 s | +1.067 token di ragionamento | lento |
| `@cf/google/gemma-4-26b-a4b-it` | 10/10 | 37/39 | **216 s** / 119 s | 344 / 181 Neurons | molto lento |
| `gemini-3.1-flash-lite` | 8/10 | 34/39 | 5–27 s | | omette sempre l'esempio numerico |
| `@cf/mistralai/mistral-small-3.1-24b-instruct` | 7/10 | 31/39 | 11–34 s | 70 / 178 Neurons | ignora le slide |
| `gemini-3.5-flash-lite` | 7/10 | 27/39 | 3 s | | ignora le slide; formula chiusa male (`$-`) |
| `gemma-4-31b-it` (Gemini API) | 7/10 | non valutato (503) | 82 s | | ignora le slide |
| `gemini-3.8-flash`, `gemini-3-flash-preview`, `gemma-4-26b-a4b-it` (Gemini API) | non valutati (503) | — | | | |

In nessun appunto sono comparsi numeri inventati. I numeri "nuovi" segnalati da Gemma e gpt-oss erano tempi citati come fonti (`t:00:38`). Nessuna parola in italiano.

### Visione (diagramma con formule; pagina scritta a mano)
"Elementi" = testo, formule e valori attesi. "Relazioni" = direzione delle forze (perpendicolare, lungo il piano, verticale).

| Modello | Diagramma | Scrittura a mano | Tempo | Note |
|---|---|---|---|---|
| `gemini-3.5-flash-lite` | 10/10, relazioni 3/3, 5 LaTeX | 10/10, 6 LaTeX | **~2 s** | 500 richieste/giorno |
| `@cf/google/gemma-4-26b-a4b-it` | 10/10, 3/3, **8 LaTeX** | 10/10, 5 LaTeX | 16–26 s | 24–32 Neurons |
| `@cf/mistralai/mistral-small-3.1-24b-instruct` | 10/10, 3/3 | 10/10 | 6–7 s | 91–98 Neurons |
| `gemini-3.1-flash-lite` | 10/10, 3/3 | 10/10 | 4–39 s | |
| `gemini-3.6-flash` | 10/10, 2/3, 8 LaTeX | 10/10 | ~60 s | |
| `@cf/meta/llama-4-scout-17b-16e-instruct` | 10/10, 3/3 | 10/10 | 11–18 s | |
| `gemma-4-26b-a4b-it` (Gemini API) | 10/10, 3/3, 8 LaTeX | non valutato (503) | 53 s | |
| Hydrogen, 3.8 Flash, 3 Flash, Gemma 31B | non valutati (503) | | | |

### Revisione (5 errori inseriti: formula, contraddizione, numero, fatto mancante, affermazione non supportata)
| Modello | Recall | Precision | Falsi allarmi | Tempo |
|---|---|---|---|---|
| `gemini-3.5-flash-lite` | **1,0** | **1,0** | 0 | **1–3 s** |
| `gemini-3.8-flash` | 1,0 | 1,0 | 0 | 65 s |
| `gemini-3.6-flash` | 1,0 | 1,0 | 0 | 85 s |
| `@cf/openai/gpt-oss-120b` | 0,8 (manca "fatto mancante") | 1,0 | 0 | 35 s, 202 Neurons |
| `@cf/mistralai/mistral-small-3.1-24b-instruct` | 0,8 | 1,0 | 0 | 13 s |
| `@cf/openai/gpt-oss-20b` | 0,8 | 0,8 | 1 | 32 s |
| `@cf/google/gemma-4-26b-a4b-it` (v1) | fallito: ragionamento oltre il budget | | | |
| Hydrogen, Gemma 26B/31B (Gemini API) | non valutati (503) | | | |

### Voti soggettivi (1–10, letti dagli output; non sono misure)
| Modello | STT | Scrittura | Visione | Revisione |
|---|---|---|---|---|
| gemini-3.5-transcribe | 10 | — | — | — |
| whisper-large-v3-turbo (CF) | 9 | — | — | — |
| gemini-3.8-live / 3.5-transcribe-live | 7 / 6 (niente tempi) | — | — | — |
| gemini-4-hydrogen | — | 10 | n.v. | n.v. |
| gpt-oss-120b (CF) | — | 9 | — | 8 |
| gemini-3.6-flash | — | 9 (lento) | 8 | 9 (lento) |
| gemma-4-26b (CF) | — | 7 (molto lento) | 9 | 2 |
| gemini-3.5-flash-lite | — | 5 | 9 | 10 |
| gemini-3.1-flash-lite | — | 6 | 8 | — |
| mistral-small-3.1 (CF) | — | 5 | 9 | 7 |
| llama-4-scout (CF) | — | 3 | 8 | 4 |

## 4. Modello raccomandato per agente (profilo "Recommended")
| Agente | Primo | Riserve, in ordine | Perché |
|---|---|---|---|
| Audio | Cloudflare Whisper turbo | Gemini 3.5 Transcribe | Whisper: tempi, nessun limite giornaliero di richieste, ~0% sui blocchi. Transcribe: il più preciso ma 25/giorno, quindi riserva. |
| Writing | Cloudflare gpt-oss-120b | Gemini 4 Hydrogen → Gemini 3.6 Flash → Cloudflare Gemma 4 | Qualità 10/10 con disponibilità piena. Hydrogen è il migliore ma raramente disponibile e 20/giorno. |
| Vision | Gemini 3.5 Flash Lite | CF Gemma 4 → CF Mistral → Gemini 3.1 Flash Lite → CF Llama 4 | 10/10 in 2 s, 500/giorno, e **non consuma Neurons**: restano per trascrizione e appunti. |
| Quality | Gemini 3.5 Flash Lite | Gemini 3.8 Flash → Gemini 3.6 Flash → CF gpt-oss-120b → CF Mistral | 5/5 senza falsi allarmi in 1–3 s, 500/giorno. Su Cloudflare al massimo il 60% della quota. |

**Profilo "Cloudflare only"** (in Settings): nessun contenuto a Google, perché nel livello gratuito Gemini può usare i dati per migliorare i prodotti. Costa più Neurons.

**Stima per una giornata da 6 h** (calcolata, non misurata su sessioni lunghe):
- trascrizione ~17.000 Neurons, oltre i 10.000 gratuiti: la parte in eccesso resta in coda fino a dopo le 00:00 UTC, oppure passa a Transcribe per ~15 minuti al giorno;
- appunti ~50 giri × ~120 Neurons;
- visione e revisione su Gemini, quindi zero Neurons.

**Collo di bottiglia: la quota di trascrizione.** Proposta da valutare: blocchi da 5 minuti per Gemini Transcribe (25 richieste ≈ 2 ore al giorno, entro i 10K TPM). **Non implementata.**

## 5. Prove end-to-end con modelli REALI (app vera, orchestratore e gateway)
- **Sessione sintetica completa** (`results/live/pipeline/20261202_210454`, profilo Recommended):
  - audio letto in tempo reale, foto a metà lezione, errore 500 **simulato in locale** sul primo blocco;
  - il router è passato a Gemini 3.5 Transcribe, con evento visibile;
  - appunti da gpt-oss-120b, foto da Gemini 3.5 Flash-Lite, 2 revisioni durante la lezione più quella finale;
  - stato finale `completed` in 135 s: 7/7 fatti, nessuna ripetizione, nessun numero inventato, 0 finding, nessuna chiave nei file.
- **Ciclo revisione → correzione** (`results/live/correction/`). Appunti sintetici con 5 errori, uno dei quali in un blocco dell'utente:
  - Gemini 3.5 Flash-Lite ha trovato 5/5;
  - gpt-oss-120b ha corretto il segno della formula e 3,5 → 2,36, ha rimosso il blocco su Galileo e ha aggiunto la condizione di scivolamento mancante;
  - il blocco dell'utente non è stato toccato.

## 6. Difetti trovati con i modelli reali e corretti (con test di regressione)
1. **JSON con LaTeX non raddoppiato:** `\lim` e `\lor` rendevano il JSON non valido; `\theta`, `\frac` e `\nabla` venivano letti come TAB o a capo e rovinavano le formule senza errore. Visto con gpt-oss-120b, Mistral e Gemini 3.6 Flash. Ora `repair_json_escapes`.
2. **Blocchi di codice ``` dentro gli appunti** scambiati per la cornice della risposta (Hydrogen, lezione lunga). Ora si legge prima l'oggetto intero.
3. **Correzione con `block_id` riscritto dal modello** e quindi rifiutata. Ora il blocco lo decide il finding.
4. **Formula alterata in una correzione** (`30^\nobreakdegree`, con a capo dentro `$...$`). Ora c'è un controllo di integrità: caratteri di controllo o a capo dentro una formula in linea rendono l'output non valido e lo fanno ritentare.
5. **Blocco con solo affermazioni non supportate:** il modello lo "svuotava" con un commento HTML. Ora c'è la rimozione esplicita, ammessa solo nel ciclo di correzione e solo per blocchi dell'IA, col testo conservato in `notes_log`.

Le correzioni 3, 4 e 5 sono state riprovate con i modelli reali tranne la 4: la sua ultima prova reale non è stata ripetuta per lasciare margine di quota. È verificata dal test sul caso osservato.

## 7. Limiti e cose non provate
- Sessioni reali lunghe (3–6 h): **non provate**; consumo giornaliero solo stimato.
- Hydrogen, 3.8 Flash, 3 Flash e Gemma (Gemini API) sono valutati in parte o per niente, per i 503. La valutazione va ripetuta in un altro momento della giornata.
- `gemini-3.8-live-extended-thinking`, i modelli Live Translate, TTS, Embedding, Decision e Robotics: solo verifica di ID, modalità e prezzo, nessuna chiamata, perché non sono pertinenti a V1.
- Il benchmark v2 è stato eseguito con il prompt di scrittura precedente. Le ripetizioni e l'end-to-end con quello attuale, che chiede in più fonti e termini con le stesse regole.
- Consumo Cloudflare di oggi: circa 7.400 Neurons su 10.000, sommando i valori restituiti da Cloudflare e le stime per la trascrizione. Il totale da GraphQL non è leggibile: al token manca il permesso Analytics.
- Dati: nel livello gratuito Gemini può usare input e output per migliorare i prodotti, con possibile revisione umana. Va bene per i dati sintetici, ma i dati reali richiederebbero una nuova valutazione: per questo `real_data_allowed` resta false.
