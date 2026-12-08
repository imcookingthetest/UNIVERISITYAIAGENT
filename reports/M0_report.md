# Report M0 — verifica dei provider

Generato il 2026-12-01 19:57.

## Risultati dell'installazione (2026-12-01)

| # | Cosa è emerso | Come è stato verificato | Effetto | Intervento |
|---|---|---|---|---|
| 1 | **`api.groq.com` è bloccato dal filtro aziendale** (Tenaris Secure Web Gateway, lista di blocco aziendale) | Due richieste da PowerShell (una senza chiave, una con chiave finta), entrambe HTTP 403 con pagina di blocco | Groq non è provabile né utilizzabile da questo PC | Groq disattivato per regola; nessun tentativo di aggiramento |
| 2 | Cloudflare, Wit.ai, PyPI, npm, GitHub e nodejs.org rispondono | Richieste senza credenziali | Le altre prove sono possibili | — |
| 3 | Un router appena installato attiva da solo 7 provider senza chiave (aihorde, aisense, halx, keenable, kilo, ovh, parallel) | Log di avvio e database | Dati inviabili a servizi non approvati | Elenco chiuso: attivi solo 4 modelli Cloudflare; resta così anche dopo il riavvio |
| 4 | Nel catalogo del router Gemma 4 su Cloudflare risulta senza visione | Database e codice di instradamento | Le richieste con immagini non avrebbero raggiunto il modello scelto | Impostazione locale che abilita la visione; da confermare con la prima chiamata reale |
| 5 | Il router raggruppa lo stesso modello offerto da provider diversi e può passare dall'uno all'altro | Lettura del codice, non osservato | Corregge il piano: "modello fissato" non garantisce il provider se due provider attivi hanno lo stesso modello | Gli script scartano le risposte dal provider sbagliato; su un PC con Groq vanno separati i gruppi |
| 6 | Il router non inoltra `reasoning_effort` a Cloudflare né i tempi parola per parola alla trascrizione | Lettura del codice | Ragionamento di Gemma non regolabile; solo tempi per frase | Misurare i token |
| 7 | Whisper turbo su Cloudflare è configurato nella modalità che inoltra lingua e glossario | Catalogo del router e codice | Chiude un dubbio del piano | Confrontare con e senza glossario |
| 8 | Il modulo database del router non si è installato al primo tentativo | Log di npm | Router non avviabile | Secondo tentativo riuscito |

Versioni fissate: Python 3.12.10, Node 24.22.3, FreeLLMAPI v0.16.57 (commit `3871379c`).
Materiale di prova: voce sintetica di Windows (solo inglese) con distanza **simulata**, immagini generate al computer.

## Stato dei provider

| Provider | Su questo PC | Chiamate riuscite | Chiamate fallite | Note |
|---|---|---|---|---|
| cloudflare | attivo | 0 | 0 |  |
| groq | disattivato | 0 | 0 | api.groq.com bloccato dal filtro aziendale (verificato il 2026-12-01). Non aggirare. |
| wit | attivo | 0 | 0 |  |

## Trascrizione

Lingua principale: inglese. La voce sintetica è più facile di un docente reale: contano soprattutto le righe con voce reale.

_Non misurato._

### Errori e termini mancati

_Non misurato._

### Silenzio (frasi inventate)

_Non misurato._

### Durata dei segmenti e glossario

_Non misurato._

## Scrittura degli appunti

I controlli sono automatici: la qualità didattica va letta nei file in `results/notes/`.

_Non misurato._

## Immagini

Le immagini sintetiche sono più facili di foto vere di lavagne e appunti.

_Non misurato._

## Consumi effettivi

I token sono quelli dichiarati dal provider. I neuroni sono **calcolati** con le tariffe pubblicate; il valore reale è quello della dashboard Cloudflare.

_Non misurato._

### Neuroni: calcolo contro dashboard (giorni UTC)

_Non misurato._

## Latenza (ms)

_Non misurato._

## Limiti realmente incontrati

_Non misurato._

### Intestazioni di quota (ultime)

