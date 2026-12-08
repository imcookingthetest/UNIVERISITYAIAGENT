# Design system dell'interfaccia (Fase 4)

Interfaccia solo inglese; questa documentazione è in italiano. Tutto il CSS è in `app/desktop/src/styles/`, importato in ordine da `app.css`.

## Livelli (10)

| # | File | Contenuto |
|---|------|-----------|
| 1 | `tokens.css` | Palette (bg `#08090b`, superfici `#111317` `#171a20` `#1d222a`, testo `#f5f6f7` `#a4a9b2` `#8b929e`, accento cobalto `#3f6df0`, verde/ambra/rosso smorzati), scala tipografica (11,5 / 13 / 14 / 16 / 18 / 24 / 32 / 40 px), spaziatura a 8 px (`--s-*`), raggi (`--r-xs` 8 … `--r-xl` 24, `--r-pill`), easing e durate. |
| 2 | `base.css` | Reset, body senza scroll, scrollbar, utility (`.row`, `.stack`, `.muted`, `.spacer`, `.sr-only`). |
| 3 | `shell.css` | Griglia `.shell` a 100vh, sidebar, topbar con `.status-pill`, `.route`, `.page` (unico contenitore di scroll delle pagine). |
| 4 | `shell.css` | Navigazione: `.nav-item` con voce attiva a tinta piena e contorno sottile (nessuna barra laterale), profilo in basso, sidebar comprimibile. |
| 5 | `components.css` | Card, bottoni a pillola, campi, badge, segmented, switch, tabelle, modale (`.modal-body` scorre da sola), toast, dropzone, skeleton. |
| 6 | `pages.css` | Home, Courses, My Notes, Activity, Settings. |
| 7 | `lesson.css` | Spazio di lavoro della lezione: barra superiore, tre aree, trascrizione, canvas note, Agent Activity Center, chat. |
| 8 | `notes.css` | Note ricche (14 tipi di blocco), editor, foto, KaTeX, tipografia di lettura. |
| 9 | `app.css` | Solo `@import`. |
| 10 | `motion.css` | Keyframes e regole di movimento; `prefers-reduced-motion` e `data-motion="reduced"`. |

I nomi di classe storici (`.card`, `.btn`, `.badge`, `.block`, `.rn-*`, `.ee-*`, `.photo-*`) sono stati mantenuti: i componenti esistenti ereditano il nuovo aspetto senza essere riscritti.

## Regole

- Pulsante primario = pillola cobalto; `.btn.light` = pillola bianca. Bordi sottili, nessuna ombra sulle card.
- Effetto vetro (`backdrop-filter`) solo su elementi flottanti: topbar della lezione, pill di stato, modale, toast.
- Scroll: `body` non scorre mai. `.main` è colonna flex con `min-height:0`; `.page` è l'unico contenitore di scroll delle pagine; nella lezione scorrono solo i pannelli (`.panel-scroll`, `.chat-list`, `.right-col`). Nessun margine negativo né posizionamento assoluto per il layout.
- Animazioni: solo CSS (transition/transform/opacity/stroke-dashoffset), nessuna libreria. Quelle "vive" (anello REC, onda, bordi della pipeline, punto di stato) partono solo con attività reale (registrazione in corso, task `running`).
- Aeonik Pro (tipografia di riferimento) non è disponibile: si usa Inter Variable.

## Agenti e utilizzo nella lezione (passata con le skill)

