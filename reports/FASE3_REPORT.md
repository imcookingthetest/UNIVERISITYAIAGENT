# Fase 3 — Report finale

Nessuna chiamata a provider esterni (Cloudflare, Gemini, altri): nessun uso di quota/Neuron/token. Test con provider simulati, dati sintetici,
dati isolati (`UA_DATA_DIR`), proxy morto, keyring nullo.

Legenda: **Impl.** implementato · **Verif.** verificato in locale (app reale) · **Mock** testato con simulati · **Attesa** in attesa di validazione con provider reale · **No** non implementato.

| # | Voce | Stato |
|---|------|-------|
| 1 | Modifica strutturata delle note: editor per i 14 tipi, tutto-o-niente (422 per elemento), salvataggio/ricarica, modifica manuale, annulla/ripeti, autosalvataggio 800 ms, storico versioni, esportazione dopo modifica, Note Applier che rifiuta le modifiche AI su blocchi modificati dall'utente, appiattimento solo con conferma (409 senza `flatten`) | Impl. · Verif. · test automatici |
| 2 | Pannello foto in Electron reale: pulsante, trascinamento, incolla, Ctrl+Shift+P, più foto, anteprima, sostituzione (API), rimozione, "Analyze now", attesa 10 s, invio automatico, STOP con foto in attesa, stato per foto, errore/riprova, attesa quota, orario, riferimento nelle note, spiegazione chiara del 409 | Impl. · Verif. (selettore file nativo di "Replace" non esercitato; 409 testato via API) |
| 3 | Pipeline foto → archivio → orario → task vision → contenuto estratto → contesto → Writing Agent → note ispezionata | Verif. con simulati |
| 4 | OCR/Vision: qualità di lettura non misurata | Attesa |
| 5 | Esportazione: formule LaTeX, titoli/tabelle/fonti, grafici e diagrammi SVG + fallback PNG (Pillow), foto e asset copiati in cartella autosufficiente con percorsi relativi, nessun link rotto, Save .md nativo | Impl. · Verif. (dialogo di salvataggio reale) · test automatici |
| 6 | Prompt del Writing Agent riscritto (grounding, aggiornamenti incrementali, schema elementi, escape LaTeX/JSON, regole `at`, forma dell'output) | Impl. · test statico del contratto · qualità **Attesa** |
| 7 | CSS minimo: editor `.ee*`, adattamento pannello foto, larghezza/overflow tabelle, pulsanti e metadati; nessun redesign | Impl. · Verif. |
| 8 | Schermate ispezionate nell'app reale: Dashboard/Corsi, Lezione, pannello Foto, editor Note (anche finestra stretta), Impostazioni, esportazione | Verif. |
| 9 | Test locali: pytest 164 passati; `tsc --noEmit` exit 0; `vite build` OK; `compileall` OK | Verif. |
| 10 | Limiti residui: qualità Vision e Writing non misurata; migrazioni DB 8/9 sul DB reale dell'utente partiranno al prossimo avvio; "Replace" nativo non esercitato; nessun PDF; fonti `doc:` solo come riferimento; nessuna sincronizzazione smartphone | — |

Prossimo passo reale: la lezione di ~1 h con provider veri. Credenziali esposte in passato: da ruotare manualmente.
