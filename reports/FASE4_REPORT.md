# Fase 4 – Redesign premium dell'interfaccia desktop

Data: 3 dicembre 2026. Nessuna chiamata a provider esterni, nessuna quota consumata: Electron lanciato con cartella dati isolata (`UA_DATA_DIR`), provider finti (`UA_ALLOW_MOCK=1`), keyring nullo e proxy HTTP/HTTPS morto. Dati solo sintetici. Gli screenshot sono in `reports/fase4_screenshots/` (21 file).

Legenda: **Implementato** (codice scritto) · **Verificato visivamente** (visto in Electron reale) · **Verificato funzionalmente** (interazione eseguita) · **Parziale** · **Non implementato**.

Nota del 4 dicembre 2026: questo report descrive lo stato del 3 dicembre. Le voci "non esercitate" qui sotto (rimozione allegato, incolla, Clear, retry, tastiera, prestazioni, contrasto) e la visualizzazione agenti a pipeline sono state riprese e in parte sostituite dalla correzione descritta in `reports/FASE4_CORREZIONE_REPORT.md` (hub dell'Orchestrator, Gemini e Cloudflare insieme, configurazione agenti e modelli).

## Ricerca di design

La pagina Refero dello stile Revolut è stata letta e tradotta (non copiata): tipografia editoriale, bordi sottili, azioni a pillola, un solo accento. `revolut.com` ha risposto con un controllo anti-bot Cloudflare ("Just a quick security check", 403): non è stato aggirato, quindi il sito reale non è stato ispezionato. Aeonik Pro non è disponibile: usato Inter Variable.

## Risultati di build e regressione

| Controllo | Esito |
|---|---|
| `pytest` backend completo (dopo tutte le modifiche backend) | 170 passed, 1 warning, 328 s |
| `tsc --noEmit` | nessun errore |
| `vite build` | OK |
| Test unitari frontend | **non esistono** nel progetto: non eseguiti |
| Chiamate a provider reali | zero (provider finti) |

## I 13 punti finali

1. **Identità visiva** – Implementato, verificato visivamente. Palette scura monocromatica, accento cobalto, Inter, scala 11,5–40 px, griglia 8 px, raggi 8–24 e pillola.
2. **Design system e token** – Implementato. 10 livelli CSS (vedi `docs/UI_DESIGN_SYSTEM.md`); token in `tokens.css`; classi storiche mantenute.
3. **Schermate ridisegnate** – Home, Courses, dettaglio corso (Overview / Lessons / Materials), My Notes, editor note, Activity, Settings, lezione live: implementate e viste in Electron. Stati vuoti (primo avvio, nessuna nota) verificati visivamente. Nessun corso di prova fisso: il corso "Physics 101 (synthetic)" viene da dati di test creati solo nella cartella isolata. La voce KRR del database reale non è usata come elemento di design.
4. **Navigazione** – Home, Courses, My Notes, Activity, Settings, Current lesson (solo durante la registrazione), Profile in basso. Verificato funzionalmente: tutte le voci cliccate; il profilo apre Settings → Profile.
5. **Workspace della lezione** – Verificato visivamente e funzionalmente con una registrazione reale del microfono (trascrizione finta): barra superiore con REC animato, timer, onda alimentata dal picco reale del microfono (`/sessions/{sid}/level`), Stop con modale, menu "More actions"; tre aree; pannelli laterali comprimibili (provato); sotto 940 px di larghezza del workspace passa a schede (Notes / Transcript & photos / Agents / Assistant). Eseguito lo Stop: la lezione resta "in elaborazione" perché i task visione di prova sono in attesa di quota, e il banner lo dice.
6. **Visualizzazione agenti** – Implementato, verificato visivamente e funzionalmente. Pipeline di 8 nodi con 7 stati, derivata solo dalla coda reale (`/trace`): id task, timestamp, tentativi, coda, errore con pulsante "Retry task #n". Context Manager e Note Applier sono nodi deterministici (non hanno task propri) e seguono i task Writing/Correction: dichiarato nell'interfaccia. Animazioni solo con attività reale. Stato *failed* visto nella lista foto; il nodo Vision mostra "waiting · 2" per i task in attesa. Il pulsante Retry del nodo non è stato premuto.
7. **Chat e allegati foto** – Verificato funzionalmente (mock): invio, stato "Answered", risposta marcata "Test answer"; foto trascinata nella chat → entra nella coda di staging e in Vision → compare nel pannello Photos come "Read / In notes", poi la risposta arriva. Messaggi salvati nel DB per lezione (`chat_messages`). Test backend: flusso, nessun provider + retry, attesa della foto, validazione, clear. **Non esercitati nell'interfaccia**: rimozione allegato, incolla immagine, "Clear conversation", "Try again" su messaggio fallito, risposta con errore reale.
8. **Settings e Profile** – 9 sezioni implementate. Verificato funzionalmente: nome profilo (salvato, riletto dopo reload, visibile in saluto e sidebar), densità compatta, animazioni "Reduced" (durata animazione portata a ~0), ripristino. Non verificati uno per uno gli altri controlli (default course, start page, mic test, ecc.). Funzioni non esistenti dichiarate: tema chiaro, notifiche di sistema Windows, spazio disco, cancellazione dati e backup pianificato sono mostrati come "non disponibili".
9. **Scroll e resize** – Verificato con script CDP su 1280×720, 1366×768, 1440×900, 1920×1080, 1000×700, 900×600: nessun overflow orizzontale, `body` mai scorrevole, scroll solo nei contenitori previsti (Home, Courses, dettaglio, My Notes, editor, Activity, Settings, lezione). Il viewport emulato non è la finestra Electron reale (nessun ridimensionamento nativo): la finestra minima è stata abbassata a 900×600.
10. **Animazioni** – Implementato; reduced-motion e `data-motion` verificati; anello REC, onda, flussi della pipeline, entrata di messaggi/trascrizione/blocchi nuovi (i blocchi aggiornati lampeggiano una volta; nessun effetto macchina da scrivere). L'aspetto del movimento non è giudicabile da screenshot statici: non verificato visivamente.
11. **Screenshot Electron** – 21 file. Copertura delle 12 schermate richieste: Home, Courses, Course details, My Notes, Notes editor (a 1000×700), Live lesson, Agent Activity Center, AI chat panel, Photo workflow, Settings, Profile, Usage and quotas: tutte presenti.
12. **Build e regressione** – vedi tabella sopra.
13. **Limitazioni residue**
    - revolut.com non ispezionato (anti-bot); Aeonik Pro non disponibile.
    - Qualità reale di Vision e della chat non validata: servono provider reali (fuori da questa fase).
    - Migrazione DB 10 non ancora applicata al database reale dell'utente: avviene al prossimo avvio dell'app. Non è stata eseguita sul database reale.
    - Contrasto non misurato con uno strumento; controllo a vista. Navigazione da tastiera: provato solo Tab con anello di focus visibile (`outline` 1,6 px su `rgb(127,157,255)`).
    - A 882 px di altezza la colonna destra della lezione scorre leggermente (Activity Center compresso di default sotto i 1000 px).
    - La modale "Stop" non cita le foto in attesa di quota (solo quelle in staging).
    - Le credenziali esposte in precedenza vanno ancora ruotate a mano dall'utente.

## Modifiche notevoli di questa sessione

Backend: `chat.py`, `overview.py`, endpoint `/overview`, `/activity`, `/notes-library`, `/sessions/{sid}/chat`, `/materials/{id}/preview`, `/sessions/{sid}/level`, `/health` esteso, migrazione 10, `recorder.take_level()`, `tests/test_phase4.py` (6 test). Frontend: nuovo shell e CSS a livelli, `prefs.ts`, `routes.ts`, schermate sopra elencate, `AgentCenter.tsx`, `ChatPanel.tsx`; `Dashboard.tsx` eliminato; `electron/main.cjs` (sfondo `#08090b`, finestra minima 900×600).

## Passata con le skill (3 dicembre 2026)

Dopo l'installazione delle skill, la Fase 4 è stata ripassata con il flusso del prompt (diagnosi, direzione, build, movimento, review). Nessuna chiamata a provider esterni; Electron isolato come prima (dati finti, proxy morto). Screenshot nuovi: `22_agent_orbs_expanded`, `23_agent_strip_collapsed`, `24_handoff_packet_in_flight`, `25_live_1280x720_after_review` (25 file in totale).

### Skill rilevate e come sono state usate

| Skill | Esito |
|---|---|
| `frontend-stack` (router) | Usata: ha assegnato le fasi (Diagnose → Direction → Build → Motion → Review). |
| `impeccable` 4.13.1 | Usata solo come istruzioni testuali: critique (rubric), `craft-floor`. **Il suo launcher non è stato eseguito**: alla prima esecuzione scarica ed esegue un `.exe` da GitHub. Quindi niente rilevatore automatico, niente `shot`, niente `live`. La critique è dichiarata **degradata** (single-context, senza Assessment B). |
| `emil` | Usata `animation-performance` (dal codice). `review-animations` non esiste in questa installazione. Nessuna misura su un portatile lento. |
| `frontend-stack:ui-reviewer` | Usato (sola lettura): 12 rilievi, 1 P0, 5 P1. Corretti sotto. |
| `taste-skill` | Non usata: è per pagine marketing; per UI di prodotto il router assegna la guida ad altre skill. |
| `frontend-design`, `ui-ux-pro-max` | **Non installate** (non nella lista skill): saltate. |

### Cosa è cambiato

- **Agenti come entità** (Parte 6): 9 orbe con glifo, tinta fredda e firma di movimento; anello di stato + segno di forma; riga "Last hand-off" e gruppi di scambi per agente. Verificato visivamente (frame con pacchetto in volo, strip compatta, selezione, stato failed).
- **Scambi reali** (6.2/6.4): solo da task figli con `parent_id`. Per vedere un pacchetto ho **inserito a mano** un task padre/figlio nel DB di test isolato: il pacchetto è reale rispetto alla coda, ma l'evento è stato creato da me per il test, non da un modello.
- **Pannello Model usage** (Parte 8): `UsagePanel.tsx` da `provider_calls`. Nel DB di test tutte le chiamate sono del provider finto, quindi token e latenza reali **non sono stati visti con numeri veri**: viste solo le diciture "Not reported" / "No real model call".
- **Correzioni dalla review**: `aria-live` rimosso (annunciava i secondi ogni secondo), bordo animato solo con figlio `running`, Orchestrator non più "attivo" solo perché si registra, anello di focus separato dalla selezione, frecce tra le orbe, tinte spostate fuori dai colori di stato, contrasto dei bordi (`--edge`), tempi relativi corretti ("7 min ago" invece di "32936 s ago"), Assistant sopra Usage, strip su una riga, Home senza kicker, menu attivo senza barra laterale, "0" non più rosso.
- **Controlli**: `tsc` 0 errori, `vite build` OK, nessun overflow orizzontale e `body` mai scorrevole a 1280×720, 1366×768, 1440×900, 1920×1080 e 900×600 (rifatto dopo le correzioni). Il backend non è stato toccato in questa passata: `pytest` non rieseguito (ultimo esito: 170 passed).

### Limiti dichiarati

- **3D / Three.js (6.3) non implementato**: solo SVG e CSS.
- Review, rilievo 7: l'anello non porta dati segmentati (un segmento per task), l'Orchestrator non è un hub con bordi, le orbe misurano circa 44 px (la review chiedeva ≥48): **non fatto**.
- Home: la riga di 4 statistiche resta (contenuto richiesto dalla Parte 4.1) pur somigliando al modello "metriche eroe" segnalato dalla review.
- Il movimento non è giudicabile da screenshot statici; movimento ridotto e navigazione da tastiera nelle orbe non esercitati in Electron.
- `UsagePanel` e `AgentCenter` interrogano entrambi `/trace` (ogni 4 s e 2 s): duplicazione non rimossa.
- I tempi dei pacchetti illustrano la rotta; non sono misurati.