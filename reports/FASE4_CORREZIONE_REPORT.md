# Fase 4 – Correzione: agenti reali multi-provider, configurazione modelli e completamento visivo

Data: 4 dicembre 2026. Durante questa fase **non è stata fatta nessuna chiamata a provider esterni e non è stata consumata nessuna quota**: Electron è stato lanciato con cartella dati isolata (`scratchpad\ua6`, mai il database vero), provider finti (`UA_ALLOW_MOCK=1`), keyring nullo, proxy HTTP/HTTPS morto e dati solo sintetici. Il database reale e l'app Electron dell'utente già in esecuzione non sono stati toccati.

Legenda (come richiesto): **Implementato** = codice scritto · **Verificato localmente** = eseguito sull'app/test reali del progetto, senza provider esterni · **Provato con mock** = esercitato con provider finti · **Verificato con provider reale** = esito reale di Cloudflare o Gemini · **Non verificato**.

**Nessun punto di questo report è "Verificato con provider reale" in questa fase.** I benchmark reali del 2 dicembre 2026 (`reports/BENCHMARK_PROVIDER.md`) restano la sola base reale per le classificazioni dei modelli (Cloudflare e Gemini); non sono stati rieseguiti.

## 1. Confronto tra quanto completato prima e quanto restava

Fonte del "prima": `reports/FASE4_REPORT.md` (3 dicembre) e il suo elenco di cose non esercitate.

