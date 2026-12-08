# Profili dell'utente — report (2026-12-04)

## Richiesta
Ognuno deve poter creare un proprio profilo nei provider IA, scegliendo gli agenti che vuole, l'orchestratore e il resto dell'impostazione.

## Cosa è stato fatto
Ogni utente può creare fino a 12 profili con nome. Un profilo contiene quali agenti sono accesi, la catena di modelli di ciascun agente (modello principale, riserve, tetti), e le manopole dell'orchestratore. Si creano, si salvano, si rinominano, si cancellano e si cambiano da Settings → Models and agents. In Settings → AI providers c'è la scheda "Your AI profile", che mostra il profilo in uso e porta all'editor con "Manage profiles". I profili pronti (Best Settings, Previous setup, Cloudflare only) non si modificano mai: si parte da uno, si cambia e si salva con un nome. I provider (chiavi, interruttori, protezione di fatturazione) restano condivisi.

**Sul "scegliere l'orchestratore":** l'orchestratore non ha un modello di IA, per scelta di progetto: è codice deterministico che crea e ordina i task. Ho quindi interpretato la richiesta come la scelta delle sue manopole reali, che ora fanno parte del profilo e valgono subito, senza riavvio: intervallo di aggiornamento degli appunti (120–1800 s), distanza minima per un aggiornamento anticipato (60–600 s), ogni quanti giri rivede il Quality Agent (0–10), correzioni per revisione (0–10), worker in parallelo (1–6), dimensione del contesto per il Writing Agent (8000–48000 caratteri). Se invece si intendeva poter assegnare un modello di IA all'orchestratore, è una decisione diversa e va presa a parte: oggi l'architettura lo esclude.

Nessuna regola di gratuità è cambiata: solo piano gratuito, nessun cambio nascosto di provider, gate di Gemini, guardie di Router9 e BlazeAPI. Un modello non gratuito o non verificato è rifiutato anche se scelto a mano; i rischi (modello non provato, senza riserva, limiti stretti) richiedono una conferma esplicita.

## Archiviazione
Nessuna migrazione del database. I profili stanno in `prefs.json`: `user_profiles` (chiavi `user:<8 esadecimali>`), lo slot storico `custom_routing` (chiave `"custom"`, ancora valido) e `routing_profile` per il profilo attivo. Dettagli in `docs/ARCHITETTURA_MULTIAGENTE.md` e `docs/DATABASE.md`.

## Verifiche
- **Backend:** `tests/test_profiles.py` (23 casi, provider FINTI) più i test esistenti. Risultato della suite completa: vedi in fondo.
- **TypeScript e build:** `tsc --noEmit` senza errori e `vite build` riuscita dopo l'ultima modifica.
- **Interfaccia, provata in un browser su un backend di prova con dati isolati** (non sull'app Electron e non su provider reali): creazione di un profilo con la finestra di conferma e il messaggio "Saved “Exam week” and in use"; modifica di un valore dell'orchestratore (intervallo note 150 s) con salvataggio e lettura di `GET /config/agents` che riporta il valore (`values.notes_interval_s = 150`, `effective` = 150); rinomina ("Renamed to “Finals”"); cancellazione del profilo in uso con ricaduta su Best Settings ("Deleted “Finals”. Back to Best Settings."); nuova creazione dopo un ricaricamento; layout a 820 px; il pulsante "Manage profiles" apre l'editor.

**Risultato della suite completa** (`pytest tests`, dopo tutte le modifiche, inclusi i due testi corretti in `config/app_providers.json` e `gateway.py`): 319 test passati, 0 falliti, 1 avviso di deprecazione di `httpx`/Starlette già presente, 14 minuti. Erano 296 prima dei profili; i 23 in più sono `test_profiles.py`.

## Difetti trovati e corretti lungo la strada
1. **Finestre fuori posizione.** Le finestre di dialogo si aprivano in cima alla pagina scorrevole invece che al centro della finestra: l'animazione di ingresso della pagina (`animation-fill-mode: both`) lasciava una `transform` che trasformava la pagina nel riferimento degli elementi `position: fixed`. Ora è `backwards` in `styles/motion.css` e `styles/lesson.css`. Riguardava tutte le finestre dell'app, non solo i profili.
2. **Editor bloccato su "Loading…"** dopo aver salvato un profilo identico all'impostazione corrente: la bozza veniva azzerata ma la base non cambiava, quindi non veniva ricostruita. Corretto nelle dipendenze dell'effetto di `screens/AgentsConfig.tsx`.
3. **Testi vecchi.** La descrizione di Best Settings diceva ancora "Qwen 3.8 27B (Cloudflare)" (ora solo BlazeAPI) e rimandava a "Custom"; il motivo "non selezionato in nessun profilo" rimandava a "Custom". Aggiornati in `config/app_providers.json` e `gateway.py`.

## Limiti noti
- La prova dell'interfaccia non è stata fatta nell'app Electron impacchettata né con provider reali; le manopole dell'orchestratore sono provate con test su provider FINTI, non in una lezione vera.
- Il tasto Invio nella finestra del nome è gestito nel codice ma non l'ho potuto provare nel browser (lo strumento non lo ha inviato); il pulsante funziona.
- Cancellare e rinominare agiscono solo sul profilo in uso: per cancellare un altro profilo bisogna prima attivarlo.
- Il profilo è globale per l'app, non per corso o per lezione.
