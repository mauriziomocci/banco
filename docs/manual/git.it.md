# Git

**Vedi i branch e la storia del progetto, e passi da un branch all'altro senza uscire da Banco.**

La finestra è in «Vista › Git», oppure Cmd/Ctrl + 9. A sinistra ci sono i branch, a destra la storia, e sotto il commit che scegli. In una pagina stretta i branch sono in un menu sopra la storia. I branch, e quello che ci fai, sono della cartella del progetto: un task lavora su una copia sua, dove la finestra mostra solo la storia. Lì il menu «Git» dice che branch, merge e stash si fanno dalla cartella del progetto.

![I branch, la storia e un commit](../git-window.it.png)

## Passare a un altro branch

1. Fai clic su un branch. La storia mostra i suoi commit, e tu non ti sei ancora spostato.
2. Premi «Passa a», seguito dal suo nome, sotto l'elenco, oppure fai doppio clic sul branch.

Le modifiche che non hai committato vengono con te, e Banco lo dice. Se l'altro branch dovesse sovrascriverle, git rifiuta e non si sposta niente: premi «Stash…» nel messaggio, mettile da parte e riprova.

I branch stanno sotto due titoli, «Locali» e «Remoti», e nella colonna a sinistra un clic sul titolo li ripiega: restano in vista quello in cui sei e quello che hai scelto. «Fetch» chiede al remoto che cosa c'è di nuovo. Quando passi a un branch del remoto che non è ancora su questo computer, Banco ne fa una copia locale che lo segue.

Quando un comando su un branch non si può usare resta al suo posto, spento, con il motivo. Succede, per esempio, con `team/main` quando hai già un `main` che segue `origin/main`: per lavorarci premi «Nuovo branch da qui», sotto il motivo, e dagli un altro nome.

## Creare un branch

1. Premi «Nuovo branch…» per partire da dove sei. Per partire da un altro punto, scegli «Nuovo branch da qui» nel menu di un branch o di un commit.
2. Scrivi il nome e premi «Crea».

Sei subito sul branch nuovo. Un branch che non ha ancora commit sta in cima ai «Locali», con scritto «ancora nessun commit».

## Prendere e inviare i commit

I pulsanti sono sopra i branch, quando il progetto ha un remoto.

- «Fetch» chiede al remoto le novità, e non cambia nessun tuo file.
- «Pull» porta le novità nel tuo branch. Il numero dice quanti commit aspettano. Quando sia tu sia il remoto avete commit nuovi, i pulsanti sono due: «Pull con merge» li unisce con un commit in più, «Pull con rebase» riscrive i tuoi dopo gli altri.
- «Push» invia i tuoi commit. Banco non forza mai un push: se il remoto rifiuta, fai prima un pull.

In un task «Push» è nella finestra del commit, e invia il branch in cui è la sua copia. C'è quando il progetto ha un remoto.

## Portare un branch dentro un altro

1. Passa al branch che riceve.
2. Nei tre puntini dell'altro branch scegli «Unisci in», seguito dal nome del tuo branch. «Merge…» nel menu «Git» apre lo stesso elenco.

Per il lavoro di un task c'è una strada più breve. Dopo il commit premi «Unisci…» nella finestra del commit: Banco apre la cartella del progetto con il branch del task già scelto, e non unisce niente finché lì non premi «Unisci in».

Alla fine un avviso in cima alla pagina dice «Unito in», seguito dal nome del tuo branch, oppure «Niente da unire» quando il tuo branch aveva già quei commit. Sparisce da solo dopo circa dieci secondi. Se l'ultimo commit del task non è arrivato, perché nella sua copia l'agente lavora su un altro branch, l'avviso dice dove si trova quel commit, e resta finché non lo chiudi.

«Rebase di … su questo», nello stesso menu, riscrive i commit del tuo branch sopra l'altro. Banco chiede conferma, perché da qui non si torna indietro. Non farlo con commit che altri hanno già.