- **Dieci entità** (`AgentCenter.tsx`, correzione Fase 4): Orchestrator (hub centrale), Audio, Vision, Document, Context, Writing, Note Applier, Quality, Correction, Assistant (chat). Ognuna ha un glifo disegnato (forma diversa), una tinta e una firma di movimento (barre, iride, pagina, tre cerchi in rotazione, penna, timbro, lente, mirino, orbita, fumetto).
- **Layout a hub**: l'Orchestrator sta al centro (disco da 79 px), i nove agenti su una corona; ogni nodo è un vero `<button>` (anello compreso 50–53 px a 1280–1920 px di larghezza, 63–68 px sotto 1100 px; il corpo dell'orbe dentro l'anello è circa 38 px). I raggi (`.spoke`) sono disegnati in SVG sotto i bottoni, posizionati in percentuale. Inclinazione 3D solo CSS e statica (`perspective`, `rotateX(12deg)` sul palco, `rotateX(-12deg)` sui nodi): nessuna libreria 3D, nessun WebGL.
- **Anello segmentato**: un segmento per task dell'agente, dal più vecchio al più recente (verde fatto, blu in corso, ambra in attesa, rosso fallito); per l'Orchestrator l'anello somma tutti i task della lezione per stato. Il testo "Ring: …" nella scheda lo spiega.
- **Passaggi di consegne reali**: il backend li ricava dalle relazioni tra task (`parent_id` tra tipi diversi; `audio:<sid>:<lo>-<hi>` ↔ chiave `stt:<sid>:<hi>`) e li espone in `/trace` (`handoffs`). Il frontend li disegna soltanto: nessun pacchetto senza passaggio reale, nessun traffico permanente. Il pacchetto riporta origine, destinazione, id dei task, contenuto, ora e stato (riga "Last hand-off"). I passaggi che coinvolgono l'Orchestrator (richiesta di chiusura sessione, finalizzazione) usano un solo tratto.
- **Eccezione al "solo accento cobalto"**: la tinta identitaria degli agenti sta nell'intervallo freddo 190–325 e non entra mai nei colori di stato (verde ok, ambra attesa, rosso errore). L'Orchestrator è neutro. La tinta colora solo glifo e disco.
- **Stato**: anello (`processing` tratteggiato e rotante, `waiting` puntinato ambra, `active` cobalto, `completed` verde, `failed` rosso, `disabled` neutro tratteggiato) più un segno di forma (spunta, punto esclamativo, cerchio barrato per disabilitato, numero in coda), così lo stato non dipende dal solo colore.
- **Etichette e raggi dell'hub**: l'etichetta del nodo è un riquadro a fondo pieno (`.hub-label`), non un alone di testo, così un raggio non attraversa le lettere. L'SVG dei raggi è spostato di `translateZ(-10px)` nel palco 3D, dietro ai nodi: senza questo, la metà alta di ogni nodo (girato per guardare lo schermo) finiva dietro al piano dei raggi e un raggio compariva sopra il glifo.
- **Movimento fuori dall'hub**: solo `transform` e `opacity`. Lo scheletro (`.skeleton::after`) scorre con `translateX`; l'evidenziazione di un blocco di appunti appena aggiornato (`.lb.upd::before`) sfuma in `opacity`. Restano per scelta transizioni di `grid-template-columns` (barra laterale e pannelli della lezione, solo su clic) e di `width` su barre alte pochi pixel; elencate in `reports/FASE4_CORREZIONE_REPORT.md`, sezione 13b.
- **Navigazione di Settings stretta**: sotto 1060 px la navigazione è una griglia a celle uguali (`auto-fit`, minimo 190 px), non una fila a capo.
- **Elementi non disponibili**: niente `opacity` sull'intera scheda (il testo scendeva sotto 4,5:1); bordo tratteggiato, sfondo trasparente e testo `--text-2`, con la spiegazione nel testo.
- **Movimento = evento reale**: la firma di un agente parte solo mentre un suo task è `running` (Audio: anche mentre registra). Un bordo scorre solo se un passaggio di consegne reale (task figlio con `parent_id`) su quel bordo ha un figlio `running`. Un pacchetto percorre il tragitto una sola volta quando compare un passaggio nuovo; il tragitto è un'illustrazione della rotta, i tempi non sono misurati. Gli estremi del passaggio (origine e destinazione) si evidenziano per 2,4 s con un contorno statico, anche con movimento ridotto.
- **Accessibilità**: `role="status"` nascosto che cambia solo a un passaggio nuovo (niente `aria-live` su testi che cambiano ogni secondo); anello di focus separato dalla selezione (contorno pieno 1,6 px); i nodi formano un `radiogroup` (ruolo `radio`, `aria-checked`) con un solo punto di sosta per Tab (roving tabindex) e frecce, Home e End per spostarsi e selezionare, anche nella striscia compressa; l'avanzamento di Audio sta nel nome accessibile del nodo. `Modal` (`ui.tsx`) porta il focus dentro (primo pulsante delle azioni), trattiene Tab, chiude con Escape e restituisce il focus a chi l'ha aperta. I campi hanno un contorno di focus pieno (`--focus`), non solo il bordo. Lo stato aperto/chiuso della pipeline resta in `sessionStorage` (`ua.agentCenter.open`) quando si lascia e si rientra nella lezione.
- **Contrasto misurato** (correzione Fase 4, script CDP su colori calcolati, soglia WCAG AA 4,5:1 per testo normale): trovati e corretti il pulsante Stop (`.btn.danger`, bianco su `--rec` = 3,33:1 → fondo `#d2433f`, 4,55:1) e il testo `.faint` sulla scheda profilo selezionata (4,26:1 → `--text-2`). Dopo la correzione 0 testi sotto soglia nelle schermate misurate (lezione, Home, My Notes, Activity, Settings: Providers, Models, Usage). Le tracce grafiche non sono testo e non rientrano in questa misura.
- **Token** `--edge` (`tokens.css`): tratti di grafica significativa (bordi della pipeline, tracce di avanzamento), circa 3,4:1 sulle superfici.
- **Model usage** (`UsagePanel.tsx`): somme sui `provider_calls` salvati (un record per tentativo). Token solo se il provider li riporta ("Measured"), altrimenti "Not reported"; chiamate del provider finto contate a parte; Neurons (Cloudflare) separati da richieste e token (Gemini): mai sommati; il grafico delle durate compare solo con almeno 2 chiamate reali con tempo.
- **Impostazioni (correzione Fase 4)**: `screens/AgentsConfig.tsx` (profili Best Settings / Previous recommended / Cloudflare only / Custom, interruttore e catena principale+riserve per agente, solo modelli compatibili, riordino, limiti per agente, componenti di sistema con motivo, validazione dal backend e avviso prima di salvare una configurazione che impedirebbe di generare appunti), `screens/UsageDashboard.tsx` (Cloudflare Neurons, Gemini per modello con limiti RPM/TPM/RPD modificabili, ultime chiamate), `gate.ts` (motivo preciso della protezione di fatturazione Gemini), `styles/config.css`. Una scheda profilo selezionata non sovrascrive mai Custom in silenzio.
- **Lingua**: i campi `notes` dei modelli in `config/app_providers.json` che compaiono nell'editor ("Limitations") sono ora in inglese (erano in italiano: difetto trovato e corretto nella correzione Fase 4).

