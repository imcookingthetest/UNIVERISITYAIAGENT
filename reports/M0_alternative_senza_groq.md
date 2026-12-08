# M0 — Alternative a Groq (2026-12-02)

Stato: **ricerca documentale e verifiche di raggiungibilità. Nessun test reale di qualità è stato eseguito** (mancano le chiavi). Nessuna chiamata a `api.groq.com`. Nessun dato reale inviato.

Legenda dell'affidabilità di ogni dato: **[D]** documentato (pagina ufficiale letta oggi) · **[C]** verificato nel codice/catalogo del router installato · **[T]** testato realmente (nessuno, finora) · **[I]** ipotesi o fonte non ufficiale.

## 0. Due punti che richiedono una tua decisione

1. **Lingua.** Questo messaggio chiede "lingua italiana" per audio e appunti; la tua istruzione del 2026-12-01 era "lezioni in inglese, appunti in inglese". Ho tenuto l'inglese come lingua principale delle prove e aggiunto l'italiano come prova secondaria. Dimmi quale vale.
2. **Google/Gemini non è utilizzabile con i dati reali.** I termini API di Google (versione del 23 marzo 2026, letti oggi) dicono: "You may use only Paid Services when making API Clients available to users in the European Economic Area" **[D]**. Nel livello gratuito "human reviewers may read, annotate, and process your API input and output", i contenuti servono a migliorare i prodotti Google e "Do not submit sensitive, confidential, or personal information to the Unpaid Services" **[D]**. Tu sei in Italia (SEE) e il prodotto potrebbe essere distribuito: il livello gratuito è quindi escluso per l'uso reale, non solo per la distribuzione. Resta possibile solo con audio sintetico, e a patto che l'account sia stato creato senza pagamento. Non è stato un'esclusione per fama del provider: è una clausola precisa.

## 1. Raggiungibilità da questo PC (richiesta senza chiave, 2026-12-02)

Nessun tentativo di aggirare: dove c'è il blocco, il provider è escluso.

| Host | Esito |
|---|---|
| api.cloudflare.com, generativelanguage.googleapis.com, api.mistral.ai, integrate.api.nvidia.com, oai.endpoints.kepler.ai.cloud.ovh.net (OVH), api.opentyphoon.ai, api.wit.ai, open.bigmodel.cn (Zhipu), api.moondream.ai, router.huggingface.co, api.electronhub.ai, inferbase.ai, api.longcat.chat, api.speechify.ai, freellmapi.co | Raggiungibili, certificato originale |
| **api.cohere.com, openrouter.ai, api-inference.modelscope.cn** | **Bloccati dal Secure Web Gateway Tenaris** (certificato Tenaris) → esclusi |
| api.z.ai | HTTP 403 sulla radice, causa non verificata → da riprovare con una richiesta con chiave di prova solo se servirà |
| api.groq.com | Bloccato (già noto) → rimosso |

## 2. Catalogo FreeLLMAPI

- Catalogo live: **475 modelli, 56 provider** (pagina letta oggi); 431 modelli e 551 endpoint gratuiti nell'elenco filtrato **[D]**.
- Versione installata v0.16.57 (ultima release, 2026-12-01): **451 modelli di chat, 43 provider**, più 57 modelli multimediali (16 audio, 15 trascrizione, 9 immagini, 9 "decision", 8 ricerca) **[C]**. Esportati in `reports/catalog_installed.csv` e `reports/catalog_installed_media.csv`.
- La versione gratuita riceve un'istantanea mensile: i modelli nuovi arrivano dopo circa 30 giorni; il Premium (19 $/anno o 49 $ una tantum) li riceve subito **[D]**. Non acquistato e non necessario: nessun candidato della matrice è nei 30 giorni di ritardo (non verificato modello per modello).
- Il router non inoltra l'audio in ingresso nelle richieste di chat (ricerca `input_audio` nel codice: nessun risultato) **[C]**. **Gemini con audio come input non passerebbe dal router**; servirebbe un adattatore diretto (e comunque è escluso dai termini).
- I modelli "audio" di Google e Speechify nel catalogo sono **TTS o conversazione live, non trascrizione** **[C]**. Voxtral Small "latest" nel catalogo di chat (Mistral, Airforce) è un modello di chat, distinto da Voxtral Transcribe (endpoint di trascrizione).

## 3. Modelli di trascrizione (STT) realmente presenti