_Non misurato._

## Compatibilità con FreeLLMAPI

_Non misurato._

## Simulazione del carico (20 ore a settimana)

È un calcolo, non una misura delle quote.
Foto: 20 per giorno di lezione (caso pesante), 2000+1000 token (ipotesi).
Scrittura: 27800+13000 token per ora (ipotesi). Per Gemma si usano gli stessi volumi.
Limiti: Cloudflare 10.000 neuroni al giorno; Groq 8 ore di audio e 200.000 token al giorno per modello. Il rinnovo giornaliero senza riporto è un'ipotesi. La revisione è esclusa (usa solo quota avanzata).

### A. Groq disponibile (PC o rete senza blocco)

| Sett. | Giorno | Ore | Audio Groq | Token scrittura Groq | Neuroni Cloudflare | Arretrato audio (h) | Arretrato appunti (h) | Foto in coda |
|---|---|---|---|---|---|---|---|---|
| 1 | Lunedì | 2 | 26% | 81600 | 909 | 0.0 | 0.0 | 0 |
| 1 | Martedì | 6 | 79% | 180000 | 1874 | 0.0 | 0.0 | 0 |
| 1 | Mercoledì | 5 | 66% | 180000 | 1266 | 0.0 | 0.0 | 0 |
| 1 | Giovedì | 3 | 39% | 122400 | 909 | 0.0 | 0.0 | 0 |
| 1 | Venerdì | 4 | 52% | 163200 | 909 | 0.0 | 0.0 | 0 |
| 1 | Sabato | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |
| 1 | Domenica | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |
| 2 | Lunedì | 2 | 26% | 81600 | 909 | 0.0 | 0.0 | 0 |
| 2 | Martedì | 6 | 79% | 180000 | 1874 | 0.0 | 0.0 | 0 |
| 2 | Mercoledì | 5 | 66% | 180000 | 1266 | 0.0 | 0.0 | 0 |
| 2 | Giovedì | 3 | 39% | 122400 | 909 | 0.0 | 0.0 | 0 |
| 2 | Venerdì | 4 | 52% | 163200 | 909 | 0.0 | 0.0 | 0 |
| 2 | Sabato | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |
| 2 | Domenica | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |

### B. Questo PC: Groq bloccato, solo Cloudflare

| Sett. | Giorno | Ore | Audio Groq | Token scrittura Groq | Neuroni Cloudflare | Arretrato audio (h) | Arretrato appunti (h) | Foto in coda |
|---|---|---|---|---|---|---|---|---|
| 1 | Lunedì | 2 | — | — | 7999 | 0.0 | 0.0 | 0 |
| 1 | Martedì | 6 | — | — | 10000 | 2.6 | 6.0 | 20 |
| 1 | Mercoledì | 5 | — | — | 10000 | 4.2 | 11.0 | 40 |
| 1 | Giovedì | 3 | — | — | 10000 | 3.8 | 14.0 | 60 |
| 1 | Venerdì | 4 | — | — | 10000 | 4.4 | 18.0 | 80 |
| 1 | Sabato | 0 | — | — | 10000 | 1.0 | 18.0 | 80 |
| 1 | Domenica | 0 | — | — | 10000 | 0.0 | 6.3 | 80 |
| 2 | Lunedì | 2 | — | — | 10000 | 0.0 | 1.5 | 100 |
| 2 | Martedì | 6 | — | — | 10000 | 2.6 | 7.5 | 120 |
| 2 | Mercoledì | 5 | — | — | 10000 | 4.2 | 12.5 | 140 |
| 2 | Giovedì | 3 | — | — | 10000 | 3.8 | 15.5 | 160 |
| 2 | Venerdì | 4 | — | — | 10000 | 4.4 | 19.5 | 180 |
| 2 | Sabato | 0 | — | — | 10000 | 1.0 | 19.5 | 180 |
| 2 | Domenica | 0 | — | — | 10000 | 0.0 | 7.8 | 180 |

Senza Groq servono circa **75.445 neuroni a settimana** contro 70.000 gratuiti (108%).