| Voce | Stato prima | Stato ora |
|---|---|---|
| Rimozione allegato dalla chat | Non esercitata nell'interfaccia | Verificato localmente (clic reale del mouse in Electron isolato). Il test ha anche mostrato il messaggio previsto quando la foto è già stata inviata ad analisi ("stays in the lesson photos"). Un clic CDP senza movimento preventivo del mouse non è arrivato al pulsante: è una particolarità del pilota di test, non un difetto dell'app (con movimento del mouse il clic funziona). |
| Incolla immagine nella chat | Non esercitata | Provato con mock: evento `paste` sintetico con un vero `File` PNG (il gestore blocca il comportamento predefinito, allega, e l'allegato si rimuove). **Non verificato** il percorso con la clipboard reale di Windows: non ho scritto sulla clipboard dell'utente. |
| Trascinamento di una foto nella chat | Verificato (fase 4) | Riverificato localmente con un file reale su disco: l'allegato compare. |
| "Clear conversation" | Non esercitata | Verificato localmente: dialogo di conferma, messaggi a 0, toast "Conversation cleared". |
| Invio chat e risposta | Verificato (mock) | Riverificato: "Received · queued" → "Processing" → "Answered" in 6,7 s, risposta marcata test (provider finto). |
| "Try again" su messaggio chat fallito | Non esercitata | **Non verificato nell'interfaccia**: con provider finti la chat non fallisce naturalmente e non ho forzato lo stato. Coperto dai test backend (`test_phase4`: chat in attesa, nessun provider + retry). |
| Retry di un task agente | Non premuto | Verificato localmente con un **fallimento forzato a mano** nel database isolato (task `stt` portato a `failed` mentre girava): il nodo Audio mostra "Failed" e "Retry task #1"; con clic reale il task è tornato in coda ed è terminato (provider finto). Il fallimento non è naturale e va letto così. |
| Difetto trovato mentre verificavo il retry | – | Un task fallito *prima* di uno riuscito dello stesso agente non offriva più il pulsante Retry (lo stato dell'agente non era "failed"): il blocco di trascrizione perso restava senza via d'uscita dall'interfaccia. Corretto: il pulsante compare ogni volta che esiste un task fallito, con la frase "failed earlier and stays failed until it is retried". |
| Navigazione da tastiera | Solo Tab con anello visibile | Verificato localmente con eventi tastiera reali CDP: un solo punto di sosta per Tab, frecce tra i nodi, **Home/End aggiunti** (mancavano), Tab esce dal gruppo; anello di focus pieno 1,6 px. |
| Movimento ridotto | Verificato (data-motion) | Riverificato con `prefers-reduced-motion: reduce` emulato: 0 animazioni in esecuzione mentre due agenti sono in "Processing"; senza movimento ridotto 36 animazioni (vedi punto 14). |
| Ridimensionamento finestra | CDP su 6 dimensioni | Rifatto per la lezione e per tre sezioni di Settings a 1440×900, 1280×720, 1024×700, 900×640: nessun overflow orizzontale, `body` mai scorrevole. È emulazione del viewport, **non** ridimensionamento nativo della finestra Electron. |
| Prestazioni animazioni | Non giudicate | Misurate (punto 14). |
| Contrasto | Non misurato, "a vista" | Misurato con rapporto WCAG sui colori calcolati: due difetti trovati e corretti (punto 14). |
| Migrazione DB 10 sul database reale | Non applicata | Resta non applicata. Aggiunta la migrazione 11; entrambe si applicano al prossimo avvio dell'app dell'utente con backup automatico (vedi punto 17). |
| Lingua dell'interfaccia | – | Difetto nuovo trovato: 8 campi `notes` dei modelli in `config/app_providers.json` comparivano **in italiano** nell'editor ("Limitations"). Tradotti in inglese; riverificato: 0 frasi italiane nelle 9 sezioni di Settings. |
| Skill (frontend-stack, Taste, Impeccable, Emil, ui-reviewer) | Parziale | Vedi punto 13: stato onesto skill per skill. |

## 2. Integrazione del provider Gemini

- **Implementato.** Gemini è un provider di prima classe accanto a Cloudflare, nello stesso registro (`config/app_providers.json`, `registry.py`) con gli identificatori e i limiti per modello letti dal progetto AI Studio dell'utente (test `test_gemini_registry_ids_and_limits_match_the_user_project`). Nessun identificatore modello inventato; le classificazioni del benchmark (superato / fallito / non valutato / instabile) sono conservate e mostrate nell'editor.
- **Cloudflare e Gemini lavorano insieme.** Interruttore per provider in Settings → AI providers ("Providers in use"); spegnere un provider non cancella la credenziale. Ogni agente sceglie i propri modelli, anche di provider diversi nella stessa sessione (test `test_different_agents_use_different_providers_in_the_same_session`).
- **Protezione di fatturazione conservata.** Il cancello Gemini resta chiuso per difetto (fail-closed) e si apre solo con la dichiarazione dell'utente in Settings (valida 30 giorni, legata all'impronta della chiave). L'interruttore **non** lo apre (test `test_provider_switch_never_opens_the_billing_gate_and_keeps_the_credential`). Con cancello chiuso o incerto l'interfaccia dice il motivo preciso (`gate.ts`): dichiarazione mancante, nessuna chiave, chiave cambiata, dichiarazione scaduta, stato illeggibile. Non ho aperto il cancello e non so in che stato sia nell'ambiente reale dell'utente.
- **Nessun fallback a pagamento**; nessun piano a pagamento.
- Stato: Implementato · Provato con mock · **Non verificato con Gemini reale** (nessuna chiamata a Gemini in questa fase).

## 3. Gestione delle quote Cloudflare e Gemini

- **Cloudflare**: Neurons come prima (azzeramento 00:00 UTC, tetto, riserva delle richieste in volo). Separati da Gemini.
- **Gemini, per modello**: RPM, TPM e RPD da registro, usati all'80 % (margine di sicurezza); modificabili dall'utente in Settings → Usage and quotas e ripristinabili (test `test_model_limits_are_editable_and_enforced_with_the_80_percent_margin`). Il giorno Gemini si azzera a mezzanotte del Pacifico, non a UTC (test dedicato).
- **Contabilità per tentativo**: ogni tentativo è una riga in `provider_calls` con numero di tentativo, esito HTTP, origine dei token e `retry_after` (migrazione 11; un retry conta come richiesta). I token non vengono mai inventati: se il provider non li riporta compare "Not reported" (test `test_every_attempt_is_a_row_with_attempt_http_status_and_honest_token_source`).
- **429**: pausa solo di quel modello, rispetto di `Retry-After`, backoff esponenziale limitato, mai cicli (test). **503**: registrato, pausa del modello, passaggio solo al modello di riserva configurato (test).
- **Limite giornaliero per agente**: l'agente attende invece di fallire (test). Nota: il conteggio del limite per agente parte dalle 00:00 UTC per qualunque provider (vedi punto 17).
- La registrazione audio non si ferma mai per quota o errore di provider: i task aspettano in coda.
- Stato: Implementato · Provato con mock (test `test_phase5`, 20 test) · **Non verificato con provider reale**.

## 4. Controlli di attivazione degli agenti

- **Implementato e verificato localmente nell'interfaccia** (Settings → Models and agents, `AgentsConfig.tsx`): interruttore per agente opzionale (Vision e gli altri facoltativi); Orchestrator, Context Manager e Note Applier sono "Always on" con il motivo scritto; Audio e Writing sono "Required" (modello cambiabile, non spegnibili) perché senza di loro non nascono appunti.
- Spegnere un agente opzionale rimuove i suoi task dalla coda (test `test_turning_off_optional_agents_removes_their_tasks`).
- **Avviso prima del salvataggio** quando la configurazione impedirebbe di generare appunti: l'editor mostra in giallo, per ogni agente, quali modelli non possono girare adesso e perché (nello screenshot: chiave mancante e cancello Gemini chiuso); il backend rifiuta con 409 e chiede conferma esplicita (test `test_custom_needs_acknowledgement_for_warnings_then_persists_across_restart`). Verificato anche nell'interfaccia: il dialogo "Apply this configuration?" separa "What will stop" da "Things to know" e offre "Go back" / "Apply anyway".

## 5. Selezione dei modelli e fallback

- Per agente: modello principale + riserve in ordine, riordinabili con frecce; "Add a model…" elenca solo modelli compatibili con il tipo di ingresso (audio / testo / immagine); duplicati, modelli bocciati e agenti obbligatori spenti sono rifiutati (test `test_custom_rejects_incompatible_failed_duplicate_and_required_off`).
- Precedenza: catena Custom per agente > catena per agente del profilo > catena per stadio del profilo > catene di stadio.
- Il modello non viene mai sostituito in silenzio: il testo nell'editor lo dichiara e la scheda dell'agente mostra modello, riserva e il motivo per cui il principale non può girare.
- Limiti per agente (quota massima giornaliera in %, richieste massime al giorno) con valori di default visibili.
- Provato con mock; **non verificato con provider reali**.

## 6. Profilo Best Settings

- **Implementato**: profilo "Best Settings" (predefinito), derivato dal benchmark del 2 dicembre; assegnazioni conformi alla tabella richiesta (test `test_best_settings_assignments_match_the_requested_table` e `test_every_best_settings_model_exists_and_was_tested_for_its_task`). Restano selezionabili "Previous recommended" (Cloudflare + Gemini) e "Cloudflare only", e sono ripristinabili in qualsiasi momento.
- Scegliere un profilo pronto non cancella né sovrascrive Custom (test `test_custom_choice_is_never_replaced_silently`); la schermata lo dice.
- Qualità reale dei modelli di Best Settings **non rimisurata** in questa fase (nessun nuovo benchmark, come da regola).

## 7. Persistenza del profilo Custom

- **Implementato**: Custom è salvato nelle preferenze locali (`custom_routing`), sopravvive al riavvio (test con riavvio simulato) e non richiede credenziali nel file. Se non c'è nulla di salvato la scheda "Custom" è disattivata e lo dice ("Nothing saved yet").
- **Verificato localmente nell'interfaccia reale** (Electron isolato, provider finti): spengo l'agente Assistant → "Save as Custom and use" → compare il dialogo "Apply this configuration?" con "What will stop" ("Assistant off: The chat in the lesson will not answer") e "Things to know" → "Apply anyway" → toast "Saved as Custom and in use". Chiuso Electron e riavviato sulla stessa cartella dati: Custom è ancora "In use" e Assistant è ancora spento. Scegliendo poi Best Settings, Custom resta selezionabile e non viene toccato (Assistant torna acceso con Best Settings); scegliendo di nuovo Custom la mia scelta ritorna (Assistant spento). La scheda disattivata "Nothing saved yet" prima del primo salvataggio è visibile nello screenshot.

## 8. Passaggi di consegne reali tra agenti

- **Implementato**: il backend ricava i passaggi dalle relazioni reali tra task (`parent_id` tra tipi diversi e `audio:<sid>:<lo>-<hi>` ↔ chiave `stt:<sid>:<hi>`) ed espone in `/trace` origine, destinazione, id dei task, contenuto, ora e stato. Il frontend li disegna e basta (test `test_handoffs_come_from_real_task_relations_produced_by_the_orchestrator`, `test_no_handoff_without_a_real_relation`).
- **Verificato localmente con provider finti in Electron reale**: durante una lezione avviata dall'interfaccia (audio da file sintetico, task creati dall'Orchestrator vero) il registro (`scratchpad\live6\live_log.json`) mostra "Audio → Writing · task #1 → #2" (Running → Completed), "Audio → Writing · task #3 → #4", e "Orchestrator → Orchestrator · Session close request · task #6 → #8" (Waiting for provider → Running → Completed). **Nessun passaggio è stato inserito a mano.** L'unico intervento manuale su dati è il fallimento forzato di un task per provare il pulsante Retry (punto 1): non è un passaggio di consegne.
- Con provider reali: **Non verificato**.