| Provider / modello | Funzione | Costo e quota | Limiti utili | Esito |
|---|---|---|---|---|
| **Cloudflare** `@cf/openai/whisper-large-v3-turbo` | File → testo, timestamp per frase (non per parola, via router) | 10.000 neuroni/giorno, 46,63 neuroni/min → **214 min/giorno**; oltre, errore, nessun addebito **[D]** | ASR 720 req/min **[D]** | Candidato principale |
| Cloudflare `@cf/openai/whisper`, `deepgram/nova-3` | File → testo | stessa quota | — | Da misurare costo e qualità **[C]** |
| **OVH** `whisper-large-v3` / `turbo` | File → testo (OpenAI-compatibile `/v1/audio/transcriptions`) | Accesso anonimo gratuito **2 richieste/min per IP e per modello** **[D]**; listino a pagamento 0,1626 $/ora **[D]**; chiavi di progetti "Discovery" (senza pagamento) **non utilizzabili** **[D]** | Max **3 h** e 2 GB per file; mp3, wav, flac, ogg, m4a…; `verbose_json` con segmenti, parole vuote nei campioni **[D]** | Candidato come riserva/aiuto: capacità sufficiente, ma senza contratto (vedi §5) |
| **Mistral** Voxtral Mini/Small Transcribe | File → testo | Piano gratuito con uso mensile "dipendente dall'account"; cifra non ufficiale (5 $ ≈ 27 h) **[I]**; 0,003 $/min a pagamento **[D]** | — | Riserva parziale; i dati del piano gratuito possono addestrare i modelli salvo opt-out **[D]** (pannello Privacy) |
| **Wit.ai** dictation | File ≤ 5 min → testo con tempi per parola | Gratuito, 60 req/min per app **[D]** | Una lingua per app | Solo audio di prova: licenza irrevocabile a Meta sui contenuti |
| NVIDIA NIM | Nel catalogo solo modelli di chat; "nemotron-3-nano-omni" potrebbe accettare audio **[I]** | Solo valutazione/prototipo, i prompt possono servire a migliorare i prodotti NVIDIA **[D]** | 40 req/min | Non per dati reali |
| Cohere Transcribe | STT (1.000 chiamate/mese) | — | — | **Bloccato** dal gateway |
| Typhoon ASR | STT per thailandese | — | — | Non pertinente |
| Speechify, Rime, Google "Live"/TTS | **Sintesi vocale** | — | — | Non sono trascrittori |
| Gemini audio in ingresso | Trascrizione via chat multimodale | Quota gratuita | — | Escluso (§0, e non passa dal router) |

## 4. Visione