Se i due branch hanno cambiato le stesse righe, git si ferma e una barra elenca i file. In ognuno scegli «Usa questa», oppure «Usa tutte e due, una dopo l'altra». Un'immagine, o un file che uno dei due branch ha eliminato, non ha righe tra cui scegliere: lì premi «Usa la versione di», seguito dal nome del tuo branch, oppure «Elimina il file». Quando non resta niente da risolvere, premi «Continua merge». «Annulla merge…» riporta il branch com'era.

## Trovare un commit

Scrivi qualche parola del messaggio, o almeno sette caratteri dell'hash, nel campo in alto e premi Invio. Per la storia di un solo file, fai clic destro sul file e scegli «Storia del file».

Ogni commit mostra il suo branch e fino a due tag. Un numero come «+3» conta gli altri nomi: apri il commit per leggerli tutti. Con Esc, o con «Torna alla storia», lo chiudi e torni alla sua riga: sotto il codice l'elenco riprende tutta la larghezza.

## Leggere le linee dei branch

Le linee accanto ai commit mostrano dove un branch si stacca e dove torna.

- Una linea blu con i punti pieni è ciò che ha il tuo branch. Se a sinistra ne hai scelto un altro, è ciò che ha quello.
- Una linea grigia con i punti vuoti è tutto il resto.
- Un punto senza linea è un commit di un branch che non ha posto: affiancate ci stanno dodici linee.

I titoli vengono prima. In un elenco stretto l'autore sparisce, e lo leggi nel commit aperto; in uno ancora più stretto spariscono anche le linee. Non ci sono nemmeno con una ricerca o nella storia di un file, perché mancano dei commit e una linea non direbbe il vero.

## Fare qualcosa con un commit

Fai clic destro sul commit, oppure premi «Azioni» accanto al suo hash.

![Il menu di un commit](../git-commit-menu.it.png)

- «Copia hash» copia l'hash intero.
- «Nuovo branch da qui» crea un branch che parte da quel commit.
- «Passa a», seguito dal nome di un branch, c'è quando un branch finisce in quel commit e ci puoi passare. Quando non puoi, il motivo è nel menu del branch.
- «Cherry-pick» rifà la stessa modifica sul tuo branch, in un commit nuovo.
- «Revert» crea un commit nuovo che toglie la modifica. Quello vecchio resta nella storia.

Gli ultimi due chiedono conferma prima di partire, e per un commit di merge non ci sono.

## Mettere da parte le modifiche

1. Premi «Stash…», scrivi che cosa sono e premi «Metti da parte le modifiche». I file tornano all'ultimo commit, quindi su un branch senza commit il pulsante è spento.
2. Per riaverle, apri di nuovo «Stash…». Fai clic su una riga per leggere che cosa contiene, poi premi «Riprendi».

«Elimina» butta via uno stash per sempre, quindi Banco chiede conferma.

## Quando non sei su nessun branch

Succede quando qualcuno apre un singolo commit dal terminale. I commit che fai lì non sono di nessun branch. Se esci, Banco dice quanti sparirebbero dalla storia: premi «Nuovo branch da qui» per tenerli, oppure «Passa lo stesso» per perderli.

Quando elimini un task la cui copia non è su nessun branch, i suoi commit non si perdono. Se nessun branch o tag li contiene già, Banco dà loro un branch nuovo, con il nome del branch del task e i primi caratteri del commit: per esempio `task/rounding-3f2a1-9c41d07b`. Se quel nome è già preso, ci aggiunge un numero. Se git non riesce a creare quel branch, Banco non elimina il task e dice perché. Le modifiche non committate spariscono con la copia.

## Che cosa Banco non fa

- Non forza un push.
- Non crea e non elimina i tag, e non li elenca a parte: li vedi sui loro commit.
- Non elimina un branch sul remoto. «Elimina» toglie la tua copia, e chiede di nuovo quando i suoi commit non sono nel branch in cui sei.
- Non ti dice che una cartella non si può leggere, come una cartella di dati creata da un container come root: ciò che è cambiato dentro manca da «Commit», senza una parola. Per vederlo: togli i permessi (`chmod 0`) a una cartella del progetto che `.gitignore` non nomina e apri «Commit».
