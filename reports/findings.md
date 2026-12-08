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
