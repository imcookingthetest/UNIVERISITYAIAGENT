# Database (SQLite, WAL) — struttura, migrazioni, backup, audit

Posizione: `%LOCALAPPDATA%\UniversityAgent\data\universityagent.db`. Modalità WAL, `foreign_keys=ON`.

## Tabelle

| Tabella | Contenuto | Relazioni |
|---|---|---|
| `courses` | Corsi | — |
| `sessions` | Lezioni (stato, tempi, versione appunti) | `course_id → courses` |
| `audio_chunks` | Blocchi audio (percorso, stato di trascrizione) | `session_id → sessions` |
| `transcript` | Segmenti trascritti | `session_id → sessions` |
| `materials`, `images` | PDF/PPTX/immagini e foto in lezione. `images.status`: `staged` (parcheggiata, ancora modificabile) → `pending` → `done`; `release_at` = quando parte l'analisi, `added_at` = momento reale dell'aggiunta (migrazione 9) | `course_id`, `session_id` |
| `notes_blocks` | Blocchi degli appunti (origine `ai`/`user`, `locked`). `markdown` è sempre presente (testo, o testo derivato dagli elementi); `elements_json` (migrazione 8) contiene la lista di elementi tipizzati e validati, `NULL` = blocco di solo testo (`docs/APPUNTI_RICCHI.md`) | `session_id → sessions` |
| `notes_log` | Cronologia delle modifiche agli appunti (versioni) | `session_id → sessions` RESTRICT; `block_id` volutamente senza FK (registra anche le operazioni rifiutate su blocchi inesistenti) |
| `quality_findings` | Segnalazioni del Quality Agent | `session_id → sessions` RESTRICT; `block_id → notes_blocks` SET NULL; `task_id → tasks` SET NULL |
| `tasks` | Coda: `state` pending/running/done/failed/cancelled, `attempts`, `wait_reason`, `parent_id` | `session_id → sessions` RESTRICT; `parent_id → tasks` SET NULL |
| `provider_calls`, `events` | Registro delle chiamate e degli eventi | `session_id` SET NULL; `task_id` SET NULL (storico d'uso: mai cancellato a cascata) |
| `session_terms` | Termini derivati della lezione | `session_id → sessions` CASCADE (dato derivato, ricostruibile) |
| `quota_usage`, `model_usage` | Contatori storici | senza FK (chiave composta, nessun riferimento a righe) |
| `usage_ledger` | Registro del consumo Neurons: una riga per chiamata, `source` measured/estimated/unknown, `origin` app/benchmark_import | `session_id`, `task_id` SET NULL |
| `usage_reservations` | Prenotazioni attive prima di una chiamata | `session_id`, `task_id` SET NULL |
| `quota_baselines` | Valori della dashboard Cloudflare inseriti dall'utente (baseline esterna) | — |
| `schema_migrations` | Migrazioni applicate | — |

### Chiavi esterne (migrazione 6, 2026-12-02)

Politica di cancellazione: **RESTRICT** per i dati di lavoro con storia (task, cronologia appunti, segnalazioni): una lezione con
storia non si cancella finché ne restano. **SET NULL** per i registri d'uso e di audit (chiamate, eventi, consumo Neurons,
prenotazioni): cancellare una lezione o un task non cancella né altera mai il consumo registrato; il riferimento diventa NULL.
**CASCADE** solo per `session_terms`. Nessun `ON DELETE CASCADE` su tabelle d'uso.

`Database.known_refs()`: i registri (eventi, chiamate, consumo, prenotazioni) non falliscono mai per un riferimento a una lezione o
a un task sconosciuti: il riferimento è scritto NULL e la riga resta. Così la registrazione del consumo non si interrompe mai.

Indici aggiunti: `ix_tasks_parent`, `ix_tasks_session`, `ix_notes_log_session`, `ix_findings_session/block/task`,
`ix_calls_session/task`, `ix_events_session`, `ix_ledger_session`, `ix_resv_task`, `ix_images_session`, `ix_blocks_session`,
`ix_materials_course/session`, `ix_sessions_course`.

## Migrazioni

Numerate e registrate in `schema_migrations`; ognuna in una propria transazione; ripetibili (una migrazione già applicata non
viene rieseguita); mai un reset del database.