Candidati con ingresso immagini **dichiarato nel catalogo** **[C]** (non verificato che l'endpoint lo accetti **[T] da fare**):

| Candidato | Provider | Nota |
|---|---|---|
| `@cf/google/gemma-4-26b-a4b-it` | Cloudflare | Visione abilitata via override locale (il catalogo la segnava assente) |
| `@cf/meta/llama-3.2-11b-vision-instruct` | Cloudflare | Stessa quota di neuroni |
| `@cf/mistralai/mistral-small-3.1-24b-instruct` | Cloudflare | Visione dichiarata |
| `@cf/moondream/moondream3.1-9B-A2B` | Cloudflare | Modello piccolo |
| `@cf/qwen/qwen3.8-27b` | Cloudflare | Visione dichiarata |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | NVIDIA NIM | Valutazione soltanto |
| `glm-4.6v-flash` | Zhipu (open.bigmodel.cn) | Gratuito, ma server in Cina: dati personali fuori dal SEE |
| Modelli Gemini | Google | Esclusi (§0) |

Almeno due candidati ci sono, **ma quasi tutti condividono la stessa quota di Cloudflare**: la ridondanza vera è debole.

## 5. Scrittura e revisione

Candidati raggiungibili senza pagamento:
- **Cloudflare** (neuroni condivisi): gpt-oss-120b, gpt-oss-20b, Gemma 4 26B, Qwen3.8-27B, GLM-4.7-Flash.
- **OVH** accesso anonimo (2 req/min per IP e per modello; Qwen3.8-27B tra gli 11 modelli del router **[C]**; dati "non conservati né condivisi", ospitato in Europa **[D]**).
- **NVIDIA NIM** (40 req/min; nemotron-3-super-120b, gpt-oss-20b, ecc.): solo valutazione, dati usabili da NVIDIA.
- **Mistral** piano gratuito: allowance dell'account, addestramento sui dati salvo opt-out.

La **revisione** non userà Cloudflare (tua regola): candidati OVH o NVIDIA per le prove, Mistral small come terza opzione.

Cloudflare: "non usa il Customer Content di Workers AI per addestrare modelli" e lo tiene solo il tempo necessario **[D]**; la revisione umana non è menzionata.

## 6. Classificazione dei provider (categoria richiesta)

| Provider | Categoria | Motivo / dato chiave |
|---|---|---|
| **Cloudflare** | Gratuito senza carta, ricorrente | 10.000 neuroni/giorno, reset 00:00 UTC; niente addebito oltre soglia **[D]**; carta non richiesta per il piano gratuito **[I]** |
| **OVH** (anonimo) | Gratuito senza carta, **con restrizioni** | 2 req/min per IP; nessun contratto per l'uso anonimo; con la rete della scuola/azienda l'IP è condiviso. Chiavi autenticate richiedono un metodo di pagamento **[D]** |
| **Wit.ai** | Gratuito senza carta, restrizioni sui dati | Licenza a Meta: solo test sintetico |
| **Mistral** | Gratuito (richiesta di verifica del telefono da confermare), con addestramento sui dati salvo opt-out | Quota mensile non ufficialmente quantificata |
| **NVIDIA NIM** | Gratuito per valutazione, non produzione | Limiti non pubblicati, prompt possono servire ai prodotti NVIDIA |
| **Google AI Studio** | Gratuito con restrizione geografica | SEE: solo servizi a pagamento (§0) → **escluso** |
| **Groq** | Gratuito, bloccato dal PC | Rimosso su tua decisione |
| **Cohere, OpenRouter, ModelScope** | Bloccati dal gateway Tenaris | Esclusi su questo PC |
| **OpenRouter** (se fosse raggiungibile) | Gratuito con limite 50 richieste/giorno (1.000 dopo un acquisto da 10 $) | Comunque inadatto |
| **Zhipu/Z.ai** | Gratuito, dati in Cina | Escluso per i dati reali; ammesso solo per audio/immagini sintetici |
| **ElectronHub, Inferbase, router9, ACLIDE, Kilo, Requesty, Airforce, AI Horde, Logfare e simili** | Crediti ricorrenti minimi o accesso gratuito senza contratto; rivenditori/aggregatori con termini sui dati non verificati | Non analizzati a fondo in questa passata (§8); **non per dati reali** finché non si leggono le loro condizioni. AI Horde: lavoratori volontari, nessuna riservatezza |
| **Typhoon, SEA-LION** | Modelli per thailandese/sud-est asiatico | Non pertinenti |
| **Hugging Face, LongCat, Speechify, Moondream** | Crediti mensili minimi (Moondream 5 $/mese condivisi, HF simile) o solo TTS | Non principali |

## 7. Carico: 20 h/settimana (87 h/mese; 100 h conservativo) — calcolo, non misura

STT con solo Cloudflare: 20 h = 1.200 min × 46,63 = **55.956 neuroni/settimana** (80% dei 70.000 settimanali); il martedì (360 min = 16.787 neuroni) supera da solo il tetto giornaliero di 10.000. Capacità massima: 214 min di audio al giorno.

| Configurazione | Neuroni Cloudflare/settimana | Giorno di picco | Arretrato |
|---|---|---|---|
| A. Tutto su Cloudflare | ~75.445 su 70.000 (108%) | Martedì ben oltre 10.000 | Sì: fino a 4,4 h di audio e 18 h di scrittura; foto mai elaborate |
| **B. STT su OVH anonimo; scrittura e foto su Cloudflare** | ~19.489 (28%) *(derivato: A meno STT)* | Martedì ~5.800 (60%) | Nessuno, con ampio margine; **dipende da OVH** |
| C. STT su Cloudflare fino al limite, resto su OVH | ~10.000/giorno | Lunedì–giovedì | Martedì e mercoledì parzialmente su OVH |
| D. Solo Mistral Voxtral come riserva | — | — | Copre ~27 h/mese su 87: solo emergenza **[I]** |

Capacità di OVH anonimo: 2 req/min × segmenti da 10 min = 20 min di audio al minuto, cioè la lezione da 6 h si trasmette in circa 18 minuti **[calcolo]**. Il collo di bottiglia è il rischio che l'IP condiviso della rete (eduroam, VPN, azienda) esaurisca le 2 richieste/min.

## 8. Limiti di questo lavoro

- Non è stato eseguito nessun test di qualità: WER, formule, scrittura a mano, qualità degli appunti sono tutti **da misurare**.
- Non ho letto le condizioni di OVH per l'uso anonimo (Appendix 10 delle Public Cloud Special Conditions), di NVIDIA (API Trial Terms), di Mistral per il piano gratuito e di Cloudflare per Workers AI nel testo contrattuale. Per Cloudflare ho letto la pagina "data usage", non il contratto.
- Circa 28 provider minori del catalogo sono classificati solo dall'etichetta di quota del router, non dai loro termini.
- Il confronto tra catalogo live e installato è solo di conteggio (475/56 contro 451/43), non modello per modello.

## 9. Proposta provvisoria (non definitiva, nulla è testato)

| Agente | Principale | Riserva | Dati reali ammessi? |
|---|---|---|---|
| Audio | Cloudflare `@cf/openai/whisper-large-v3-turbo` | OVH `whisper-large-v3` (anonimo); Wit.ai solo test | Cloudflare: probabile, dopo lettura del contratto. OVH: no finché non c'è copertura contrattuale |
| Vision | Cloudflare `@cf/google/gemma-4-26b-a4b-it` | Cloudflare `llama-3.2-11b-vision`, `mistral-small-3.1-24b` | Come sopra |
| Writing | Cloudflare `@cf/openai/gpt-oss-120b` | Cloudflare gpt-oss-20b, Gemma 4 26B; OVH Qwen3.8-27B | Come sopra |
| Quality | OVH (anonimo), solo se la scrittura non ha esaurito Cloudflare | NVIDIA NIM (prove), Mistral small | **No** per ora |

Architettura: interfaccia astratta `SttProvider / VisionProvider / WriterProvider / ReviewProvider`, un registro dei provider (`config/providers.json`) e la politica "deny by default" già presente; ogni provider passa dal router, tranne Wit.ai e (in caso di necessità) eventuali provider senza integrazione, che richiedono un adattatore. Gli elementi testati realmente: nessuno.
