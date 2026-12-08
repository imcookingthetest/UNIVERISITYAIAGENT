# Fase 2 — Appunti accademici avanzati e ingresso visivo: report (2026-12-02)

Etichette usate per ogni funzione:

- **Implemented** — scritta nel codice.
- **Locally verified** — vista funzionare nell'app Electron reale o su un database reale, **senza** chiamate a provider.
- **Mock tested** — coperta da test offline con provider finti (`MockChat`, `MockStt`), rete chiusa.
- **Awaiting the user's real lecture test** — non provata con modelli reali; richiede la prima lezione reale.

Regola della Parte 9 rispettata: **nessuna** chiamata a Cloudflare, Gemini o altri provider, nessun benchmark nuovo, nessuna lezione sintetica,
nessuna trascrizione di prova, nessun consumo di quota. Nessun miglioramento di qualità dei prompt è dichiarato.

## 1. Chiavi esterne: audit e migrazione — *Implemented, Locally verified (database reale), Mock tested*
Migrazione 6 (`docs/DATABASE.md`): chiavi esterne e indici su `tasks`, `notes_log`, `quality_findings`, `provider_calls`, `events`,
`session_terms`, `usage_ledger`, `usage_reservations`. RESTRICT per i dati di lavoro, SET NULL per i registri d'uso, CASCADE solo per
`session_terms`. Backup automatico prima, `foreign_key_check` prima del COMMIT, `integrity_check` dopo; un orfano in un riferimento
NOT NULL ferma la migrazione senza cambiare nulla. Database reale: integrità `ok`, 0 violazioni, versione 7 (backup in `backups\`).
Le migrazioni 8 e 9 di questa fase **non sono ancora applicate** al database reale: lo saranno al primo avvio dell'app (con backup).

## 2. Riconciliazione storica delle quote Cloudflare — *Implemented, Locally verified, Mock tested*
Importate 71 righe storiche dei benchmark come `origin=benchmark_import` (stima, non misura); tabella `quota_baselines` per il valore
della dashboard. Il consumo usato = misurato + stimato + esterno. Soglie 75/80/85%, reset UTC. **Manca un dato che solo l'utente
ha**: il valore dei Neurons letto oggi sulla dashboard Cloudflare, da inserire in Settings prima della lezione (e conferma del piano
Free). Dettagli: `docs/PROTEZIONI_QUOTE_E_CREDENZIALI.md`.

## 3. Verifica visiva di Settings e dei pannelli — *Locally verified (parziale)*
Verificato nell'app Electron reale (con dati isolati, `UA_DATA_DIR`): Settings con schede Cloudflare e Gemini, stato di blocco, flusso di
riconciliazione, schermata Notes con appunti sintetici. Corretti: badge di stato che tagliava il testo (CSS) e motivi di esclusione in
italiano (ora in inglese). **Non verificato visivamente:** la schermata della lezione in corso (pannello agenti, indicatori di fase,
callout "Waiting for provider quota", **pannello Photos nuovo**): richiede una registrazione reale. I dialoghi nativi (Salva .md,
copia, aggiornamento) non sono stati esercitati.

## 4. Modello dati degli appunti — *Implemented, Mock tested*
`notes_blocks.elements_json` (migrazione 8): `NULL` = solo testo, altrimenti elementi tipizzati validati; `markdown` sempre presente
(derivato). Vedi `docs/APPUNTI_RICCHI.md`.

## 5. Tipi di blocco supportati — *Implemented, Mock tested, Locally verified (resa)*
14 tipi: paragraph, heading, definition, equation, derivation, worked_example, graph, diagram, table, emphasis, quotation, sources,
summary, uncertainty. Validazione elemento per elemento (scartato e segnalato, mai bloccante per gli altri). LaTeX ripulito;
attribuzione al professore solo con istante nella lezione; citazioni verificate sulla trascrizione. 20 test in `test_richnotes.py`.
La resa (KaTeX, grafici, diagrammi, fonti, sezioni comprimibili, indice) è stata vista nell'app Electron reale con appunti sintetici.

## 6. Resa di grafici e diagrammi — *Implemented, Mock tested, Locally verified*
Nessun codice del modello è eseguito: espressioni `y(x)` valutate da un valutatore proprio su AST ammesso, campionate nel backend;
grafici senza fonte restano "illustrativi" e così etichettati. Zoom, trascinamento, passaggio del mouse, legenda per serie; diagrammi con
layout a livelli deterministico, selezione dei nodi; sorgente e copia del LaTeX. Verificato nell'app reale (inclusa la selezione di un nodo).

## 7. Esportazione Markdown — *Implemented, Mock tested; scrittura via finestra nativa: not exercised*
`export-bundle`/`export-file`: `notes.md` + `notes_assets/*.svg` statici; senza asset, descrizione testuale e tabella di campioni.
Il pulsante Save .md scrive la cartella `<nome>_assets/` accanto al file (`electron/main.cjs`): **codice non eseguito** con il vero
dialogo di salvataggio. **Nessun fallback PNG** (solo SVG).

## 8. Istruzioni del Writing Agent — *Implemented; Awaiting the user's real lecture test*
Il prompt (`agents.py`) ora chiede: fusione delle fonti (audio, foto, documenti) con ID `t:MM:SS`/`img:N`/`doc:N/parte`, uso del registro
formule e dei dubbi aperti, elementi strutturati con regole su grafici illustrativi, citazioni e attribuzioni. **Non è stato provato con
nessun modello reale**: non si afferma nessun miglioramento della qualità. Se un modello restituisce elementi non validi, il Note
Applier li scarta e lo segnala.

## 9. Contratti e orchestrazione — *Implemented, Mock tested*
`AGENT_CONTRACTS` (ingresso, uscita, scrittura per agente; solo il Note Applier scrive gli appunti — verificato da test), `ContextBundle` con
formule (max 30, 1500 caratteri) e dubbi (max 15, 1000 caratteri), aggiornamento anticipato su segnali verbali del docente (non prima di
120 s dal giro precedente, regolare ogni 420 s), indicatori di stato (Listening, Transcribing, Analyzing visual input, Writing notes,
Reviewing, Waiting for provider quota, Processing incomplete sections). `docs/ARCHITETTURA_MULTIAGENTE.md`. L'efficacia dei segnali verbali su
lezioni reali non è misurata.

## 10. Flusso delle foto — *Implemented, Mock tested; interfaccia: typecheck e build, not visually verified*
Già presenti: pulsante, trascinamento, Ctrl+V, Ctrl+Maiusc+P, momento della lezione, foto multiple. Nuovo: **parcheggio** di 10 s
(`photo_stage_s`) con anteprima, **sostituisci / togli / "Analyze now"** prima dell'invio (dopo l'invio: errore 409); invio automatico
allo scadere, allo STOP e a sessione chiusa; **stato per foto** (staged, queued, reading, waiting_for_quota, waiting_for_provider, retrying,
done, failed) con errore leggibile e "Try again"; descrizione, formule e parti poco chiare mostrate nell'interfaccia; badge "In notes";
riferimenti nota → foto (`img:N` apre la foto con i suoi risultati). I task di visione in attesa di quota **restano in coda** e riprendono
da soli (test dedicato); la lezione non si chiude con foto in attesa. Migrazione 9. 9 test in `test_photos.py`.
Rischio da controllare nella prova reale: il pannello Photos non è stato visto in esecuzione.

## 11. Risultati dei test offline
Backend: vedi la riga finale in fondo a questo file (suite completa, rete chiusa). Frontend: `tsc --noEmit` senza errori, `vite build` riuscito.
Nessun test usa provider reali.

## 12. Limiti rimasti
- Nessuna prova con modelli reali di: elementi strutturati, grafici, citazioni, segnali verbali, lettura delle foto in lezione. Prima validazione
  reale = la lezione di circa un'ora dell'utente. Nessuna lezione lunga reale è stata provata.
- Schermata della lezione in corso e pannello Photos non verificati visivamente; dialoghi nativi (Salva .md) non esercitati.
- Una modifica manuale (o una correzione in testo semplice) appiattisce un blocco strutturato in solo testo.
- Fonti `doc:` mostrano solo il riferimento; solo SVG (niente PNG/PDF).
- Il parcheggio di 10 s ritarda la lettura di ogni foto; "Analyze now" la salta.
- Da fare dall'utente: inserire il valore Neurons della dashboard Cloudflare in Settings prima della lezione, confermare il piano Free,
  ruotare le credenziali esposte in passato, dichiarare il progetto Google senza fatturazione solo se si vuole Gemini.
- Invariato: OVH disabilitato, solo quote gratuite, chiavi solo in Windows Credential Manager, cancello Gemini fail-closed, nessuna RAG né
  memoria persistente in V1.

---
Suite completa del backend (2026-12-02, dopo la Fase 2, rete chiusa, provider finti): **155 passed**, 1 avviso (deprecazione di httpx in Starlette). Prima della Fase 2: 116 test; nuovi: 20 (appunti ricchi), 10 (orchestrazione), 9 (foto).