| N. | Contenuto |
|---|---|
| 1 | Schema di base |
| 2 | Colonne e tabelle multi-agente (additive) |
| 3 | `tasks.wait_reason` |
| 4 | `usage_ledger`, `usage_reservations` e indici |
| 5 | Trigger di stato (`trg_tasks_state_*`, `trg_tasks_no_reopen`, `trg_sessions_state_*`) |
| 6 | Chiavi esterne e indici: ricostruzione di `tasks`, `notes_log`, `quality_findings`, `provider_calls`, `events`, `session_terms`, `usage_ledger`, `usage_reservations` (copia → drop → rename), con controllo del numero di righe, `foreign_key_check` prima del COMMIT e `integrity_check` dopo |
| 7 | `usage_ledger.origin`/`note`, tabella `quota_baselines` (riconciliazione con la dashboard Cloudflare) |
| 8 | `notes_blocks.elements_json TEXT` (appunti ricchi: elementi tipizzati). Additiva: i blocchi esistenti restano `NULL` = solo testo, nulla viene riscritto |
| 9 | `images.release_at REAL`, `images.added_at REAL` (foto parcheggiate prima dell'analisi). Additiva: le foto esistenti hanno `NULL` e conservano il loro stato |
| 10 | Tabella `chat_messages` (assistente di lezione) e `materials.added_at`. Additiva |
| 11 | `provider_calls`: `attempt`, `seq`, `http_status`, `usage_source`, `total_tokens`, `retry_after` (ogni tentativo è una riga con il suo stato HTTP e la fonte dei token: `measured` o `none`, mai inventati). Additiva |
| 12 | Tabella `quality_reviews` (revisione incrementale della Qualità: hash del blocco già rivisto, id del task, esito) e `provider_calls.error_class`, `provider_calls.request_chars` (causa classificata e dimensione della richiesta). Additiva: le righe storiche hanno `NULL` e restano leggibili |

L'espansione provider del 2026-12-04 (Qwen 3.8 27B via BlazeAPI, DeepSeek V4 Pro via Router9) NON aggiunge migrazioni: lo stato degli account sta in `prefs.json` (`router9_state`, `blazeapi_state`) e le chiamate nelle righe `provider_calls` esistenti.

Anche la schermata Log (2026-12-05) NON aggiunge migrazioni: legge soltanto `provider_calls` e `tasks` (e il titolo di `sessions`), senza scrivere nulla. Non esiste un indice sul solo `ts` di `provider_calls`; per un database di una persona le interrogazioni a intervalli lunghi leggono l'intera tabella, e se un giorno diventasse lento il rimedio è un indice additivo con una nuova migrazione.

Anche i profili dell'utente (2026-12-04) NON aggiungono migrazioni: stanno in `prefs.json`, nella chiave `user_profiles` (profili con chiave `user:<8 esadecimali>`, ciascuno con nome, base, agenti e valori dell'orchestratore) accanto allo slot storico `custom_routing`; il profilo attivo è la preferenza `routing_profile`. Un `prefs.json` senza queste chiavi continua a funzionare come prima.
Le migrazioni 10, 11 e 12 non sono state applicate al database reale dell'utente: partono da sole al primo avvio dell'app
(backup automatico in `backups\` prima di toccare lo schema; se la copia fallisce, la migrazione non parte). Sono provate su database di prova e sulla copia dei test.

Le migrazioni 8 e 9 (2026-12-02, Fase 2) sono solo `ALTER TABLE ... ADD COLUMN`, precedute dal backup automatico. Il database reale era alla
versione 7: passa a 9 al primo avvio dell'app, con copia in `backups\`. Non sono state applicate al database reale durante la Fase 2
(provate solo su database di prova e sulla copia dei test).

Migrazione 6, regole di sicurezza: (a) riferimenti **nullable** orfani → messi a NULL, la riga resta, evento registrato;
(b) orfano in un riferimento **NOT NULL** → la migrazione si ferma con `RuntimeError "Migration 6 stopped..."` e **non cambia
nulla**; (c) `PRAGMA foreign_keys=OFF` solo durante la ricostruzione, poi di nuovo ON; (d) backup automatico prima.
Provata su una copia del database reale e poi sul database reale (vuoto): integrità `ok`, 0 violazioni, migrazioni 1–7.
Backup della migrazione reale: `backups\universityagent_20261202_225012_pre-migration.db`.

I trigger rifiutano stati non validi e impediscono che un task `done`/`cancelled` cambi stato. Un task `failed` può tornare
`pending` solo tramite `retry_failed` (azione esplicita).

## Politica di backup e migrazione

1. Prima di applicare migrazioni a un database che contiene già la tabella `sessions`, `Database.migrate()` crea una copia con
   l'API di backup di SQLite in `%LOCALAPPDATA%\UniversityAgent\backups\universityagent_<data>_<ora>_pre-migration.db`
   (si conservano le ultime 10). Se la copia fallisce, la migrazione non parte.
2. Le migrazioni 1–5 e 7 sono additive. La 6 ricostruisce tabelle (copia → drop → rename) solo dopo il backup e con verifica del
   numero di righe; nessuna riga viene persa (gli orfani nullable sono azzerati, non cancellati). Nessun reset del database.
3. Un database nuovo (senza `sessions`) non ha nulla da proteggere e non genera backup.
4. Per ogni modifica futura: nuova voce numerata in `SCHEMA_MIGRATIONS`, test in `tests/test_safety.py`, riga in questa tabella.
5. Il reset del database non è mai un rimedio di debug. Per tornare indietro si ripristina un backup a app chiusa.

Backup manuale fatto prima del consolidamento: `backups\universityagent_20261202_213554_pre-consolidation.db`.

## Audit (sola lettura)

```powershell
cd app\backend
..\..\.venv\Scripts\python.exe -m universityagent.dbaudit
```

Apre il file con `mode=ro`; controlla `integrity_check`, `foreign_key_check`, modalità WAL, migrazioni applicate/mancanti, colonne
mancanti, orfani (blocchi audio, trascrizioni, task, appunti, segnalazioni, registro senza lezione), `parent_id` incoerenti,
duplicati (task con la stessa chiave, blocchi audio, versioni), stati non validi, lezioni `completed` con task obbligatori ancora
in coda o blocchi audio non trascritti, versioni degli appunti mancanti. È raggiungibile anche da `GET /diagnostics/database`.

**Esito sul database reale (2026-12-02, dopo la migrazione 7):** integrità `ok`, 0 violazioni di chiave esterna, migrazioni 1–7
applicate, **nessuna lezione** (database vuoto a parte le 71 righe storiche del registro Neurons importate dai benchmark). Il
controllo sui dati veri di una lezione lunga non è stato possibile: non ce ne sono ancora.

## Garanzie di sicurezza dei dati e dove sono verificate

| Garanzia | Meccanismo | Verifica |
|---|---|---|
| Un task fallito non corrompe la sessione | Gli esiti agiscono solo sul task `running` con lo stesso `attempts`; l'agente non scrive appunti | test_safety, test_multiagent |
| Nessuna perdita silenziosa dell'audio | L'audio è su disco prima dell'invio; un blocco non trascritto resta `pending`/`failed` ed è contato in `completeness` | test_pipeline, test_safety |
| Un task non si applica due volte | `dedupe`/chiave del task + recupero idempotente + Note Applier con versione | test_core, test_multiagent |
| Aggiornamenti atomici degli appunti | `NoteStore`: una transazione per modifica, versione incrementale in `notes_log` | test_core |
| Modifiche manuali preservate | Blocchi `origin='user'`/`locked` non sovrascritti dall'AI | test_core, test_multiagent |
| Recupero dopo crash | `queue.recover()` riporta i `running` a `pending` (con `wait_reason='retry'`); `NeuronQuota.recover()` chiude le prenotazioni | test_safety |
| Un task completato non torna in coda | Trigger `trg_tasks_no_reopen` + vincolo `state='running'` negli esiti | test_safety |
| Una lezione parziale non è mai "completata" | `finalize`/`complete` rimandano finché restano task stt/notes/vision/document; la lezione resta `processing` ("Waiting for provider quota") | test_safety |

Non verificato con una lezione reale lunga: tutto il precedente è provato con provider finti e rete chiusa.
