<p align="center">
  <img src="web/static/logo.png" width="96" alt="noted logo">
</p>

# noted

Note di lavoro giornaliere con recap AI, board kanban, Gantt e gestione contesti. Dashboard web locale, avvio automatico al boot.

---

## Requisiti

- Python 3.11+
- [Ollama](https://ollama.com) per tutte le funzioni AI (recap, domande alle note, bozze email, analisi documenti). Funziona solo in locale: nessun dato lascia la macchina.

---

## Installazione

### 1. Clona il progetto

```bash
git clone <repo-url> noted
cd noted
```

### 2. Installa il comando `noted` globalmente (consigliato)

Usa **pipx** per rendere `noted` disponibile da qualsiasi directory senza attivare il venv:

```bash
# Installa pipx (una tantum)
brew install pipx
pipx ensurepath
source ~/.zshrc      # oppure apri un nuovo terminale

# Installa noted in modalità editable — le modifiche al codice sono subito attive
pipx install -e ~/Documents/Workspace/noted --python python3

# Dipendenze opzionali
pipx inject noted rumps pynput   # menu bar app (macOS)
pipx inject noted pytest         # test
```

Dopo questa operazione `noted` funziona da qualsiasi directory:

```bash
noted web
noted tray-install
noted add "nota veloce"
```

#### Alternativa: venv manuale

Se preferisci non usare pipx:

```bash
python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e .
pip install -e '.[tray]'       # opzionale: menu bar app
pip install -e '.[dev]'        # opzionale: test
```

Con il venv manuale il comando `noted` è disponibile solo dopo `source .venv/bin/activate`.

### 3. AI locale

Le funzioni AI usano esclusivamente Ollama (endpoint locale: l'app rifiuta URL non locali). Senza Ollama tutto il resto (note, board, Gantt, scadenze) funziona comunque.

### 4. (Opzionale) Installa Ollama per l'AI locale

Ollama permette di elaborare le note con un LLM locale senza inviare dati al cloud.

```bash
# macOS
brew install ollama

# oppure scarica l'installer da https://ollama.com/download
```

Scarica un modello e avvia il server:

```bash
# scarica un modello (una tantum):
ollama pull llama3.2          # ~2 GB — buon bilanciamento qualità/velocità
ollama pull llama3.2:1b       # ~800 MB — più leggero
ollama pull qwen2.5:3b        # ~2 GB — ottimo per output JSON strutturato

# avvio manuale (foreground):
ollama serve

# oppure come servizio in background (avvio automatico al login):
brew services start ollama    # macOS con Homebrew
brew services stop ollama     # ferma
brew services restart ollama  # riavvia
```

> Una volta avviato, il bottone 🦙 nel form di aggiunta nota diventa disponibile. URL e modello sono configurabili dalla sidebar → sezione **🦙 Ollama**.

### 5. Installa come servizio (avvio automatico al boot)

```bash
noted install
```

Registra noted come **LaunchAgent** (macOS), **servizio systemd** (Linux) o **Task Scheduler** (Windows), aggiunge `noted.local` a `/etc/hosts` e lo avvia automaticamente ad ogni login.

Dashboard:
- senza HTTPS locale: **http://noted.local:7979**
- dopo `noted setup-https`: **https://noted.local:7979**

```bash
noted uninstall         # rimuove il servizio (i dati restano intatti)
```

### 6. Avvio manuale

```bash
noted web               # http://127.0.0.1:7979
noted web --port 8080
```

---

## Note di meeting

Il pulsante **📝** accanto alla barra di inserimento (o **📝 Nuovo meeting** nella pagina Clienti, con cliente/progetto già compilati) apre un modulo con titolo, data, cliente, progetto, partecipanti, **appunti**, **decisioni** e **azioni** (una per riga). Si può registrare anche un meeting passato scegliendo la data.

- **✨ Struttura con AI** (Ollama locale): incolli gli appunti così come sono e propone la divisione in decisioni, azioni e partecipanti, usando solo ciò che è scritto. È una proposta da rivedere; **↩ Ripristina il testo originale** riporta gli appunti com'erano. Le decisioni/azioni proposte si aggiungono a quelle già scritte, non le sostituiscono.
- **Salva e crea attività dalle azioni**: propone un'attività per ogni azione (da confermare); `@persona`, `!alta`, `venerdì` nelle azioni vengono interpretati e le attività ereditano cliente e progetto.
- Il meeting è una normale nota (tag `meeting`, senza stato) ma **non compare** tra le note, la Board, il Gantt né in Oggi: vive nella sezione **🗓 Meeting** della pagina Clienti (elenco dei meeting del cliente/progetto, un clic lo riapre). Resta ricercabile, "Chiedi" lo trova e il recap della giornata ne tiene conto. Un meeting senza cliente/progetto si trova in Clienti › "Senza cliente".
- **📌 Decisioni** nella pagina cliente/progetto: il registro delle decisioni prese nei meeting (clic = apre il meeting). Sono anche una sezione del report di avanzamento ("Decisioni dai meeting").
- Nessuna migrazione del database. I link incollati negli appunti finiscono nel raccoglitore Link.

## Aggiornamenti sui task

Ogni task ha un **diario di aggiornamenti datati** (💬 sulla scheda, o clic sull'ultimo aggiornamento mostrato sotto il testo): "in attesa esecuzione AMS", poi "chiedere conferma a Stefania…". Il testo del task non viene mai riscritto; gli aggiornamenti si possono modificare ed eliminare.

- Per cambiare anche il task nello stesso gesto usa **comandi espliciti** nel testo dell'aggiornamento: `/wip` `/attesa` `/bloccato` `/fatto` e `sollecito 18/11`. Esempio: `/wip sollecito 18/11 chiedere conferma a Stefania della corretta estrazione`. Il resto è solo testo: "risponde domani" non sposta nessuna scadenza.
- L'ultimo aggiornamento compare in Oggi, Note, Clienti e Board (badge 💬 N), è cercabile (ricerca e "Chiedi") e può comparire nel report di avanzamento (opzione "Ultimo aggiornamento di ogni task").
- Eliminando un task spariscono anche i suoi aggiornamenti. Sono inclusi nel backup JSON.

## Report di avanzamento

Nella pagina 🏢 Clienti il pulsante **📄 Report** genera lo stato di avanzamento di un cliente o di un progetto, direttamente dai task (senza AI, quindi istantaneo e senza invenzioni): sintesi, completato nel periodo, in corso, in attesa/bloccate, in ritardo, prossime scadenze (14 giorni), appunti e decisioni.

- Scegli il periodo (7/14/30 giorni) e le sezioni; il testo è **modificabile** prima dell'invio.
- Esporta in **Word (.docx)**, **PDF** (finestra di stampa → "Salva come PDF") o Markdown, oppure copia il testo. Usa lo stesso export dell'Editor.
- Per un cliente intero ogni voce indica il progetto; non compaiono informazioni interne (solleciti, priorità interne tranne "priorità alta" sulle scadenze).
- "Completato nel periodo" usa la data di completamento reale (`completed_at`, impostata quando un task passa a "done"). Per i task chiusi prima di questa funzione la data è quella dell'ultimo aggiornamento.

## Recap AI (giornaliero e settimanale)

Il recap parte dai **fatti registrati**, non dalle sole note create nel giorno: task **completati** (anche se creati giorni fa), **aggiornamenti** scritti, nuove attività e appunti, **meeting** con decisioni e azioni, e lo stato attuale di ciò che va seguito (**solleciti**, **ritardi**, task **in attesa/bloccati**, scadenze dei prossimi 7 giorni). L'AI locale (Ollama) riscrive questi fatti in forma leggibile — sezioni *Completato · Novità e aggiornamenti · Decisioni · Da seguire · Per domani* — usando **solo** quelli e mantenendo i riferimenti alle note (`#12`, cliccabili a occhio nelle risposte e nel recap).

- **Senza Ollama** il recap non fallisce: ottieni gli stessi fatti così come sono, con un avviso ("senza elaborazione AI"), e viene salvato lo stesso.
- Se nel periodo non è stato registrato nulla non si interpella il modello ("Nessuna attività registrata oggi").
- Un recap interrotto a metà (Ollama si ferma) non viene salvato.
- Vale anche per il **recap automatico** programmato e per `noted recap [--weekly] [--date YYYY-MM-DD] [--save]`.
- Qualità: `qwen2.5:14b` è molto più fedele ai fatti di `llama3.2` (più lento: ~40 s contro ~8 s); con il modello piccolo capita che appiattisca le decisioni o riformuli male.

## Pulizia dei task fermi

In **Oggi**, la sezione *💤 Ferme da oltre 7 giorni* ha il pulsante **🧹 Rivedi**: una vista con tutti i task aperti che non tocchi da oltre 7 giorni (dal più fermo), con cliente, progetto, stato, scadenza e ultimo aggiornamento. **Non cambia nulla da sola**: ogni task ha le sue scelte, e ogni scelta la fai tu.

- **✓ Ancora attivo**: lo segni come rivisto oggi; esce dall'elenco per un'altra settimana (nient'altro cambia).
- **Rimanda +3 gg / +1 sett / +2 sett**: imposta un sollecito; il task torna in Oggi (🔔 Da sollecitare) alla data scelta.
- **💬 Aggiorna**: scrivi un aggiornamento nel diario del task (che quindi non è più fermo).
- **✔ Chiudi**: completato (se è ricorrente nasce il successivo).
- **🗑 Elimina**: solo dopo conferma.

Un task con un **sollecito futuro** non è considerato fermo (l'hai messo da parte apposta). Gli appunti senza stato, i task completati e i meeting non compaiono.

## Dimensione del testo

⚙ Impostazioni › **Dimensione del testo**: XS · S · M · L · XL (90% · 100% · 110% · 120% · 135%). **S è la dimensione storica dell'app; M è la predefinita**. Si applica subito a tutta l'interfaccia (testo, spaziature e colonne laterali), è salvata **per dispositivo** (telefono e computer possono averne di diverse) e non cambia la stampa del Gantt.

## Editor Markdown: a capo, codice, scorciatoie

- **↵ a capo** (barra strumenti, acceso di default): ogni Invio è un a-capo (`<br>`) nell'anteprima e nei file esportati. Spento = Markdown standard (le righe consecutive si uniscono; per andare a capo servono due spazi o una riga vuota). La scelta è ricordata.
  - **DOCX**: le righe consecutive restano un paragrafo, separate da un a-capo (`<br>`); la riga vuota apre un nuovo paragrafo.
  - **PDF**: come l'anteprima. **MD**: con l'opzione accesa le righe di testo consecutive terminano con due spazi (a-capo "forte"), così gli altri lettori (GitHub, Obsidian…) mostrano gli stessi a-capo; titoli, liste, tabelle e codice restano intatti.
- **`</>` = blocco di codice su più righe** (racchiude la selezione tra ``` oppure apre un blocco vuoto con il cursore dentro); **`x`** è il codice nella riga. **―** inserisce una linea orizzontale. Nuovi: ☑ lista di cose da fare, ❝ citazione, 🔗 collegamento.
- **Annulla (⌘Z) funziona** anche dopo i pulsanti della barra; ripremere B/I/`x`/titolo/lista toglie la formattazione.

| Scorciatoia (Ctrl al posto di ⌘ su Windows/Linux) | Azione |
|---|---|
| ⌘B · ⌘I · ⌘E | grassetto · corsivo · codice nella riga |
| ⌘⌥1 · ⌘⌥2 · ⌘⌥3 | titolo 1 · 2 · 3 |
| ⌘⇧8 · ⌘⇧7 · ⌘⇧9 · ⌘⇧. | lista puntata · numerata · da fare · citazione |
| ⌘⌥C · ⌘⌥- · ⌘⌥L | blocco di codice · linea orizzontale · collegamento |
| Invio in una lista | continua l'elenco (numero successivo, nuova casella); su una voce vuota lo chiude |
| Tab · ⇧Tab | rientro di liste e righe selezionate (altrove Tab sposta il focus, per accessibilità) |

⌘K resta la ricerca globale. Alcune combinazioni potrebbero essere riservate dal browser o dal sistema: ogni funzione è comunque nella barra strumenti, e l'elenco è nella finestra `?`.

## Cerca in tutte le note

Il campo **🔎 Cerca** nella barra in alto (sempre visibile, accanto alle schede) cerca in **tutte** le note del contesto attivo, di qualunque giorno e stato: testo, cliente, progetto, assegnatario, tag, **aggiornamenti** dei task, task **completati** e verbali dei **meeting**.

- **Scorciatoie:** `/` oppure `⌘K` (Ctrl+K) da qualunque punto; `↑ ↓` per scorrere, `Invio` per aprire, `Esc` per chiudere.
- **Tollerante:** maiuscole e accenti non contano ("perche" trova "perché"); più parole = **tutte** devono comparire, in qualunque ordine e anche in campi diversi ("credem utenze" = cliente + testo).
- **Risultati:** i più pertinenti per primi (la corrispondenza nel testo conta più di quella in cliente/progetto), con un estratto di testo attorno alla parola e le parole evidenziate; i risultati trovati negli aggiornamenti mostrano anche la riga dell'aggiornamento.
- **Un clic:** una nota si apre nel suo giorno, evidenziata; un meeting si apre nel suo modulo.
- Si cerca dopo 2 caratteri; vengono mostrati i primi 40 risultati (con il totale).

## Team e assenze

Il tab **👥 Team** raccoglie le persone (tu compreso), i **progetti a cui lavorano** e le loro **assenze** (dal, al, breve descrizione).

- **Progetti:** ogni persona è assegnata a uno o più progetti. Chi ha **"tutti i progetti"** (tu, di norma) lavora su tutti, anche su quelli che nasceranno dopo.
- **Gantt:** in alto, nella sezione 🌴 Assenze, **una riga per persona** con le barre (descrizione e date) in una tinta sobria per persona (tavolozza di 7 colori tenui, modificabili). Lo **sfondo colorato** copre **solo i progetti della persona**: la tua assenza colora tutto, quella di un collaboratore solo i suoi progetti; una persona senza progetti non colora nulla.
- **Task:** `@mar` nella riga rapida diventa `@mario` se nel Team c'è una sola persona che inizia così; i nomi del Team sono suggeriti anche nei campi assegnatario. Se assegni un task a chi è assente nel giorno di inizio o scadenza, compare un avviso (anteprima, salvataggio e modifiche); i task completati non avvisano.
- **Oggi** mostra chi è assente oggi o nei prossimi 7 giorni; la **pagina cliente/progetto** mostra le assenze (in corso o dei prossimi 30 giorni) di chi lavora lì.
- Eliminare una persona elimina anche le sue assenze e assegnazioni (i task a lei assegnati non cambiano). Le persone sono per contesto e sono incluse nel backup.
- Rimossi dal Gantt la sezione assenze del pannello laterale e "+ progetto sfondo".

## Notifiche del mattino

Ogni giorno lavorativo alle **9:15** il tray (icona nella barra dei menu) manda **una sola notifica** di riepilogo, ad esempio *"1 sollecito · 2 scadute · 3 in scadenza oggi"* con i primi task. Un task compare una volta sola, nell'ordine sollecito → scaduto → scade oggi. Se non c'è nulla da segnalare non arriva niente. Se il Mac era in stop alle 9:15, la notifica parte al risveglio (fino a 9 ore dopo) e comunque una volta sola al giorno.

- Menu del tray: **Notifiche mattutine** (interruttore) e **Invia riepilogo ora** (prova).
- Da terminale: `noted notifications` mostra le impostazioni; `noted notifications --time 08:45 --days 0-4` le cambia (0 = lunedì; anche `--disable`/`--enable`); `noted notify-test` chiede al tray di mandare subito il riepilogo.
- La notifica compare a nome di **"Editor di script"** (è il modo che non dipende dall'installazione di Python): la prima volta controlla in *Impostazioni di Sistema › Notifiche* che sia consentita.
- Servono il tray attivo (`noted tray-install` lo avvia al login) e i permessi di notifica di macOS.

## Link (🔗)

Raccoglitore di link (OneDrive, SharePoint, Google Drive, web) per cliente/progetto; gli indirizzi incollati nelle note vengono salvati da soli.
- **Il nome è sempre in MAIUSCOLO**: alla creazione, alla modifica (✎) e quando nasce da una nota. All'aggiornamento i nomi già salvati sono stati portati in maiuscolo con una migrazione (prima c'è lo snapshot automatico del database; il maiuscolo/minuscolo originale si recupera solo da lì).
- **Collega un link a una nota**: sulla scheda della nota, **+ link** → cerchi per nome/cliente/progetto e clicchi. Compare come chip 🔗 sulla nota (clic = apre il file, ✕ = scollega). Un link può stare su una sola nota; eliminando la nota il link resta nel raccoglitore.

## Gantt: dipendenze tra task

Quando un task ne blocca un altro (dipendenza impostata dalla scheda, "+ dipendenza"), il Gantt lo mostra:
- una **freccia rossa** collega la fine del task che blocca all'inizio del task bloccato (anche tra progetti diversi, se entrambi sono visibili);
- il task che blocca ha il **bordo rosso e 🚧**, quello bloccato un **bordo giallo tratteggiato e ⛓️**;
- se il blocker è già completato la freccia diventa tratteggiata e sbiadita e le evidenziazioni spariscono;
- le frecce non compaiono nella stampa.

## Gantt: chiusure ufficio e festività

Pulsante **🏢 Chiusure** sopra il Gantt: aggiungi un giorno o un intervallo (es. 07/12 → 08/12, "Festa"; "Chiusura natalizia") e lo elimini con ✕. Compare come **fascia grigia tratteggiata su tutti i clienti**, con il nome in verticale. Il pulsante **🇮🇹 Aggiungi festività italiane** inserisce in un colpo solo quelle nazionali dell'anno scelto (Capodanno, Epifania, Pasquetta, 25 aprile, 1 maggio, 2 giugno, Ferragosto, Ognissanti, Immacolata, Natale, Santo Stefano), senza duplicare i giorni già presenti; le feste locali (es. 7 dicembre) restano da aggiungere a mano. Valgono per tutta l'app (non per contesto) e sono salvate nel file di configurazione locale.

## Gantt: periodi (frozen zone, UAT, produzione)

Un periodo è una **nota normale** con tag `periodo`, **data inizio**, **scadenza** (= fine) e **cliente**, senza stato. Nel Gantt non è una barra orizzontale ma uno **sfondo verticale colorato** con il nome in alto, su tutti i progetti di quel cliente.
- Con anche il **progetto** compilato, lo sfondo copre solo quel progetto; senza cliente vale per tutti.
- Il colore dipende dal nome: *frozen / freeze / blocco / stop* → rosso, *UAT / test / collaudo* → giallo, *prod / go-live / rilascio* → verde, altro → blu.
- Resta nella lista Note (e ricercabile), ma non compare in Board, Oggi o tra le righe del Gantt.
- Esempio: `Frozen zone`, tag `periodo`, cliente `ACME`, 21/12 → 06/01.

## Gantt: periodo visualizzato

Le attività **completate con data precedente a oggi non compaiono** (restano quelle chiuse con scadenza oggi o futura). Di default mostra le **prossime 3 settimane** (la scelta fatta nel menu viene ricordata). Le opzioni "prossime N" **non hanno una data di inizio fissa**: partono dal task aperto più vecchio (scaduti compresi) e limitano solo la fine. Altre opzioni: prossima settimana, 2 settimane, mese, **fino all'ultima scadenza aperta** (si estende fino all'ultima data dei task non completati, max 6 mesi), anno fiscale, tutto il periodo.

## Scheda Analisi: aprire ed eliminare i documenti

Clic sul **nome** del documento (o sul pulsante ↗) lo apre con l'app predefinita; la casella lo seleziona per l'analisi. Il pulsante 🗑 elimina il documento: toglie l'allegato dalla nota (se c'è) e rimuove il file dalla cartella documenti. Su **Mac il file va nel Cestino** (recuperabile), altrove viene eliminato. Se lo stesso file è usato da un altro allegato, resta sul disco; se il file non si può spostare, l'allegato non viene toccato e vedi l'errore.

## Task ricorrenti

Scrivi la ricorrenza nella riga rapida (o clicca 🔁 su un task): `1:1 con il team ogni lunedì`, `report ogni fine mese #evogar`, `timesheet ogni venerdì`.
Forme riconosciute: `ogni giorno`, `ogni giorno feriale`, `ogni settimana`, `ogni lunedì…domenica`, `ogni 2 settimane`, `ogni mese`, `ogni fine mese`, `ogni 3 mesi` / `ogni trimestre`, `ogni anno`.

- **Quando completi il task ne nasce uno nuovo** (stato "da fare", stesso cliente/progetto/priorità/assegnatari). Vale da qualsiasi punto: stato, Board (anche trascinando in Done).
- La scadenza segue il **calendario**, non il giorno in cui chiudi: un task settimanale chiuso con tre settimane di ritardo genera la prossima data futura, non tre scadenze arretrate. Durata (inizio→scadenza) e anticipo del sollecito si mantengono.
- Se la ricorrenza non ha data, la scadenza è la prima occorrenza ("ogni lunedì" → il prossimo lunedì).
- **Nel Gantt** le occorrenze future (fino a 12 mesi) compaiono **sbiadite** sulla riga del task, per vedere il ritmo della serie (con inizio e scadenza, della stessa durata). Sono solo indicative: il task vero nasce quando completi quello attuale. Servono progetto e scadenza; il periodo scelto nel Gantt decide quante se ne vedono.
- Per fermare la serie: 🔁 → *Nessuna*, oppure elimina il task. Se riapri e richiudi lo stesso task non si creano doppioni.

## Pagina cliente/progetto (🏢 Clienti)

Tutto ciò che riguarda un cliente o un progetto in un posto solo: elenco a sinistra (con in ritardo, solleciti e task aperti), dettaglio a destra con attività ordinate per urgenza (da sollecitare → scadute → in scadenza → priorità alta → in corso), link, documenti, appunti recenti e completate. Da qui puoi aggiungere un'attività già dentro il progetto (`@persona !alta venerdì`) e fare domande limitate a quel progetto ("cosa abbiamo deciso?"). Si apre anche cliccando il nome di un progetto in Oggi. Cliente e progetto restano quelli scritti nelle note: non c'è nulla da creare o mantenere.

## Backup automatico

Ogni giorno noted crea da solo una copia di sicurezza del database in `backups/` (accanto a `notes.db`: su Mac `~/Library/Application Support/noted/backups/`):

- una copia **coerente e verificata** (API di backup di SQLite + `integrity_check`), fatta all'avvio e poi controllata ogni ora; se quella di oggi esiste già non fa nulla;
- ne conserva le **ultime 14** (`backup_keep` in `config.json`; `auto_backup_enabled: false` per disattivarlo);
- prima di **ogni migrazione** del database ne fa una copia a parte (`noted_pre_migration_*.db`, ne tiene 3) e, se la copia fallisce, non migra;
- stato e "Esegui ora" nel menu ⬇ in alto; avviso all'apertura se l'ultima copia è fallita o ha più di 2 giorni;
- da terminale: `noted backup-now` e `noted backups`.

**Ripristino:** le copie sono normali file `.db`. Menu ⬇ → *Importa SQLite* e scegli il file (noted salva prima una copia di quello attuale).

## Inserimento rapido

Nella barra in alto scrivi una riga sola; noted riconosce il resto (senza AI, istantaneo) e ti mostra l'anteprima prima di salvare. I campi che compili a mano hanno sempre la precedenza.

| Scrivi | Significato |
|---|---|
| `#monitoring` | progetto (anche parziale; il cliente viene dedotto) |
| `#DB/monitoring` | cliente e progetto espliciti (`#"data platform"` per i nomi con spazi) |
| `@mario` | assegnatario |
| `!alta` `!bassa` `!!` | priorità |
| `domani`, `venerdì`, `15/11`, `3 dicembre`, `tra 2 settimane`, `fine mese`, `entro il 20/11`, `dal 16/11 al 20/11` | scadenza (o periodo) |
| `/attesa` `/wip` `/bloccato` `/fatto` `/nota` | stato (`/nota` = appunto senza stato) |

Una scadenza o una priorità trasformano la riga in un'attività ("da fare"); senza segnali resta un appunto.
Esempio: `sentire Rossi per spending #monitoring @mario !alta venerdì`

## Token di accesso

`noted` è pensato per un solo utente ma può essere raggiunto da altri dispositivi
sulla stessa rete (es. il telefono, per l'input vocale). Per questo ogni chiamata
API richiede un token condiviso nell'header `X-Noted-Token` — senza non è
possibile leggere, modificare o esportare/ripristinare i dati tramite l'API.

Il token viene generato automaticamente al primo avvio e resta invariato tra i
riavvii (sovrascrivibile con la variabile d'ambiente `NOTED_API_TOKEN`).

```bash
noted token                # mostra il token attuale
noted token --regenerate   # ne genera uno nuovo (invalida i dispositivi già configurati)
```

Al primo accesso da un browser, `noted` chiede il token una sola volta e lo
salva in `localStorage`: le richieste successive lo includono automaticamente.
Per collegare un nuovo dispositivo, copia il token da **Impostazioni → 🔑 Accesso**
su un dispositivo già configurato (o da `noted token`) e incollalo quando richiesto.

> La pagina iniziale (`/`) resta raggiungibile senza token — solo le chiamate
> API sono protette. Se esponi noted oltre alla tua LAN personale, valuta
> comunque un livello di protezione aggiuntivo (VPN, reverse proxy con auth).

---

## Dove vengono salvati i dati

| Piattaforma | Dati | Configurazione |
|-------------|------|----------------|
| macOS       | `~/Library/Application Support/noted/` | `~/Library/Preferences/noted/` |
| Linux       | `~/.local/share/noted/` | `~/.config/noted/` |
| Windows     | `%APPDATA%\noted\` | `%APPDATA%\noted\` |

Il database SQLite si chiama `notes.db`. Per usare una posizione personalizzata (es. cartella Dropbox o iCloud):

```bash
export DATABASE_URL="sqlite:////Users/me/iCloud Drive/noted/notes.db"
```

Lo schema del database è gestito con **Alembic**. All'avvio `noted` applica
automaticamente le migrazioni mancanti fino a `head`; per ispezionare o applicare
manualmente le migrazioni:

```bash
alembic current
alembic upgrade head
```

---

## Dashboard web

Apri **http://noted.local:7979** oppure **http://127.0.0.1:7979**.

Se hai eseguito `noted setup-https`, usa invece **https://noted.local:7979**.

### Struttura backend

La dashboard FastAPI è composta in `web/app.py`, mentre gli endpoint sono separati
per dominio in `web/routers/`:

- `contexts.py`, `notes.py`, `docs.py`, `gantt.py`, `recaps.py`, `backup.py`, `settings.py`, `voice.py`

La logica riusabile vive in `web/services/`, per esempio scheduler e gestione documenti.

### Contesti

Ogni contesto è un database logico separato — note, recap e Gantt non si mescolano mai tra contesti diversi. Il selettore `📁 CONTEXT ▾` in alto a sinistra permette di:

- **Switchare** tra contesti con un click (es. `WORK`, `HOME`, `GYM`)
- **Creare** un nuovo contesto dal campo in fondo al menu
- **Rinominare** con l'icona ✎ (il rename si propaga su tutti i dati associati)
- **Impostare un preferito** con la ★ — l'app lo carica automaticamente all'apertura
- **Eliminare** con ✕ (richiede conferma, cancella tutti i dati del contesto)

### Tab Oggi

- Aggiunta rapida con `Enter` (a capo con `Shift+Enter`)
- Campi: `#tag`, cliente, progetto, `@persona`, data inizio, scadenza, stato, priorità
- **Tag**: separati da `,` `|` `;` — normalizzati automaticamente in camelCase (`flusso acquiring` → `flussoAcquiring`)
- **Cliente** e **Progetto**: sempre in UPPERCASE. Il cliente è il collegamento con il Gantt (vedi sotto) — scrivendo una nota con cliente+progetto, il progetto compare automaticamente nel Gantt sotto quel cliente, senza nessun passaggio manuale
- Modifica inline di contenuto, tag, cliente, progetto, assegnatario, data inizio e scadenza direttamente sulla nota
- Navigazione tra giorni con le frecce `‹ ›`

### Tab Oggi — Input vocale

Accanto all'area testo è presente il bottone 🎙 per registrare una nota a voce:

1. Click → richiesta permesso microfono → registrazione avvia
2. Click **⏹ Ferma** → ascolto del registrato con player audio
3. Click **✦ Trascrivi** → trascrizione locale via [Whisper](https://github.com/openai/whisper) (nessun dato inviato al cloud)
4. Testo modificabile → **Usa come nota** → popola l'input e puoi completare con tag/progetto prima di inviare

> La trascrizione usa il modello `base` di Whisper in italiano. Al primo avvio scarica il modello (~140 MB).

### Tab Board

Kanban a 6 colonne: **Inbox** · **Todo** · **WIP** · **Waiting** · **Blocked** · **Done**

- **Done è chiusa di default**: vedi solo il contatore; col bottone ▸/▾ nell'intestazione la apri e la richiudi (la scelta è ricordata). Chiusa, puoi comunque trascinarci sopra una card per completarla.

- **Inbox** raccoglie le note senza stato degli ultimi 7 giorni (non si perdono tra i giorni)
- Click sullo stato per avanzarlo nel ciclo
- Filtri per progetto e assegnatario
- **Drag & drop** tra colonne e all'interno della stessa colonna (ordine persistito via `sort_order`)

### Tab Scadenze

Note con `due_date` impostata raggruppate in: ⚠️ Scadute · 🔴 Oggi · 🟡 Prossimi 7 giorni · 📆 Dopo

### Tab Gantt

Timeline visiva per pianificare progetti, organizzata sulla gerarchia **Cliente → Progetto → Stream → Fase → Nota**:

- **Clienti e Progetti si popolano da soli**: non si creano a mano nel Gantt. Scrivi una nota con i campi `cliente` + `progetto` (es. cliente `CREDEM`, progetto `FINOPS`) e — se il progetto non esiste ancora — viene creato automaticamente e collegato a quel cliente. I progetti si organizzano visivamente sotto l'header del cliente nella sidebar (progetti senza cliente restano in fondo, in "Senza cliente")
- **Progetti** con colore assegnato automaticamente (deducibile anche a mano dalla sidebar) — nella sidebar ogni progetto è **collassato di default** (solo pallino, nome, %): un click lo espande per gestire fasi/stream, un solo progetto aperto alla volta
- **Assenze** — sezione dedicata (collassabile) per registrare ferie/malattie tue o di collaboratori: nome persona + periodo, nessuna data obbligatoria oltre a quella; ogni persona ha una banda colorata distinta sulla timeline (indipendente da clienti/progetti), utile per vedere a colpo d'occhio chi non sarà disponibile rispetto alle scadenze
- **Stream** — un filone di lavoro dentro un progetto (es. "Collection"), puro contenitore organizzativo di Fasi
- **Fasi** (`Milestone`) — possono stare direttamente sul progetto o dentro uno Stream; le date sono **opzionali**: una fase è creabile subito senza date come contenitore di note, e comparirà come barra sulla timeline solo quando entrambe le date sono impostate. Ogni fase raccoglie N note (badge `🏁 fase#N` sulla card, click per collegare/scollegare) e ne calcola la % di completamento (note `done` / note totali). Progress aggregato: Fase → Stream → Progetto, visibile sia in sidebar sia sulla riga del progetto nel chart
- **Collegamento rapido**: nel form di creazione nota, il campo "fase" propone tutte le fasi esistenti con etichetta completa (`Progetto > [Stream >] Fase`) — niente bisogno di collegarla dopo
- **Note con scadenza** (senza fase) appaiono come ◆ sulla riga del progetto; tooltip con contenuto, data, assegnatario; click → vai alla nota
- **Progetti sfondo** (flag "Usa come sfondo") — visualizzati come bande colorate a tutta altezza (es. ferie, sprint, freeze); non hanno mai una sezione Stream, e la fase auto-creata alla scadenza non viene generata
- **Avvisi at-risk** 🔴 su fasi con `end_date ≤ oggi+7gg` e note in stato `blocked` o `waiting`
- **Zoom**: Giorno · Settimana · Mese · Auto (adattivo all'arco temporale)
- Linea verticale "oggi" sempre visibile

Eliminare un Cliente, un Progetto, uno Stream o una Fase non cancella mai le note collegate: vengono solo scollegate (il riferimento torna a "nessuno").

### Recap AI

- **🤖 Daily** — recap strutturato delle note di oggi; include le milestone Gantt attive per contestualizzare avanzamento e rischi di ritardo
- **📅 Weekly** — resume delle note degli ultimi 7 giorni con le milestone in corso
- Salvataggio automatico al termine di ogni generazione
- Lista "Ultimi recap" nella sidebar aggiornata dinamicamente dopo ogni generazione
- Click su un recap → caricato nella box senza ricaricare la pagina; orario visibile per distinguere più recap dello stesso giorno
- Modello AI: quello Ollama configurato nelle Impostazioni
- **⏰ Recap automatico** — schedulazione giornaliera o settimanale con orario e giorni della settimana configurabili dalla UI

### Gestione documenti

Ogni nota può avere uno o più file allegati. I file non vengono salvati nel database: vengono organizzati automaticamente sul filesystem in una cartella dedicata. Nel DB viene conservato solo il puntatore al percorso.

**Struttura cartelle:**

```
~/Documents/noted/           ← cartella root (configurabile)
  work/                      ← contesto
    ACME/                    ← progetto
      20260516_contratto.pdf
      20260518_specifica.docx
    _inbox/                  ← note senza progetto
      20260516_screenshot.png
  home/
    _inbox/
      20260516_ricetta.pdf
```

**Come allegare un file:**

- Dalla **tab Oggi**: pulsante 📎 nel form di aggiunta nota — seleziona uno o più file prima di inviare; vengono caricati automaticamente dopo la creazione della nota
- Su **note esistenti**: pulsante 📎 dashed che appare all'hover sulla card della nota

**Chip documento sulla card:**

- Click sul chip → apre il file nell'app di default (Anteprima, Word, ecc.)
- I chip mostrano icona tipo file + nome + dimensione
- Se il documento è già stato analizzato dall'AI, compare un indicatore 🔍 — il testo dell'analisi è visibile nel tooltip del chip

**Analisi AI documenti:**

Nella sidebar → pulsante **🔍 Analisi AI documenti**:

- Seleziona fino a 5 documenti dalla libreria del contesto attivo
- Scegli la **profondità di analisi**: Bassa (meno token) · Media · Alta (analisi approfondita)
- Aggiunge istruzioni personalizzate opzionali (es. "focalizzati sui rischi")
- L'AI restituisce: riepilogo, punti chiave, elementi suggeriti (note/todo e milestone)
- Gli elementi suggeriti si possono selezionare e creare direttamente in-app con un click
- Se viene analizzato un **singolo documento**, il riepilogo viene salvato automaticamente sul documento e mostrato come tooltip 🔍 sulla card della nota

**Nascondi task completati:**

Nel tab Oggi, pulsante **👁 done** nell'header della sezione note:
- Nasconde tutte le note con `status=done`
- Mostra un chip in fondo alla lista con il conteggio delle note nascoste (click per riaprirle)
- Lo stato viene ricordato in localStorage tra le sessioni

**Impostazioni cartella documenti:**

Nella sidebar (☰) → sezione **📁 Documenti**:
- Campo per configurare la cartella root (default: `~/Documents/noted`)
- Pulsante **📂 Apri cartella in Finder** per accedere direttamente ai file

### Backup e Ripristino

Il bottone `⬇` in alto a destra apre un menu con le opzioni di export e import.

**Esporta**

| Formato | Contenuto |
|---------|-----------|
| `SQLite (.db)` | Copia binaria del database completo — tutti i contesti, ripristinabile direttamente |
| `JSON (.json)` | Export leggibile di tutti i dati (note, recap, Gantt, contesti) — utile per migrazioni o analisi esterne |

I file vengono nominati `noted_backup_YYYY-MM-DD.db / .json`.

**Importa**

| Formato | Comportamento |
|---------|---------------|
| `SQLite (.db)` | Sostituisce il database corrente con il file caricato |
| `JSON (.json)` | Cancella tutti i dati esistenti e reinserisce quelli dal file |

Prima di ripristinare un database SQLite, noted valida il file caricato, crea una copia
automatica del database corrente con suffisso `.pre_restore_YYYYMMDDHHMMSS`, poi esegue
lo swap del file e applica le migrazioni mancanti.

⚠️ L'import JSON cancella e reinserisce i dati esistenti — viene richiesta conferma esplicita prima di procedere.

### Menu bar app (macOS)

`noted tray` aggiunge una icona 📝 nella menu bar e una hotkey globale **⌃⌥N** (Ctrl+Option+N) per inserire note anche quando sei su un'altra app.

#### Installazione

```bash
pip install -e '.[tray]'         # rumps + pynput + PyObjC/Cocoa (una tantum)

# avvio manuale (foreground, utile per debug)
noted tray                       # contesto: default
noted tray --ctx work

# avvio automatico al login (LaunchAgent)
noted tray-install               # installa e avvia
noted tray-install --ctx work    # con contesto specifico
noted tray-uninstall             # rimuove
noted restart                    # riavvia sia il server che il tray
```

Al primo avvio macOS chiederà di concedere i permessi **Accessibilità** (necessari per la hotkey globale). Vai in **Impostazioni di Sistema → Privacy e Sicurezza → Accessibilità** e aggiungi il tuo Terminale o app Python.

**Funzionamento:**

- Click sull'icona 📝 → menu con "Aggiungi nota…" e "Apri dashboard"
- **⌃⌥N** (Ctrl+Option+N) da qualsiasi app → finestra di inserimento nota
- La nota viene salvata direttamente via API REST su noted in esecuzione (`noted web` deve essere attivo)
- Notifica di conferma al salvataggio

> Per avviare il tray automaticamente al login, puoi aggiungerlo agli **Elementi login** in Impostazioni di Sistema, oppure creare un LaunchAgent separato.

---

### Scorciatoie da tastiera

| Tasto | Azione |
|-------|--------|
| `N` | Nuova nota (focus su input) |
| `1` | Tab Oggi |
| `2` | Tab Board |
| `3` | Tab Scadenze |
| `?` | Mostra scorciatoie |
| `Esc` | Chiudi / annulla modifica |
| `Enter` | Salva nota / conferma modifica |
| `Shift+Enter` | A capo nell'editor |

---

## Comandi CLI

### Note

```bash
noted add "standup: allineamento finops con Global ACN"
noted add "problema DAG scheduler" --tag airflow --project deutsche-bank
noted add "deploy entro venerdì" --due 2026-01-17 --priority high --status todo
noted add "review PR" --assignee marco
noted add "task su progetto secondario" --ctx home
```

| Opzione | Descrizione |
|---------|-------------|
| `--tag` / `-t` | Tag separati da virgola: `airflow,bigquery` |
| `--cliente` | Cliente (salvato in UPPERCASE) — se combinato con `--project` crea/collega automaticamente il progetto nel Gantt |
| `--project` / `-p` | Progetto (salvato in UPPERCASE) |
| `--priority` / `-P` | `low` \| `medium` (default) \| `high` |
| `--start` | Data inizio: `YYYY-MM-DD` |
| `--due` / `-d` | Scadenza: `YYYY-MM-DD` |
| `--status` / `-s` | `todo` \| `wip` \| `waiting` \| `blocked` \| `done` |
| `--assignee` / `-a` | Assegnatario |
| `--ctx` / `-c` | Contesto (default: `default`) |

```bash
noted list                          # ultime 20 note
noted list --tag airflow            # filtra per tag
noted list --project finops         # filtra per progetto
noted list --date 2026-01-15        # data specifica
noted list --status wip             # filtra per stato
noted list --assignee marco         # filtra per assegnatario
noted list --ctx work               # filtra per contesto

noted search "deploy"               # ricerca full-text
noted search "fattura acme" --ctx work

noted edit 42 "nuovo testo"
noted edit 42 --status done
noted edit 42 --due 2026-01-20
noted edit 42 --clear-due

noted delete 42
```

La ricerca usa SQLite FTS5 quando disponibile: cerca per termini indicizzati in contenuto, tag,
progetto e assegnatario, ordina per pertinenza e supporta prefissi di parola.

Esempio pratico:

```bash
noted add "review contratto Acme per fatturazione finale" --project ACME --ctx work
noted search "fattura acme" --ctx work
```

Prima, con `LIKE '%fattura acme%'`, questa nota poteva non uscire perché la frase esatta
non appare nel testo. Ora viene trovata perché `fattura` corrisponde al prefisso di
`fatturazione` e `acme` viene cercato anche nel progetto.

### Recap AI

```bash
noted recap                         # recap di oggi (contesto default)
noted recap --ctx work              # recap del contesto "work"
noted recap --date 2026-01-15       # recap di un giorno specifico
noted recap --weekly                # recap settimanale
noted recap --save                  # genera e salva nel DB
noted delete-recap 7
```

## Test

```bash
pytest
```

I test usano database SQLite e cartelle documenti temporanee, quindi non toccano i dati locali.
Coprono API principali, ricerca full-text, isolamento contesti, documenti, backup/restore e recap AI con mock.

### Modello AI

```bash
noted model                         # modello attivo
noted set-model llama3.2            # qualsiasi modello Ollama installato
```

### Servizio

```bash
noted install                       # avvio automatico + noted.local
noted install --port 8080
noted install --no-hosts            # non modifica /etc/hosts
noted uninstall
noted restart                       # riavvia dopo modifiche al codice
noted upgrade                       # git pull + pip install + restart
noted upgrade --no-restart
noted tray                          # menu bar app macOS con ⌃⌥N (richiede: pip install 'noted[tray]')
noted tray --ctx work
```

---

## Struttura del progetto

```
noted/
├── cli/
│   ├── main.py          # Typer CLI
│   └── installer.py     # install/uninstall (Mac/Linux/Windows)
├── db/
│   ├── models.py        # SQLModel — Note, Recap, Client, GanttProject, Stream, Milestone, Absence, Context
│   ├── engine.py        # connessione DB + migration automatica
│   ├── crud.py          # operazioni CRUD (filtrate per context)
│   ├── config.py        # configurazione (modello AI, porta)
│   └── paths.py         # percorsi dati cross-platform (platformdirs)
├── ai/
│   └── recap.py         # recap via LLM locale (Ollama) + integrazione dati Gantt
├── web/
│   ├── app.py           # FastAPI + tutti gli endpoint REST
│   └── templates/
│       └── index.html   # SPA Jinja2 — Oggi, Board, Scadenze, Gantt
└── pyproject.toml
```
