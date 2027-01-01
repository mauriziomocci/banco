<h1><img src="assets/banco.svg" alt="" height="40"> Banco</h1>

[Read in English](README.md)

Un IDE classico con gli agenti dentro. Albero dei file, editor, debugger, terminale, Docker, Kubernetes e commit stanno dove li cerca chi usa PyCharm, con le scorciatoie più usate (sono elencate più sotto). In più, ogni task ha un agente che lavora su una copia isolata del repository.

Gira nel browser, sul tuo computer o su un tuo server, con l'abbonamento Claude, l'API Anthropic, LM Studio o qualsiasi API compatibile OpenAI. L'interfaccia è in inglese, italiano, francese, spagnolo e tedesco.

![Editor con le differenze del task](docs/editor.png)

## Cosa offre

- **Editor.** Scrivi direttamente nel file e si salva da solo. Due file possono stare affiancati, ogni metà con le sue schede (tasto destro su una scheda, **Apri a lato**). Python, TypeScript, Java, HTML, CSS, JSON, YAML, SQL e Markdown hanno i loro colori, gli stessi in ogni linguaggio, nel tema chiaro e in quello scuro. Completamento, vai alla definizione, ricerca, differenze modificabili sul posto.
- **Interprete locale o in container.** Esecuzione, debug, test, verifiche e `manage.py` girano nel virtualenv, in un servizio Docker Compose o in un'immagine Docker.
- **Refactoring.** Rinomina, estrai, inline, sposta, cambia firma, con anteprima di ogni modifica.
- **Debugger.** Python, Node e Java: breakpoint, passi, variabili ed espressioni. Python anche dentro il container.
- **Database.** PostgreSQL, PostGIS e SQLite: struttura, dati, query, diagramma. In sola lettura finché non decidi altro.
- **Django.** Endpoint con la loro view, client HTTP, comandi `manage.py`, test avviabili dal margine.
- **Docker e Kubernetes.** Servizi, log, terminale nei container, pod, manifest confrontati prima di applicarli.
- **Documenti.** Anteprima di Markdown, diagrammi Mermaid, PDF, Word, CSV e immagini, con esportazione in PDF.
- **Git.** Lavori nella tua cartella, sul branch in cui si trova. Cambio branch, fetch, pull, push, merge, rebase, stash, conflitti, cronologia, autori delle righe, commit parziale.
- **Terminali.** Quanti ne servono, in schede che restano vive quando chiudi la finestra.
- **Task isolati.** Ognuno ha il suo worktree git, il suo branch e la sua conversazione. La tua cartella di lavoro non viene toccata.
- **Controllo sul lavoro degli agenti.** Verifiche automatiche, revisione da parte di un secondo modello, punti di ripristino. Una verifica fallita o non aggiornata blocca il commit.
- **Spec Kit incluso.** Specifica, chiarimenti, piano, attività e realizzazione con [GitHub Spec Kit](https://github.com/github/spec-kit), in ogni progetto e con qualunque modello.
- **Prima un piano.** L'agente legge il codice e propone un piano: lo modifichi, lo commenti, lo approvi, e solo dopo si tocca il codice.
- **Prove.** L'agente usa il debugger vero, le richieste HTTP e un browser. Quello che ha eseguito resta accanto al diff, con l'indicazione di quale versione del codice riguarda.
- **Sessioni persistenti.** I turni interrotti da uno spegnimento riprendono quando riavvii Banco. Claude Code cancella le sue conversazioni dopo un mese: Banco tiene una copia di quelle dei suoi task in `~/.banco/sessions` finché il task esiste, e la rimette al suo posto quando manca. La copia contiene ciò che l'agente ha letto e sparisce con il task; l'originale in `~/.claude/projects` resta finché Claude Code non lo pulisce. Un disco rotto resta scoperto.

## Installazione

Servono macOS o Linux, git e Python 3.12 o successivo (su Mac: `brew install python@3.13`). Node non serve.

```sh
git clone https://github.com/mauriziomocci/banco.git
cd banco
./banco
```

Il primo avvio installa le dipendenze. Poi apri http://localhost:8765 e crea il tuo account. Dopo il primo account la registrazione si chiude, perché chi ha un account vede gli stessi progetti e può eseguire comandi. Per aggiungerne altri avvia Banco con `BANCO_SIGNUP=1`, sempre da questa macchina.

| Comando | Cosa fa |
| --- | --- |
| `./banco app` | Crea l'app per il Mac in `~/Applications` (scarica Electron, circa 120 MB, solo la prima volta). Un clic avvia Banco e apre la finestra |
| `./banco` | Avvia il server nel Terminale |
| `./banco open` | Avvia il server in background, se serve, e apre la finestra. Se il server è più vecchio del codice riparte, e i turni riprendono |
| `./banco stop` | Ferma il server e i programmi che stava eseguendo, anche nei container. I container avviati dalla loro finestra restano, e così i servizi che Compose avvia come dipendenze. Le sessioni riprendono al prossimo avvio |
| `./banco update [FILE]` | Aggiorna Banco, dal remoto o da un file `.bundle` |
| `./banco login` | Collega il tuo abbonamento Claude, se `claude` non è già collegato su questa macchina |
| `./banco password UTENTE` | Cambia la password |

Per aggiornare: `./banco update`, oppure `./banco update FILE.bundle` se la versione nuova ti arriva come file. Banco si ferma, scarica il codice, aggiorna dipendenze e dati, ricrea l'app se l'avevi e riparte; le sessioni riprendono. Se un passaggio fallisce, o lo interrompi, torna in funzione la versione di prima con i suoi dati. L'aggiornamento non parte se la cartella di Banco ha modifiche non committate o non è sul branch `main`. Se cambi il `PATH` o sposti la cartella, riesegui `./banco app`.

## Come si usa

Banco parte in inglese. Scegli un'altra lingua quando accedi, o dall'ingranaggio in alto a destra: finestre, menu e messaggi cambiano insieme. I comandi del terminale e i menu dell'app per Mac sono solo in inglese. I nomi salvati nel progetto, come una configurazione di avvio o un task, restano come sono stati scritti. L'agente risponde nella lingua in cui gli scrivi.

### 1. Aggiungi un progetto

Scegli **Aggiungi progetto**, apri le cartelle fino a un repository git con almeno un commit e premi **Aggiungi**. Banco ti chiede se ti fidi del progetto, perché da quel momento esegue gli strumenti che trova nella cartella. Riconosce verifiche e configurazioni di avvio per Python, Django, Node, React e Java.

Il progetto si apre sulla tua cartella, come in ogni IDE: vedi e modifichi i file veri, sul branch attuale, comprese le modifiche non committate.

### Git

Il nome del **branch**, in basso a sinistra, apre l'elenco dei branch locali e remoti. Da lì cambi branch, ne crei uno, fai fetch, pull, push, merge e rebase. Prima di un rebase Banco chiede conferma, perché riscrive i tuoi commit con un hash nuovo. **Stash…**, nel menu Git e sotto i branch nella finestra Git, mette da parte le modifiche e apre quelle che ci sono già: con un clic su uno stash ne vedi i file, anche quelli nuovi, prima di riprenderlo. Nella copia di un task queste voci non sono nel menu, e una riga dice dove si trovano. **Merge…** nel menu Git apre lo stesso elenco, pronto a unire nel branch in cui sei. Alla fine Banco dice in quale branch ha unito, o che non c'era niente da unire. Se l'ultimo commit del task non è arrivato, perché nella copia l'agente lavora su un altro branch, dice dove si trova. Cerca nei 20 task più recenti e negli ultimi 500 commit: oltre, o se una lettura non riesce, dice solo che il branch è lì. Se un merge, un rebase, un cherry-pick o un revert trova conflitti, una barra elenca i file. Nel codice ogni conflitto mostra le due versioni, con il nome del loro branch: **Usa questa** ne tiene una, **Usa tutte e due, una dopo l'altra** tiene entrambe, e annullando il conflitto torna. **Risolvi con l'agente** scrive la richiesta nella conversazione, dove la rileggi prima di inviarla, e l'agente lavora con il modello, le istruzioni e le skill che ha sempre. Un file risolto resta nella barra: con un clic vedi le due versioni e, in mezzo, quello che c'è adesso nel file; **Riapri il conflitto** lo riporta com'era. **Continua** si accende quando non resta niente da risolvere, e **Annulla** chiede conferma; quello che hai corretto resta nella storia locale. Per un'operazione fatta qui, il messaggio di commit parte da quello che git ha pronto, se non ne hai già scritto uno.

- **Commit** (Cmd/Ctrl + K): scegli i file con le caselle, committa, invia, oppure aggiungi all'ultimo commit se non è mai stato inviato. In un task **Push** c'è quando il repository ha un remoto, e invia il branch in cui è la copia, o l'ultimo in cui è stata quando non è su nessuno; **Annulla commit** c'è finché un altro branch non ha quel commit. Dopo il commit Banco dice che il lavoro è nella copia, e **Unisci…** apre la cartella del progetto sulla finestra che unisce, con il branch del task già scelto: vedi dove va prima di premere. Aspetta le verifiche e i commenti come fa il commit, e lascia il posto alla merge request quando hai inviato. Cmd/Ctrl + Invio nel messaggio fa il commit. I file nuovi partono senza spunta, anche quelli creati dall'agente nella cartella del progetto: un file privato resta fuori finché non lo dici tu. Durante un merge i suoi file entrano comunque, e Banco non sa dirti quali dei nuovi sono.
- **Git** (Cmd/Ctrl + 9) occupa la pagina. Quello che non hai ancora committato è la prima riga, e apre il commit.
  - A sinistra ci sono i branch: un clic mostra i commit di quello scelto senza spostarti, un doppio clic, o **Passa a…** sotto l'elenco, ti ci porta, i tre puntini dicono che cos'altro puoi farci. Un branch remoto riceve la sua copia locale, a meno che un altro branch abbia già quel nome: in quel caso il comando resta spento, con accanto il motivo e **Nuovo branch da qui**. Le modifiche non committate vengono con te; dove andrebbero sovrascritte, git rifiuta e non si sposta niente. Quando non sei su nessun branch, Banco dice quanti commit resterebbero senza nome e prima di uscire ti propone di farne un branch. Per questo rilegge la cartella subito prima: non vede solo un commit fatto dal terminale tra quel momento e il cambio. Quando i branch sono più di dodici, un campo sopra l'elenco li filtra per nome. Su una pagina stretta i branch sono in un menu, con lo stesso comando accanto.
  - Le frecce scorrono i branch e i commit, e Tab esce dall'elenco. Dove il commit prende il posto dell'elenco lo apre Invio, e tornando indietro ritrovi la riga in cui eri.
  - A destra la storia, dove cerchi per messaggio o per hash, e sotto il commit con i suoi file, uno alla volta. Un hash vuole almeno sette caratteri, e quando un commit ce l'ha vedi solo quel commit, non i messaggi che lo citano. Le linee accanto ai commit mostrano dove i branch si staccano e dove tornano: quelle blu, con il punto pieno, sono ciò che ha il branch in cui sei, o quello che hai scelto. C'è posto per dodici linee: oltre, un commit ha il suo punto e nessuna linea. I titoli vengono prima: dove l'elenco è più stretto di 900 px l'autore si legge solo nel commit aperto, e sotto i 600 px le linee non ci sono. Con una ricerca, o nella storia di un file, le linee non ci sono, perché mancano dei commit. Un commit mostra il suo branch e i suoi tag, e conta gli altri nomi: aperto, li dice tutti. Il clic destro su un commit, o **Azioni** accanto al suo hash, apre lo stesso menu: copiare l'hash, creare un branch da lì, passare al branch della sua etichetta, cherry-pick e revert. Un commit che cambia cose già presenti non viene portato di nuovo: Banco lo dice e non lascia niente a metà. Per un progetto su GitLab, fuori dal branch principale, **Apri merge request…** nel menu **Git** ne prepara una. Il pulsante in alto la riporta sotto il codice. Per un solo file: tasto destro, **Storia del file**. Il [capitolo del manuale](docs/manual/git.it.md) procede passo per passo.
- **Autori**, sopra l'editor o con il tasto destro sul margine sinistro, mostra chi ha scritto ogni riga, con giorno e ora. Un clic sull'autore apre il commit sotto il codice; da tastiera è **Codice > Commit di questa riga**. Il menu del margine apre anche la storia del file e il breakpoint, e manda a capo le righe lunghe.

Nella tua cartella le verifiche avvisano ma non bloccano il commit. Nei task lo bloccano.

![La cronologia git](docs/git.png)

### 2. Apri un task

Un task serve quando vuoi far lavorare un agente senza toccare la tua cartella: ha un branch suo e una copia dei file, che parte dall'ultimo commit del branch di partenza.

Premi **Nuovo task** e scrivi cosa va fatto, oppure scegli **Apri senza agente** per lavorare a mano. Scegli il modello, i permessi (modifica i file e chiede per i comandi, chiede sempre, solo piano) e i subagenti, compresi quelli che hai in `~/.claude/agents`. Un subagente ha solo gli strumenti che il suo file dichiara con `tools` e `disallowedTools`, qualunque sia il modello; se non li dichiara li ha tutti. Se Banco non riesce a leggere quei due campi fino in fondo, il subagente resta senza strumenti; gli agenti della tua cartella personale, e quelli di un progetto di cui hai accettato le impostazioni, li legge Claude Code da sé quando è lui a lavorare, con le sue regole. Una regola per alcuni comandi, come `Bash(git diff *)`, dà o toglie tutti i comandi, e un subagente che ha i comandi può anche scrivere file con quelli. Fra quelli di Banco, `explorer` legge soltanto e `code-reviewer` legge ed esegue comandi.

Con **Prima un piano** l'agente non modifica niente finché non approvi. Il piano compare a destra: lo correggi a mano, oppure selezioni un punto e lo commenti.

La conversazione sta a destra e il suo bordo si trascina: con un doppio clic riprende la sua larghezza. Senza file aperti prende il posto dell'editor. **Allarga** fa lo stesso con i file aperti, e aprire un file la rimette di lato. Il suo titolo, in testa, apre le altre conversazioni del progetto; i tre puntini aprono al suo posto il piano, i subagenti e Spec Kit. Il riquadro in cui scrivi dice dove lavora l'agente e contiene il modello, i permessi e la freccia che invia: il pulsante del modello elenca quelli della sua connessione, con la versione, e le altre connessioni. **Modello predefinito** lascia la scelta alle impostazioni di Claude Code. Con Claude scegli anche l'impegno, da basso a massimo: più è alto, più il modello ragiona e consuma. Un modello di un'altra connessione riparte da un riepilogo della conversazione, scritto da Banco: che cosa hai chiesto, che cosa ha risposto, il piano, i file cambiati e le verifiche. La riga **Riepilogo** mostra il testo che riceve, prima che mandi il messaggio dopo. Quando l'agente vuole eseguire un comando puoi consentirlo, consentirlo per tutto il turno, oppure negarlo e dire cosa fare invece. Tutto il turno vuol dire quello stesso comando, o le modifiche a quello stesso file, e niente dopo il turno. Con Claude Code valgono le tue impostazioni, le tue skill e i tuoi hook: di quello che un hook dice al modello quando una conversazione comincia, in cima trovi una riga, al massimo di 200 caratteri. Anche gli hook e i server MCP scritti nel progetto partono da soli, quando comincia una conversazione: aggiungi solo progetti del cui autore ti fidi. Il **+** nel riquadro del testo prepara le richieste più comuni: test, documentazione, diagrammi, Docker, Kubernetes. Mentre l'agente lavora i file sono in sola lettura. Fra due risposte una riga grigia conta ciò che l'agente ha chiesto di fare («Ha chiesto 3 modifiche, 2 comandi»): si apre sull'elenco. La riga non dice com'è finito. I file nominati in una risposta si aprono nell'editor. I pezzi di codice e l'ultima risposta di un turno hanno un pulsante per copiarli, dove il browser lo permette: su questa macchina o in https. Una pagina che l'agente ha salvato come prova ha una piccola immagine che apre quella intera.

**Nuovo task**, nella barra in alto, comincia un lavoro da qualunque finestra. **Task** (⌘2) è l'albero delle conversazioni di tutti i progetti. Un task creato con **Nuovo task da qui…** resta sotto quello da cui nasce. Un punto colorato e una parola dicono chi lavora, chi aspetta te e che cosa è da rivedere, e **Rispondi** risponde a una richiesta senza lasciare il task aperto. Il menu di una riga rinomina, archivia e riporta. Un task archiviato conserva file, branch e conversazione.

### Backlog

La finestra **Backlog** (Cmd/Ctrl + 7) tiene quello che resta da fare in un progetto, in sei colonne, da «Backlog» a «Fatte». Per una **Nuova voce** basta una riga. Con un clic su una scheda la apri: lì correggi il testo, scegli la colonna e la priorità, oppure la elimini. Per spostare una scheda la trascini con il mouse, premi Alt e una freccia, oppure scegli dal suo menu: i tre punti, o il tasto destro. La ricerca guarda nei titoli e nelle descrizioni. Prima di aprire una cartella, la stessa bacheca si apre con un pulsante dalla pagina del progetto.

### Spec Kit

La finestra **Spec Kit** (Cmd/Ctrl + 4) guida un passo alla volta: specifica, chiarisci, piano tecnico, attività, controllo di coerenza, realizza, verifica cosa manca. Ogni passo si apre quando esiste il documento che gli serve. I documenti finiscono in `specs/` e si committano; gli script restano fuori dal repository. Se il progetto ha già il suo Spec Kit, Banco usa quello.

![I passi di Spec Kit](docs/speckit.png)

### Prove

La finestra **Prove** raccoglie comandi, richieste, schermate e punti di debug. A ognuna Banco associa la versione del codice: prima della modifica, attuale o superata. Il browser degli agenti raggiunge solo `localhost` e richiede Chrome, Chromium, Edge o Brave. L'agente chiede prima di eseguire un comando, avviare il debugger, valutare un'espressione nel programma fermo, inviare una richiesta che può cambiare qualcosa o fare clic in una pagina. Con Claude Code, una regola `allow` nelle tue impostazioni, o in quelle del progetto, può rispondere al posto tuo: guarda la cartella `.claude` di un progetto che non è tuo.

### 3. Scrivi codice

I file stanno a sinistra: doppio clic per aprire, tasto destro per creare, rinominare o eliminare. Clic sul margine per un breakpoint, sulla freccia accanto a un test per avviarlo.

| Scorciatoia | Azione |
| --- | --- |
| Maiusc due volte | Vai al file |
| Cmd/Ctrl + Maiusc + F | Cerca nei file |
| Cmd/Ctrl + B, o clic con Cmd/Ctrl | Vai alla definizione |
| Alt + Invio | Chiedi all'agente sulle righe selezionate |
| Maiusc + F10, Maiusc + F9 | Esegui, avvia il debug |
| F8, F7, Maiusc + F8, F9 | Riga successiva, entra, esci, riprendi |
| Cmd/Ctrl + K | Commit |
| Cmd/Ctrl + 9 | Cronologia git |
| Cmd/Ctrl + W | Chiudi il file (nell'app) |
| Alt + F12 | Terminale |
| Cmd/Ctrl + Alt + R | Comandi `manage.py` |
| Cmd/Ctrl + 1, 2, 3, 4, 5 | Progetto, task, conversazione, Spec Kit, debug |
| Cmd/Ctrl + 7 | Backlog |

Banco mostra le scorciatoie come sono sulla tua tastiera. Nel terminale, fuori dal Mac, Ctrl con una lettera resta alla shell: Ctrl + K lì taglia la riga.

La striscia a sinistra ha le finestre che servono di più; i tre puntini in fondo aprono le altre: endpoint, backlog, database, Docker, Kubernetes, prove. Un file cambiato dall'ultimo commit ha la lettera di git accanto al nome: M, A o R.

Tutto si raggiunge anche dai menu in alto, con la scorciatoia accanto. **Aiuto** le elenca.

Gli errori compaiono sottolineati mentre scrivi: Ruff e Pyrefly (controllo dei tipi) per Python, il compilatore TypeScript per JavaScript e TypeScript. Passando sopra trovi la correzione, quando c'è. **F2** va al prossimo. Per i tipi Banco prende dalla configurazione di Pyrefly nella radice del progetto solo le regole del controllo: il preset, i tipi di errore, la versione di Python e la piattaforma, come si ricavano i tipi non scritti, che cosa fare con le funzioni senza tipi, con gli import che mancano e con le righe da ignorare. Se il Pyrefly di Banco non ne conosce una, non ne vale nessuna. I tipi di Django stanno in un pacchetto a parte, `django-stubs`: se l'ambiente del progetto non ce l'ha, Banco non dice niente di ciò che arriva da Django, invece di scambiare il campo di un modello per un errore. Non legge percorsi di ricerca, file esclusi, sotto-configurazioni e programmi, né le configurazioni delle cartelle interne, e usa l'ambiente virtuale del progetto: un file del progetto non deve avviare programmi. Per lo stesso motivo non ci sono tipi quando la cartella temporanea del sistema sta dentro il progetto.

### Refactoring

Tasto destro nell'editor, oppure le scorciatoie di PyCharm. Vedi sempre un'anteprima e scegli cosa cambiare. **Annulla l'ultimo refactoring** riporta tutto com'era. Rinominando dal codice un modulo o un pacchetto Python cambia nome anche il suo file o la sua cartella.

| Scorciatoia | Azione |
| --- | --- |
| Maiusc + F6 | Rinomina |
| Cmd/Ctrl + Alt + V, M | Estrai variabile, estrai funzione |
| Cmd/Ctrl + Alt + N | Inline |
| F6, Cmd/Ctrl + F6 | Sposta in un altro modulo, cambia firma (solo Python) |
| Alt + F7 | Trova utilizzi |
| Ctrl + Alt + O, Cmd/Ctrl + Alt + L | Ottimizza import, riformatta |

Nella rinomina le occorrenze certe sono già selezionate. Quelle in stringhe, template e commenti, o di cui non si conosce il tipo, sono a parte e le scegli tu. Per Java e gli altri linguaggi la rinomina cerca solo il testo.

La **storia locale**, nel menu di un file, conserva per 60 giorni la versione prima di ogni modifica fatta da Banco, anche se non committata. Conserva anche un file ignorato da git, come `.env`, quando un branch, un merge o un pull ne porta un altro con lo stesso nome: git ci scrive sopra senza chiedere. I file oltre 1,5 MB e i link non vengono conservati. I file eliminati si ritrovano dal menu File.

### Database

La finestra **Database** trova da sola le connessioni di Django, e quelle verso un servizio Compose passano dalla porta pubblicata. Ne puoi aggiungere altre.

- Ogni connessione è in sola lettura finché non attivi **Scrittura**. Se sembra di produzione devi scriverne il nome.
- Quello che modifichi resta in sospeso finché non premi **Salva nel database**. Dopo 5 minuti si annulla. Per questo `BEGIN`, `COMMIT`, `COPY`, `ATTACH` e simili qui non si possono usare.
- La sola lettura ferma le scritture nel database, non le funzioni che agiscono fuori, come `dblink` o `lo_export`. Per un database di produzione usa un utente che può solo leggere.
- Doppio clic su una cella prepara la query di modifica. **Diagramma** disegna le tabelle e i loro legami.
- **All'agente** passa solo la struttura, mai i dati.

![La finestra Database](docs/database.png)

### 4. Esegui e fai debug, anche in Docker

Le **configurazioni di avvio** si scelgono e si modificano dal menu in alto. Quelle Python si seguono col debugger. Anche i comandi che iniziano con `node`, `npm`, `npx`, `yarn`, `pnpm`, `java`, `mvn` o `gradle`, ma solo su questa macchina. Per Java serve un JDK 17 o successivo.

**Se manca qualcosa, Banco lo dice prima di partire.** Quando il progetto non ha un `.venv` o un `venv` e al Python di questa macchina mancano i suoi pacchetti, una finestra li elenca e indica le due strade: i servizi Compose tra cui scegliere e i comandi che creano l'ambiente. La copia di un task ha solo ciò che è in un commit del branch di base: senza il file Compose non viene proposto nessun servizio, e Banco dice quali servizi della cartella del progetto la copia non ha ancora. I pacchetti li legge da `requirements.txt`, da una cartella `requirements` o da `pyproject.toml`, e la versione di Python dal `Dockerfile`, da `.python-version` o da `requires-python`; non confronta le versioni dei pacchetti già installati. L'ambiente è della cartella del progetto: se la copia di un task chiede altri pacchetti, i comandi indicano l'elenco della copia, oppure dicono che cosa portare prima nella cartella. Banco non installa niente da solo. Le finestre **Endpoint** e **Database** lo spiegano allo stesso modo, e rileggono il progetto quando scegli dove gira. Una configurazione di tipo **Comando** parte così come l'hai scritta, senza controlli.

L'**interprete** del progetto è in **Impostazioni progetto**: questa macchina, un servizio del file Compose o un'immagine Docker. Se nessun file ha il nome abituale, Banco riconosce anche quello per questa macchina, come `docker-compose.local.yml` o `compose.dev.yaml`; se sono più di uno li nomina e non sceglie. Una configurazione può usare un interprete diverso. Con un container:

- il codice del task viene montato in `/app`, o nella cartella che indichi;
- partono anche i servizi da cui dipende, come il database;
- il debugger non richiede modifiche all'immagine: `debugpy` lo porta Banco;
- anche le verifiche girano lì, tranne i comandi `docker`, `kubectl` e `git` e quelli che iniziano con `host:`;
- se cambi il Dockerfile, **Avvia tutto** nella finestra Docker ricostruisce le immagini;
- le porte sono quelle del servizio, quindi ferma il servizio prima di avviarlo in debug.

![Il debugger fermo in un container](docs/debug.png)

Il completamento legge la libreria standard e i pacchetti del `.venv` (o `venv`) del progetto, non quelli nel container: per averlo sulle dipendenze serve anche un `.venv` locale.

**Docker** avvia i servizi Compose o il Dockerfile dal worktree del task, con stato, porte, log e terminale. **Kubernetes** mostra pod, deployment e servizi del contesto scelto. Prima di applicare un manifest vedi le differenze, e se il contesto sembra di produzione devi scriverne il nome.

Se su questa macchina girano due Banco, ognuno con la sua `BANCO_HOME`, un task nuovo ha in Docker un nome che nessun altro ha. Un task creato prima di questa versione può avere lo stesso nome di uno dell'altro Banco: in quel caso Banco non tocca i servizi avviati da un'altra cartella, e lo dice.
Per un task così restano scoperti:

- la stessa cartella aperta dai due Banco, e un container creato da una versione che non lo etichettava;
- i volumi e le immagini che Compose lascia senza container;
- l'altro Banco, se non è ancora aggiornato: tocca i servizi di questo senza chiedere;
- l'altro Banco che avvia i suoi servizi mentre qui `docker compose up` scarica le immagini;
- i comandi che tu o un agente scrivete a mano.

Per ogni task, la finestra Database guarda prima i servizi che hai avviato tu con `docker compose`, qualunque sia la loro cartella.

![I servizi Docker Compose](docs/docker.png)

### 5. Rivedi e committa

**Commit** elenca i file cambiati e li apre con le differenze. Puoi correggerli lì, commentare una riga con il **+** sul margine e inviare i commenti all'agente, o chiedere una revisione a un altro modello. I file `.env` e le chiavi restano fuori da ciò che Banco manda al revisore, e la conversazione dice quali; un modello che ha gli strumenti può comunque aprire da solo un file del progetto. **Torna a prima**, su un messaggio, riporta i file a quel punto.

Il commit si apre quando le verifiche passano e non ci sono commenti aperti. Dopo puoi annullarlo, inviare il branch al remoto o unirlo a quello della cartella del progetto.

### Documenti

Markdown e Mermaid si vedono accanto al codice mentre scrivi. **Esporta PDF** usa la stampa del browser.

![Markdown con un diagramma](docs/documents.png)

## Modelli

Si gestiscono da **Modelli**. Ogni task può usarne uno diverso.

| Tipo | Motore | Note |
| --- | --- | --- |
| Abbonamento Claude | Claude Code | Usa il login della macchina e i limiti del tuo piano |
| API Anthropic | Claude Code | Chiave della Console, a consumo |
| LM Studio o API compatibile OpenAI | Banco | LM Studio, Ollama, OpenAI, OpenRouter e simili |
| API compatibile Anthropic | Claude Code | Anthropic non dà supporto per i modelli non Claude |

**LM Studio:** avvia il server locale, carica un modello che sappia usare gli strumenti con almeno 32.000 token di contesto, poi apri Modelli, LM Studio, e scegli il modello.

Il motore di Banco ha strumenti per file, ricerca, comandi, subagenti, debugger, richieste e browser. Server MCP e skill ci sono solo con Claude Code, che usa anche i tuoi `CLAUDE.md` e i permessi già impostati. Ciò che è Banco a dare a un modello, cioè il `CLAUDE.md`, gli agenti e i passi di Spec Kit di un progetto, deve stare dentro il progetto: un collegamento a un file che sta altrove viene saltato. Claude Code legge da solo quei file, insieme a skill, comandi, workflow e stile delle risposte, e seguirebbe questi collegamenti: Banco gli dice quali lasciare fuori, anche negli altri repository dello stesso lavoro. Verificato con Claude Code 2.1.358: un'altra versione può leggere altri file, o non seguire ciò che Banco le dice. In quel progetto resta spenta anche una tua skill, o un tuo agente, con lo stesso nome di uno lasciato fuori. La conversazione elenca i file lasciati fuori.

Un progetto può portare le sue impostazioni per Claude Code: `.claude/settings.json`, `.claude/settings.local.json` e `.mcp.json`. Possono eseguire comandi e avviare programmi, quindi Banco te le mostra e le usa solo dopo il tuo sì. Claude Code legge anche i `.mcp.json` delle cartelle sopra il progetto e, in un worktree di git, le impostazioni locali del suo repository: Banco mostra anche quelli. Il sì vale per tutto il progetto finché uno di quei file non cambia, il no per una sola conversazione. Dopo un no l'agente ha ancora i primi 12.000 caratteri di `CLAUDE.md` e gli agenti del progetto che stanno nella sua squadra, ma non le skill del progetto, i suoi server MCP, `.claude/rules` e `CLAUDE.local.md`, e ciò che quelle impostazioni vietano all'agente non è vietato. Quando uno di quei file supera 1 MB o non è un testo, Banco non può mostrartelo: l'agente non parte finché non lo accorci, lo correggi o lo togli. Le impostazioni non possono cambiare l'indirizzo della connessione che hai scelto. Dopo un sì i loro comandi e i loro server girano con i tuoi permessi, come qualunque programma che avvii, e possono leggere ciò che leggi tu, anche il tuo login: di' di sì solo a chi conosci. Una skill o un comando che porta permessi o hook suoi chiede quando l'agente vuole usarlo; dopo il tuo sì non chiede più niente.

Banco ignora `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` e `ANTHROPIC_BASE_URL` della shell, così l'abbonamento non diventa un addebito a consumo per sbaglio. Le chiavi stanno in `~/.banco/keys.json`, leggibile solo da te.

## Su un server

Per far lavorare le sessioni a computer spento, installa Banco su una macchina sempre accesa, con `./banco` oppure con Docker:

```sh
cp .env.example .env      # imposta utente, password e cartella dei progetti
docker compose up -d --build
```

- **Abbonamento:** esegui `claude setup-token` sul tuo computer e metti il risultato in `CLAUDE_CODE_OAUTH_TOKEN`.
- **I progetti** si vedono sotto `/projects` e devono essere scrivibili dall'uid 1000.
- **LM Studio sullo stesso server:** usa `http://host.docker.internal:1234/v1`.
- **Docker e interpreti in container:** qui non funzionano, perché servirebbe il socket di Docker, che equivale a dare i permessi di root. Se ti serve, usa `./banco`.

> **Banco dà accesso a una shell. Non esporlo mai direttamente su internet.** La porta ascolta solo in locale: raggiungila con `ssh -L 8765:localhost:8765 server`, una VPN o un proxy HTTPS. Dietro un tunnel o un proxy i dieci tentativi di accesso al minuto sono in comune fra tutti.
>
> **I cookie non distinguono le porte.** Il browser manda la sessione di Banco anche agli altri server aperti su `localhost`: avvia in locale solo programmi di cui ti fidi.

## Variabili

| Variabile | Predefinito | Significato |
| --- | --- | --- |
| `BANCO_HOME` | `~/.banco` | Database, chiavi e worktree |
| `BANCO_HOST`, `BANCO_PORT` | `127.0.0.1`, `8765` | Dove ascolta |
| `BANCO_MAX_SESSIONS` | `4` | Sessioni in parallelo, circa 1 GB l'una |
| `BANCO_AUTO_RESUME` | `true` | Riprende i turni interrotti |
| `BANCO_IDE_COMMAND` | `open -a PyCharm` su Mac | Comando di "Apri nell'IDE" |
| `BANCO_CLAUDE_CLI` | quella inclusa | Un'altra CLI di Claude Code |
| `BANCO_BROWSER` | quello installato | Il browser degli agenti |
| `BANCO_SIGNUP` | solo il primo account | `1` apre la registrazione di altri account da questa macchina, `0` la chiude del tutto |
| `BANCO_CHECK_TIMEOUT` | `900` | Secondi per ogni verifica |

I nuovi worktree ricevono `.env` e `node_modules` del progetto, e i comandi usano il suo `.venv`. Un `.env` che è un collegamento a un file fuori dal progetto resta un collegamento. Se la regola che ignora `.env` non è ancora nel branch da cui parte il worktree, Banco la aggiunge a `.git/info/exclude`, così il task non mette il file in un commit; se quel branch contiene `!.env`, il worktree non lo riceve. Se il progetto è installato lì per essere modificato (`pip install -e`), un comando lanciato nella copia di un task importa il codice della copia, non quello della cartella del progetto; un pacchetto che il task ha eliminato o rinominato si trova ancora nella cartella del progetto. Con un interprete in un container non cambia niente. Per il resto c'è il comando di preparazione nelle impostazioni del progetto.

## Stato

La versione 1.0 è nuova. I test automatici girano su Linux e macOS con modelli simulati, un debugger vero, container veri e PostgreSQL. Sul Mac ho provato davvero l'app, con chiusura e riapertura mentre un agente aspetta, e un turno con Claude: piano, debugger, browser, prove e il primo passo di Spec Kit. Kubernetes è stato provato con un `kubectl` simulato. LM Studio, un cluster vero e l'immagine Docker di Banco vanno ancora provati.

Nel server ci sono già, senza ancora una finestra: Jira, rilasci guidati, analisi delle migrazioni, Celery e RabbitMQ, mappa, Markdown in Word, tentativi a confronto, task su più repository.

## Sviluppo

```sh
.venv/bin/pip install pytest pytest-django pytest-asyncio ruff
.venv/bin/pytest && .venv/bin/ruff check .
cd frontend && npm ci && npm run build
```

Un solo processo ASGI: Django e DRF per l'API, un WebSocket per gli eventi e un event loop in background per ciò che dura più di una richiesta. Le regole stanno in `workbench/services/`. Le convenzioni sono in `CLAUDE.md`, le prove nel browser in `e2e/`. I motori degli agenti stanno in `workbench/services/engines/`, dietro l'interfaccia `Engine`. L'interfaccia compilata è in `workbench/web`: ricompilala quando cambi `frontend`. La compilazione scrive anche le licenze dei pacchetti da cui la pagina dipende, in `workbench/web/licenses.md`.

## Licenza

**Puoi usare, modificare e condividere Banco gratis, anche al lavoro: è sotto la [Mozilla Public License 2.0](LICENSE).** Se dai ad altri un Banco modificato, i file di Banco che hai cambiato restano aperti con la stessa licenza. Quello che scrivi con Banco è tuo e non c'entra con questa licenza.

Copyright 2026 Maurizio Mocci. Per ogni file di Banco vale l'avviso ufficiale, che esiste solo in inglese:

> This Source Code Form is subject to the terms of the Mozilla Public
> License, v. 2.0. If a copy of the MPL was not distributed with this
> file, You can obtain one at https://mozilla.org/MPL/2.0/.

Le parti fatte da altri tengono la loro licenza. Spec Kit, in `workbench/speckit`, è di GitHub, con [licenza MIT](workbench/speckit/LICENSE). I pacchetti da cui la pagina dipende sono in [`workbench/web/licenses.md`](workbench/web/licenses.md), ognuno con il suo testo. I pacchetti Python si installano dai loro autori, ognuno con la sua, e così i tre programmi che Banco scarica quando servono: TypeScript, il debugger per Node (js-debug) ed Electron. Uno dei pacchetti Python, il Claude Agent SDK, porta con sé Claude Code, che non è open source: valgono le condizioni di Anthropic.