## 9. Visualizzazione dell'Orchestrator

- **Implementato e visto in Electron**: l'Orchestrator è l'hub centrale (disco 79 px); i nove agenti stanno su una corona; ogni nodo è un `<button>` di 50–53 px (anello compreso) a 1280–1920 px di larghezza e 63–68 px sotto 1100 px (misurato). Il corpo dell'orbe dentro l'anello è circa 38 px: se per "48 px" si intende il solo disco, a 1280–1920 px non è raggiunto; se si intende il nodo cliccabile con il suo anello, sì.
- Anello segmentato con significato (un segmento per task, dal più vecchio; verde fatto, blu in corso, ambra in attesa, rosso fallito) e testo che lo spiega nella scheda.
- Riga "Last hand-off" con origine, destinazione, id dei task, contenuto, ora, stato. Nessun traffico finto permanente: a riposo non gira nessuna animazione.
- Il pacchetto percorre il raggio solo per un passaggio reale e nuovo; il tragitto è un'illustrazione, non un tempo misurato.

## 10. Componenti 3D o ispirati al 3D

- **Implementato**: 3D solo CSS e statico (`perspective`, inclinazione `rotateX(12deg)` del palco, `rotateX(-12deg)` sui nodi, pavimento e raggi con profondità). **Non usato** Three.js, WebGL né librerie 3D: era facoltativo e avrebbe aggiunto peso e un contesto GPU per un guadagno estetico che non ho potuto misurare sul tuo hardware. Verificato localmente a vista e come prestazioni (punto 14).