## Preferenze locali

Profilo e preferenze stanno in `localStorage` del renderer (chiave `ua.profile.v1`), applicate come attributi su `<html>`: `data-density`, `data-motion`, `data-notes`. Nessun account, nessun cloud. Gestione in `src/prefs.ts`.

## Schermate e file

- `App.tsx` shell + routing (`routes.ts`). Home, Courses (+ dettaglio), NotesLibrary, Activity, Settings in `src/screens/`.
- `screens/Lesson.tsx` (Setup + workspace live), `AgentCenter.tsx` (hub a 10 nodi), `UsagePanel.tsx` (utilizzo modelli della lezione), `ChatPanel.tsx` (assistente), `courseUi.tsx` (modali corso), `screens/AgentsConfig.tsx`, `screens/UsageDashboard.tsx`, `gate.ts`.
- Backend a supporto: `overview.py` (`/overview`, `/activity`, `/notes-library`), `chat.py` (chat come task `chat` della coda esistente), `/materials/{id}/preview`, `/sessions/{sid}/level`, `/usage` (con `limit`), `GET/PUT /config/agents` e `POST /config/agents/validate`, `PUT /providers/{name}/enabled`, `PUT/DELETE /models/{provider}/{model}/limits`; migrazione DB 10 (`chat_messages`, `materials.added_at`) e 11 (un record per tentativo in `provider_calls`: `attempt`, `seq`, `http_status`, `usage_source`, `total_tokens`, `retry_after`). Le consegne tra agenti non hanno colonne proprie: derivano da `tasks.parent_id`/`source_refs`.
