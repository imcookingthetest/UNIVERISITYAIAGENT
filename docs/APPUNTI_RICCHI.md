# Appunti ricchi (Fase 2) — modello dati, tipi di blocco, validazione, grafici, diagrammi, esportazione

Codice: `app/backend/universityagent/richnotes.py` (modelli, validazione, grafici, diagrammi, Markdown), `notes.py` (Note Applier),
`app/desktop/src/RichNote.tsx` (resa), `app/desktop/src/styles/app.css` (classi `.rn-*`, solo di componente).

## Modello dati

Un blocco degli appunti (`notes_blocks`) ha sempre `markdown` (testo, oppure testo **derivato** dagli elementi) e, dalla migrazione 8,
`elements_json`:

- `NULL` → blocco di solo testo (tutti i blocchi esistenti e quelli scritti dall'utente). Funziona esattamente come prima.
- lista JSON → elementi tipizzati e **già validati**. `markdown` è la versione testuale (`to_markdown`), usata per esportazione,
  revisione di qualità, ricerca e contesto del Writing Agent.

Il Writing Agent propone operazioni (`NoteOp`) con `markdown` **oppure** `elements`. Solo il Note Applier le scrive e valida ogni elemento
da solo: un elemento non valido viene **scartato e segnalato** (`dropped_elements` nel risultato e nel registro), gli altri restano.
Se tutti gli elementi di un'operazione sono scartati e non c'è testo, l'operazione è rifiutata. Limiti: 60 elementi per operazione,
200 per blocco.

## Tipi di elemento supportati (14)

| `type` | Contenuto | Regole principali |
|---|---|---|
| `paragraph` | testo con Markdown/`$…$` | senza HTML; testo ripulito da caratteri di controllo |
| `heading` | sottotitolo (max 160) | compare nell'indice laterale |
| `definition` | `term`, `text` | evidenziata |
| `equation` | `latex`, `label`, `explanation` | LaTeX validato (sotto) |
| `derivation` | `steps[]` (1–30) con `latex`, `comment` | resa passo per passo; nel registro formule conta l'ultimo passo |
| `worked_example` | `problem`, `steps[]` (1–20), `result` | |
| `graph` | `series[]` (1–6), assi, `basis`, `sources`, `caption` | vedi Grafici |
| `diagram` | `nodes[]` (1–40), `edges[]` (0–80), `basis`, `sources` | vedi Diagrammi |
| `table` | `columns` (1–8), `rows` (1–40) | |
| `emphasis` | `kind` important/exam/warning/hint, `attribution` professor/slide/assistant, `at` | `professor` **richiede** un istante (`at`) che cada nella lezione trascritta |
| `quotation` | `text`, `speaker`, `at` | istante obbligatorio; il testo deve comparire nella trascrizione vicino a `at` (almeno l'80% delle parole entro ±90 s), altrimenti scartata |
| `sources` | `refs[]` | `t:MM:SS`, `img:N`, `doc:N/parte`; cliccabili |
| `summary` | `points[]` (1–12) | |
| `uncertainty` | `text`, `reason` | evidenzia ciò che non è sicuro; entra nei "dubbi aperti" del contesto |

Una dichiarazione non verificabile non può passare per fatto: un'enfasi "del professore" senza istante, o una citazione che non
compare nella trascrizione, **non vengono salvate**.

## LaTeX

`clean_latex`: toglie i delimitatori (`$$`, `\[ \]`, `\( \)`, `$`), rifiuta formule vuote o oltre 1500 caratteri, `$` interno, parentesi graffe
non bilanciate e i comandi che non sono matematica (`\input`, `\include`, `\write`, `\def`, `\newcommand`, `\href`, `\url`,
`\includegraphics`, `\html…`, `\style`, `\class`, `\id`, `\data`, …). KaTeX nell'interfaccia usa le stesse formule: nessun HTML arbitrario.

## Grafici

- Nessun codice scritto dal modello viene eseguito. Una serie è `points` (valori) oppure `expression`: una **espressione** `y(x)` compilata da
  un valutatore proprio sull'AST (nessun `eval`/`exec`), con soli: numeri, `x`, `pi`, `e`, `+ − × ÷ ^`, e le funzioni `sin cos tan exp log ln
  sqrt abs sinh cosh tanh atan asin acos log10` con un argomento. Profondità massima 25, lunghezza massima 200, calcolo in `float`.
- Il backend **campiona** l'espressione (241 punti) e salva i punti: il grafico non dipende da codice a runtime. Almeno l'80% dei punti deve essere
  definito; valori oltre 1e9 diventano "indefiniti" (interruzioni della curva).
- `basis`: `illustrative` (default) | `lecture_data` | `lecture_formula`. Senza `sources` un grafico non può dichiararsi "dalla lezione":
  torna `illustrative`. I grafici illustrativi sono **etichettati come tali** nell'interfaccia e nell'esportazione.
- Interfaccia (SVG): zoom con la rotella, trascinamento per spostare, pulsante di ripristino, passaggio del mouse con valori, legenda per
  nascondere/mostrare le serie. Le formule hanno "ispeziona" (mostra il sorgente LaTeX) e "Copy LaTeX".

## Diagrammi

Nodi e archi (`from`/`to`), `layout` calcolato nel backend (a livelli, deterministico): archi bidirezionali sfalsati di 9 px, etichette degli archi
con coordinate proprie. Selezione di un nodo evidenzia i collegamenti. Stessa regola `basis`/`sources` dei grafici.

## Esportazione Markdown

- `GET /sessions/{sid}/export-bundle` → `{markdown, assets}`; `POST /sessions/{sid}/export-file` scrive `notes.md` e la cartella `notes_assets/`
  con un **SVG statico** per ogni grafico e diagramma. Nel `.md` esportato il grafico è `![titolo](notes_assets/<blocco>g<N>.svg)` seguito
  dall'etichetta "Illustrative – not lecture data" o "From the lecture" e dalla didascalia; i diagrammi allo stesso modo (`…d<N>.svg`).
  Il testo derivato salvato nel database (`markdown`, usato da revisione e contesto) non usa file: ha una **tabella di 9 campioni** per i
  grafici e un elenco `A → B (etichetta)` per i diagrammi, quindi resta leggibile anche senza immagini.
- Formule: `$…$`/`$$…$$` (LaTeX). Le fonti restano come testo (`t:03:10`, `img:5`, `doc:2/slide 12`). I nomi degli asset sono
  `[\w-]+.svg`; non c'è nessun percorso esterno.
- Pulsante **Save .md** dell'app: scrive il file e la cartella `<nome>_assets/` accanto, riscrivendo i link; accetta solo nomi di asset di
  quella forma (`electron/main.cjs`).
- **Fallback PNG (Fase 3)**: accanto a ogni SVG viene scritto `…g<N>.png` / `…d<N>.png` (disegnato con Pillow, `rasterize.py`, scala 2) e nel `.md`
  compare il link `[PNG version](…)`. Se Pillow non è disponibile resta solo l'SVG.
- **Cartella autosufficiente (Fase 3)**: le foto citate (`img:N`) sono copiate come `photo_<id>.<ext>` nella cartella assets e inserite
  nella sezione `## Photographs` con percorso relativo; le fonti dei blocchi non coperte da un elemento `sources` sono aggiunte in coda al
  blocco. `export-bundle` restituisce `assets` (SVG, testo) e `binary_assets` (PNG e foto, base64); `export-file` scrive entrambi.
  Save .md accetta solo nomi di asset in whitelist. Nessun link rotto: percorsi sempre relativi a `<nome>_assets/`.

## Modifica e correzione (Fase 3)

- **Modifica strutturata**: `PUT /sessions/{sid}/blocks/{bid}/elements` valida **tutti** gli elementi (tutto o niente: 422 con
  `{message, errors}` per elemento, nulla viene salvato), scrive `elements_json`, deriva il Markdown, blocca il blocco (`origin='user'`,
  `locked=1`) e registra `user_edit_elements` nello storico (`notes_log`). L'editor (`ElementsEditor.tsx`) ha un modulo per ognuno dei 14
  tipi, aggiunta/spostamento/eliminazione, autosalvataggio (800 ms), annulla/ripeti.
- La modifica di **testo** di un blocco strutturato risponde 409 finché non c'è `flatten=true` (conferma esplicita nell'interfaccia): niente
  appiattimento silenzioso.
- Dopo una modifica dell'utente il Note Applier rifiuta le modifiche degli agenti su quel blocco (invariato); lo storico mostra la modifica.
- Un `append` a un blocco di solo testo avvolge il vecchio testo in un elemento `paragraph`. Una correzione del Quality/Correction con testo
  semplice rende il blocco solo testo.

## Foto (Fase 3)

Flusso: file/incolla/trascina/Ctrl+Shift+P → `img_<us>__<nome>.<ext>` in archivio → in attesa `staged` (10 s: sostituibile/rimovibile,
"Analyze now" o STOP la inviano subito) → task `vision:img:<id>` → descrizione/formule/parti incerte → contesto → Writing Agent → note
(`img:N`). Foto già inviate: modifica rifiutata con HTTP 409 (l'interfaccia spiega che è già in analisi). Con quota esaurita la foto resta e
viene analizzata più tardi ("waiting for quota"). Il pannello mostra miniatura, nome, orario, stato, errore, "Try again", sezioni che la citano.

## Limiti noti

- La qualità con cui i modelli reali useranno questi elementi (prompt del Writing Agent, riscritto in Fase 3) e la qualità della lettura
  delle foto (Vision) **non sono state misurate**: nessuna chiamata a provider in Fasi 2 e 3. In attesa di validazione con provider reale.
- Le fonti `doc:` mostrano solo il riferimento al documento.
- Nessuna esportazione PDF.
- Verifica in app reale con provider simulati; il selettore file nativo di "Replace" non è stato esercitato (409 testato via API).