## 11. Dashboard unificata di utilizzo e richieste

- **Implementato** (`UsageDashboard.tsx` + `/usage`): Cloudflare in Neurons (usati/tetto, misurati, stimati, riservati, rimanenti, per modello e per agente); Gemini in richieste e token per modello con limiti RPM/TPM/RPD e margine; ultime chiamate con tentativo, esito, origine dei token. Neurons e token non sono mai sommati.
- Verificato localmente a vista su dati vuoti (0 chiamate): i contatori a zero, "Not reported" per i token, "No Cloudflare call today", e per Gemini il blocco "billing protection" con il motivo preciso e il pulsante "Open AI providers".
- **Non verificato con dati Gemini reali**: l'uso Gemini mostrato in questa fase è solo di test; non affermo che l'uso Gemini sia verificato.

## 12. Integrazione della chat

- **Verificato localmente con mock**: il messaggio crea un vero task `chat`, passa per l'Orchestrator, usa la catena dell'agente `assistant` (modello e riserve scelti in Settings), registra la chiamata in `provider_calls`, aggiorna il nodo Assistant e mostra la risposta con il modello (o l'etichetta "Test answer" se è un provider finto). Stati osservati: "Received · queued" → "Processing" → "Answered" (6,7 s con ritardo finto di 4 s).
- Non verificato con un modello reale; "Try again" su messaggio fallito non esercitato nell'interfaccia (punto 1).

## 13. Coordinamento delle skill

Stato onesto, skill per skill. Lo stato di quelle non installate non è inventato.

| Skill | Stato |
|---|---|
| `frontend-stack:frontend-stack` (router) | Caricata ed applicata come indicazione di processo: lavoro di cambio su UI di prodotto → guida `frontend-design`, supporto Impeccable/Emil, revisione finale `ui-reviewer`. |
| `frontend-design:frontend-design` | **Non installata** in questa sessione (non compare nell'elenco delle skill): nessuna decisione di prodotto attribuibile a lei. Le decisioni di UI di prodotto sono mie, nel perimetro del design system esistente (`docs/UI_DESIGN_SYSTEM.md`). |
| `taste-skill:design-taste-frontend` (Taste) | Installata, ma il router la assegna a pagine di marketing e il progetto ha già un sistema: non usata come guida. Il controllo "anti-modello" è stato fatto attraverso l'agente ui-reviewer. Nessuna direzione artistica nuova imposta. |
| `ui-ux-pro-max` | **Non installata**: nessuna ricerca di pattern da questa skill. |
| `impeccable:impeccable` | Caricata; **il suo lanciatore (`impeccable context`/`detect`) non è stato eseguito**: scarica e lancia un eseguibile di terze parti, escluso dalle regole del progetto. Critica fatta solo come testo: lettura delle regole della skill, più le mie misure reali (contrasto, tastiera, movimento ridotto, dimensioni, overflow). Il rilevatore automatico di Impeccable non è stato eseguito. Non è stato creato DESIGN.md né un secondo sistema di token. |
| `emil:animation-performance` | Applicata: revisione del CSS del movimento dell'hub e misura in Electron (punto 14). |
| `frontend-stack:ui-reviewer` | Eseguito (agente in sola lettura, nessuna modifica ai file, nessun eseguibile lanciato, nessuna rete): 20 rilievi (3 alti, 11 medi, 6 bassi), da codice, screenshot e rapporti di contrasto calcolati a mano. Cosa ho corretto e cosa no: sezione 13b. Dichiarato dallo stesso revisore: passate saltate = `audit`/`detect` di Impeccable (vietate) e passata anti-modello/identità (fuori perimetro); nessuna cattura dell'hub a 900 px o inferiore né della striscia compressa. |

## 13b. Rilievi del revisore UI e azioni

Verificati da me sul codice prima di correggere: i rilievi sono stati trattati come ipotesi, non come fatti. Uno era in parte superato (il revisore ha letto `--muted` in `config.css`, che avevo già sostituito con `--text-2`; la sua osservazione che `--muted` non esiste nel progetto era però corretta e ha confermato la sostituzione).

**Corretti e verificati in Electron** (provider finti):

- *Alto* – `Modal` dichiarava `role="dialog"` ma non gestiva il focus: ora il focus entra nella finestra (sul primo pulsante delle azioni, "Go back"), Tab resta dentro, Escape chiude e il focus torna al pulsante che l'aveva aperta. Provato: dopo "Save as Custom and use" il focus è su "Go back"; tre Tab restano nella finestra; dopo Escape il focus è di nuovo su "Save as Custom and use".
- *Alto* – "Remove" su una chiave API cancellava subito, senza conferma e con errori non gestiti: ora c'è una finestra di conferma ("Keep the key" / "Remove key") e gli errori di `deleteSecret`, `closeGate` e `confirmPlan` mostrano un avviso. **Non provato nell'interfaccia** (nell'ambiente isolato non c'è nessuna chiave salvata e non ne ho inserite); verificato solo con `tsc` e a codice.
- *Alto* – il tooltip `title={p.status}` mostrava testo italiano del config: tolto. Aggiunto un test (`test_every_model_note_shown_in_the_interface_is_english`) che fallisce se una nota modello contiene parole italiane comuni. Le catture precedenti con l'italiano erano anteriori alla traduzione, come sospettava il revisore. Anche tre messaggi del backend dicevano "Agents & models" mentre la voce di menu è "Models and agents": allineati.
- *Medio* – Context e Note Applier mostravano "Processing" e animavano per tutta la chiamata del modello di Writing: sono passi deterministici senza fase propria nel backend, quindi non si animano più; la scheda dice "Runs inside Writing task #n; no separate task of its own".
- *Medio* – `.ac-last.fresh` spostava il contenuto sotto di 12 px a ogni passaggio e usava un margine negativo: ora l'evidenziazione è un `box-shadow` esterno, senza spostamenti.
- *Medio* – contrasto di `--text-3` su superfici tinte/al passaggio del mouse (circa 4,2:1): `--text-3` portato da `#7c838f` a `#8b929e` (circa 5:1); scheda profilo selezionata e hand-off recente usano `--text-2`.
- *Medio* – campi di testo senza indicatore di focus oltre al bordo (circa 2:1): aggiunto contorno pieno `--focus` su `:focus-visible`; il contorno della scheda profilo usa lo stesso colore.
- *Medio* – ruoli ARIA incoerenti: il selettore dei profili prometteva `radio` senza frecce → ora gruppo di pulsanti con `aria-pressed`; i nodi dell'hub (frecce che selezionano e spostano il focus) → ora `radiogroup`/`radio` con `aria-checked`, anche nella striscia compressa, che prima aveva dieci punti di sosta Tab e nessuna freccia.
- *Medio* – la percentuale di Audio stava in una `progressbar` dentro un `<button>` (invisibile alle tecnologie assistive): ora è nel nome accessibile del nodo.
- *Medio* – i pulsanti "Move earlier/later" disabilitati facevano perdere il focus: ora `aria-disabled`, con messaggio vocale "… is now backup 1".
- *Medio* – barre di avanzamento dell'uso senza nome accessibile e tabella scorrevole non raggiungibile da tastiera: aggiunti nome (`label`) e `tabIndex`/`role="region"`.
- *Medio* – le modifiche non salvate nell'editor andavano perse cambiando sezione di Settings: ora restano (provato: spengo Assistant, vado in "AI providers", torno: Assistant ancora spento e "Unsaved changes" presente). Bug mio trovato durante la prova: la prima versione le cancellava all'avvio del componente; corretto.
- *Medio* – con i dati non ancora caricati i provider risultavano "Switched on, but no key is stored": ora "Loading the provider state…" (o l'errore).
- *Medio* – il muro di sette avvisi sopra l'editor: ora una riga "7 things to know about this setup" che si apre a richiesta (`<details>`); l'icona del callout non si schiaccia più; la barra Save/Discard resta visibile (sticky) mentre si scorrono gli agenti (visto nello screenshot).
- *Basso* – "Orchestrator → Orchestrator" sembrava un errore: ora "Orchestrator · internal step" (senza pacchetto, come prima); testo lungo non tagliato nella scheda agente (`overflow-wrap`); `transition: all` su `.chip` sostituito da proprietà esplicite; `applyPrefs()` ora parte prima del primo paint (prima il movimento ridotto del sistema valeva solo dopo il montaggio).

**Corretti in un secondo giro** (su richiesta dell'utente, dopo la prima consegna; provati in Electron isolato con provider finti, dati `ua6`):

- *Etichette dei nodi attraversate dai raggi*: l'etichetta (`.hub-label`) aveva solo un alone di testo; ora è un riquadro a fondo pieno (`var(--bg)`, padding 1×6 px, raggio 6 px), quindi un raggio o l'anello del pavimento non tagliano più le lettere. Visto negli screenshot: "Orchestrator", "Correction", "Quality" erano attraversate, ora no. Scoperto nella stessa prova un difetto vicino, non segnalato dal revisore: nel palco 3D inclinato la metà alta di ogni nodo (girato per guardare lo schermo) sta dietro al piano dei raggi, quindi un raggio veniva disegnato sopra il glifo (visibile sull'occhio di Vision). Corretto spostando l'SVG dei raggi di `translateZ(-10px)` (trasformazione statica, nulla si muove): ora i raggi finiscono sul bordo del disco.
- *Stato `disabled` senza forma*: aggiunto un segno di forma, un cerchio barrato (`.cue.off`) nell'angolo in alto a destra come i segni di errore/completato; ora disabilitato non dipende più dalla sola tinta o dall'anello tratteggiato. Provato spegnendo Vision dal profilo Custom nell'app isolata: il nodo mostra il segno e la scheda dice "Disabled / Turned off in Settings".
- *Animazioni non su `transform`/`opacity` fuori dall'hub*: `shimmer` dello scheletro non anima più `background-position` (che ridisegnava il blocco a ogni fotogramma, in loop): ora un riflesso scorre con `transform: translateX` su uno pseudo-elemento. `flash` (evidenziazione di un blocco di appunti appena aggiornato) non anima più `background`/`box-shadow` con un margine negativo di 12 px: ora uno pseudo-elemento dietro al blocco sfuma in `opacity`; provato su un aggiornamento reale degli appunti (provider finti) con animazione `flash` attiva e riquadro a `rgba(63,109,240,.14)`. Eliminati i keyframes `flow` e `glow`, mai usati. Lo scheletro è provato solo con un elemento `.skeleton` creato per l'occasione (nessuna schermata reale era in caricamento): l'animazione `shimmer` è `infinite` su `::after`, il contenitore ha `overflow: hidden` e la `transform` misurata passa da −320 px a +122 px e torna (tre campioni distinti su quattro in 1,4 s). **Non verificato** l'aspetto visivo su una schermata reale in caricamento.
- *Navigazione di Settings sotto 1060 px*: la fila a capo irregolare è diventata una griglia a celle uguali (`repeat(auto-fit, minmax(190px, 1fr))`). A 1000 px: 3 righe × 3 colonne allineate, 9 voci, nessuno scorrimento orizzontale (misurato e visto nello screenshot `1000x760_settings-nav_grid.png`); a 1280 px resta la colonna verticale.
- *Scheda Custom disattivata*: non è più attenuata al 45 %; è tratteggiata, senza sfondo, con testo `--text-2` (misurato `rgb(164,169,178)`, opacità 1). Il testo del backend dice ora cosa fare ("Nothing saved yet: change a setup below and choose Save as Custom and use to create it"): prima rimandava a "open Models and agents" mentre l'utente era già lì.
- *Contrasto della lezione rimisurato* dopo tutti i ritocchi (compreso `--text-3`, i riquadri delle etichette e il segno nuovo): 33 testi, 0 sotto soglia; stesso risultato su Home (20), My Notes (16), Activity (13), Settings: Providers (18), Models (29), Usage (29).

**Non corretti** (dichiarati, e perché):

- Nome di classe `.seg` condiviso tra l'anello SVG dell'hub e il controllo segmentato globale (innocuo oggi: i selettori sono separati da `.orb-body`).
- Transizioni di layout che ho **lasciato di proposito**: `grid-template-columns` di `.shell` (apertura/chiusura della barra laterale) e di `.ws-body` (chiusura dei pannelli della lezione), 320 ms, avviate solo da un clic dell'utente; e `width` di `.progress > div`, `.hub-progress i` e `.meter > div`, barre alte 3–8 px aggiornate ogni qualche secondo (il misuratore audio ogni 100 ms, ma largo pochi pixel di layout). Convertirle richiede di ridisegnare lo scorrimento dei pannelli e di cambiare il markup delle barre; il costo reale misurato resta 61 fps, ma **non l'ho misurato** su hardware modesto.
- Il pacchetto dell'hub anima `offset-distance` (1,1 s, solo per un passaggio reale): Chromium non lo compone sempre sul thread del compositore; lasciato perché breve e raro.
- Celle della striscia compressa di circa 27–33 px (sopra il minimo WCAG 2.2 AA di 24 px ma sotto i 50 px dell'hub): non misurate in Electron.

## 14. Revisione di accessibilità e prestazioni

Misure in Electron isolato (Chromium di Electron su questa macchina di sviluppo; **non** su un portatile Windows ordinario):

- **Tastiera**: un solo punto di sosta per Tab sull'hub (roving tabindex), frecce/Home/End spostano e selezionano, Tab esce; anello di focus pieno 1,6 px `rgb(127,157,255)`; verificato con eventi tastiera CDP.
- **Movimento ridotto**: con `prefers-reduced-motion: reduce` 0 animazioni in esecuzione anche con due agenti in "Processing" (stato leggibile da testo e forma, non dal solo movimento).
- **Animazioni**: 36 animazioni attive al picco con due agenti in elaborazione: 21 transizioni `transform`, 6 pulsazioni `opacity`, 5 barre `transform`, 1 `spin`, 1 `ring` (`transform`+`opacity`) e 2 transizioni SVG `fill` (solo ridisegno, senza layout). Nessun `transition: all` nelle regole dell'hub; nessuna animazione di `width`/`height`/`top`/`left`. L'unico movimento non su `transform`/`opacity` è il pacchetto (`offset-distance`), che dura 1,1 s ed esiste solo per un passaggio reale. Le animazioni di elementi SVG girano sul thread principale: costo proporzionale al numero di agenti in elaborazione (al massimo pochi). Frequenza di fotogrammi misurata con `requestAnimationFrame` durante il movimento: 61 fps. A riposo: nessuna animazione.
- **Contrasto** (rapporto WCAG sui colori calcolati, soglia 4,5:1 per testo normale): trovati e corretti il pulsante Stop (bianco su `--rec` = 3,33:1 → fondo `#d2433f`, 4,55:1) e il testo secondario nella scheda profilo selezionata (4,26:1 → `--text-2`). Dopo la correzione 0 testi sotto soglia su lezione, Home, My Notes, Activity, Settings (Providers, Models, Usage). Dopo il ritocco finale di `--text-3` (da `#7c838f` a `#8b929e`, voce del revisore) la misura è stata ripetuta su Home, My Notes, Activity e Settings (Providers, Models, Usage): ancora 0 sotto soglia; la schermata della lezione, non rimisurata in quel giro, è stata rimisurata nel secondo giro di correzioni (sezione 13b): 33 testi, 0 sotto soglia. Non misurato il contrasto di icone e tracce grafiche, né i testi in stati non raggiunti durante la prova (per esempio l'evidenziazione "fresh" dell'ultimo hand-off, corretta a codice).
- **Dimensioni e overflow**: nessun overflow orizzontale a 1440×900, 1280×720, 1024×700, 900×640 sulla lezione (compressa ed espansa) e su Providers, Models, Usage; sotto circa 940 px la lezione passa alle schede.
- **Non verificato**: prestazioni su hardware modesto, GPU debole o Windows con effetti ridotti; lettori di schermo reali (NVDA/Narrator); finestra Electron ridimensionata nativamente.

## 15. Screenshot dell'applicazione Electron reale

In `reports/fase4b_screenshots/` (Electron isolato, provider finti):

- `lesson_hub_expanded.png` – lezione con l'hub, l'ultimo passaggio reale e la scheda Audio
- `1440x900_lesson.png` – lezione con pipeline compressa
- `1440x900_settings-AI providers.png` – interruttori dei provider e protezione di fatturazione
- `1440x900_settings-Models and agents.png` – profili (Best Settings in uso, Custom disattivato)
- `settings_agents_chain_editor.png` – catene per agente, motivi per cui un modello non può girare ora, limiti
- `1440x900_settings-Usage and quotas.png`, `settings_usage_dashboard.png` – dashboard di utilizzo
- `chat_answer_selected_model.png` – chat con risposta marcata come test
- `lesson_hub_disabled_cue.png` (secondo giro) – hub con etichette su riquadro pieno, raggi dietro i nodi e Vision disabilitato dal profilo Custom (segno cerchio barrato)
- `1000x760_settings-nav_grid.png` (secondo giro) – navigazione di Settings a 1000 px: griglia 3×3, scheda Custom in uso

Gli screenshot di Fase 4 restano in `reports/fase4_screenshots/`. Il movimento non è giudicabile da immagini statiche: vedi le misure al punto 14.

## 16. Build e regressione in locale

| Controllo | Esito |
|---|---|
| `pytest` backend completo, esecuzione intermedia (prima della traduzione del config) | 190 passed, 1 warning, 439,75 s |
| `pytest` backend completo, seconda esecuzione intermedia | **2 failed**, 188 passed (`test_custom_needs_acknowledgement_for_warnings_then_persists_across_restart`, `test_model_limits_are_editable_and_enforced_with_the_80_percent_margin`): `PermissionError: [WinError 5]` in `os.replace` di `prefs.json` |
| Causa e correzione | Difetto reale di robustezza su Windows, intermittente: un lettore di `prefs.json` (il gateway lo rilegge a ogni chiamata, senza lucchetto) o un antivirus/indicizzatore tenevano il file aperto mentre `Prefs.set` lo sostituiva. Corretto in `prefs.py`: la lettura sta sotto lo stesso lucchetto della scrittura e `os.replace` riprova fino a 8 volte con attese brevi. Non ho una prova deterministica del difetto: l'ho visto in 1 esecuzione su 4 e non l'ho riprodotto a comando. |
| `pytest` backend completo, esecuzione finale (dopo correzione di `prefs.py`, traduzione del config e nuovo test) | **191 passed**, 1 warning, 436,40 s |
| Secondo giro di correzioni (testo della scheda Custom in `registry.py`, CSS, segno `off`, navigazione di Settings): `tsc --noEmit`, `vite build`, poi `pytest` backend completo | `tsc` 0 errori; build ok; **191 passed**, 1 warning, 225,17 s |
| `tsc --noEmit` | nessun errore (rieseguito dopo l'ultima modifica) |
| `vite build` | OK (rieseguito dopo l'ultima modifica) |
| Test unitari frontend | **non esistono** nel progetto: non eseguiti |
| Chiamate a provider reali | zero |
| Migrazione 11 | additiva, idempotente, conserva le righe (test `test_migration_11_is_additive_idempotent_and_keeps_rows`) |

## 17. Limitazioni residue

1. **Nessun provider reale verificato in questa fase** (né Cloudflare né Gemini): comportamento di quota, 429/503, token Gemini e qualità dei modelli di Best Settings restano da provare con uso reale, con l'utente che apre il cancello Gemini. Non l'ho aperto io e non posso farlo.
2. 3D solo CSS statico; niente Three.js/WebGL.
3. Il pacchetto che percorre il raggio è un'illustrazione del percorso; i tempi dei passaggi non sono misurati (solo gli istanti di creazione e fine dei task).
4. Sono mostrati solo i passaggi derivabili da relazioni reali tra task; Context Manager e Note Applier, che non hanno task propri, seguono i task Writing/Correction.
5. Incolla immagine provata con evento sintetico, non con la clipboard di Windows; "Try again" della chat non esercitato nell'interfaccia; Retry di un task provato con fallimento forzato nel database isolato.
6. Ridimensionamento provato per emulazione del viewport, non con la finestra nativa.
7. Contrasto misurato solo sui testi; nessun lettore di schermo provato; prestazioni misurate solo su questa macchina.
8. Il limite giornaliero per agente conta dalle 00:00 UTC per qualunque provider (anche Gemini, il cui giorno finisce a mezzanotte del Pacifico). È un tetto scelto dall'utente, non una quota del provider.
9. La priorità della coda è mostrata in sola lettura (non modificabile dall'utente).
10. I modelli Gemma serviti da Gemini sono solo testo e non valutati nel benchmark; i modelli Gemini 3 Flash preview e simili restano "Not evaluated".
11. `UA_MOCK_DELAY_S` e `UA_AUDIO_FILE` sono manopole solo di sviluppo, attive solo con `UA_ALLOW_MOCK=1`; servono a osservare l'interfaccia con provider finti.
12. **L'app Electron dell'utente già in esecuzione ha ancora il codice vecchio.** Al prossimo avvio verranno applicate le migrazioni 10 e 11 al database reale, con backup automatico `backups/*_pre-migration.db`. Conviene avviarla a nessuna registrazione in corso. Non le ho applicate io.
13. Restano da ruotare a mano le credenziali esposte in precedenza, come già indicato.
14. Skill non installate (`frontend-design`, `ui-ux-pro-max`) e rilevatore di Impeccable non eseguito (punto 13).
