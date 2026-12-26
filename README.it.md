# Banco

[Read in English](README.md)

Un banco di lavoro per sviluppare con gli agenti. Descrivi un compito, un agente lavora su una copia isolata del repository, tu rivedi il diff, le verifiche girano da sole e il commit si apre solo quando tutto è a posto.

Gira sul tuo computer o su un tuo server, con l'abbonamento Claude, l'API Anthropic, LM Studio o qualsiasi API compatibile OpenAI.

![Un task finito, pronto per il commit](docs/task.png)

## Cosa offre

- **Task isolati.** Ognuno ha il suo worktree git, il suo branch e la sua conversazione. La tua cartella di lavoro non viene toccata.
- **Revisione.** Commenti le righe del diff e rimandi i commenti all'agente.
- **Verifiche.** Linter, controllo dei tipi e test partono dopo ogni turno. Una verifica fallita o non aggiornata blocca il commit.
- **Team di agenti.** Scegli i subagenti per ogni task, compresi quelli che hai già in `~/.claude/agents`.
- **Sessioni persistenti.** I turni interrotti da uno spegnimento riprendono quando riavvii Banco.
- **Strumenti.** Editor con link tra i moduli, debugger Python, Docker e Docker Compose, terminale, vista chiara e scura.

## Installazione

Servono macOS o Linux, git e Python 3.12 o successivo (su Mac: `brew install python@3.13`). Node non serve.

```sh
git clone https://github.com/mauriziomocci/banco.git
cd banco
./banco
```

Il primo avvio installa le dipendenze e ti fa creare l'utente. Poi apri http://localhost:8765.

| Comando | Cosa fa |
| --- | --- |
| `./banco` | Avvia il server |
| `./banco login` | Collega il tuo abbonamento Claude, se `claude` non è già collegato su questa macchina |
| `./banco password UTENTE` | Cambia la password |

Per aggiornare, esegui `git pull` e riavvia.

## Come si usa

### 1. Aggiungi un repository

Premi **Aggiungi** e scrivi la cartella di un repository git con almeno un commit. Banco riconosce le verifiche e il comando di debug per Python, Django, Node, React e Java. Si cambiano in **Impostazioni progetto**.

### 2. Avvia un task

Premi **Nuovo task** e scegli:

- **Cosa va fatto?** Il compito, a parole tue.
- **Chi lavora** e **Modello**: provider e modello.
- **Permessi:** modifica i file e chiede per i comandi, chiede sempre, oppure solo piano.
- **Team di subagenti:** quelli che il coordinatore può usare.

### 3. Segui e rispondi

La scheda **Task** mostra la conversazione. Quando l'agente vuole eseguire un comando puoi consentirlo, consentirlo per tutto il turno, oppure negarlo e dire cosa fare invece. Un messaggio inviato mentre lavora aspetta la fine del turno.

### 4. Rivedi il diff

In **Diff** seleziona una riga per commentarla, poi invia i commenti all'agente. Quando la risposta ti convince, premi **Segna risolto**.

![Un commento sul diff](docs/diff.png)

### 5. Verifica e committa

**Verifiche** mostra ogni risultato. Se una fallisce, **Passa l'errore all'agente** gli gira l'output. Quando le verifiche passano e non ci sono commenti aperti, ritocca il messaggio e premi **Approva e committa**. Dopo puoi annullare il commit o inviare il branch al remoto.

### Codice e debugger

In **Codice e debug** fai clic sul margine o premi F9 per un breakpoint, poi **Avvia debug**. Cmd/Ctrl + clic o F12 va alla definizione, Cmd/Ctrl + S salva. Sotto l'editor trovi i moduli che il file usa e quelli che lo usano.

![Il debugger fermo su un breakpoint](docs/debug.png)

Il debugger è per Python: avvia un comando oppure si collega a `debugpy` in un container. Node e Java si eseguono da terminale e verifiche.

### Docker e terminale

**Esegui** avvia i servizi Docker Compose o un Dockerfile dal worktree del task, con stato, porte e log. **Terminale** apre una shell nella stessa cartella, che resta viva quando chiudi la scheda del browser.

![I servizi Docker Compose](docs/docker.png)

## Modelli

Si gestiscono da **Modelli**. Ogni task può usarne uno diverso.

| Tipo | Motore | Note |
| --- | --- | --- |
| Abbonamento Claude | Claude Code | Usa il login della macchina e i limiti del tuo piano |
| API Anthropic | Claude Code | Chiave della Console, a consumo |
| LM Studio o API compatibile OpenAI | Banco | LM Studio, Ollama, OpenAI, OpenRouter e simili |
| Claude Code su altro endpoint | Claude Code | Anthropic non dà supporto per i modelli non Claude |

**LM Studio:** avvia il server locale, carica un modello che sappia usare gli strumenti con almeno 32.000 token di contesto, poi apri Modelli, LM Studio, e scegli il modello.

Il motore di Banco ha strumenti per file, ricerca, comandi e subagenti. Server MCP e skill ci sono solo con Claude Code, che usa anche i tuoi `CLAUDE.md` e i permessi già impostati.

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
- **Scheda Esegui:** in questo contenitore non funziona, perché servirebbe il socket di Docker, che equivale a dare i permessi di root. Se ti serve, usa `./banco`.

> **Banco dà accesso a una shell. Non esporlo mai direttamente su internet.** La porta ascolta solo in locale: raggiungila con `ssh -L 8765:localhost:8765 server`, una VPN o un proxy HTTPS.

## Variabili

| Variabile | Predefinito | Significato |
| --- | --- | --- |
| `BANCO_HOME` | `~/.banco` | Database, chiavi e worktree |
| `BANCO_HOST`, `BANCO_PORT` | `127.0.0.1`, `8765` | Dove ascolta |
| `BANCO_MAX_SESSIONS` | `4` | Sessioni in parallelo, circa 1 GB l'una |
| `BANCO_AUTO_RESUME` | `true` | Riprende i turni interrotti |
| `BANCO_IDE_COMMAND` | `open -a PyCharm` su Mac | Comando di "Apri nell'IDE" |
| `BANCO_CLAUDE_CLI` | quella inclusa | Un'altra CLI di Claude Code |
| `BANCO_CHECK_TIMEOUT` | `900` | Secondi per ogni verifica |

I nuovi worktree ricevono `.env` e `node_modules` del progetto, e i comandi usano il suo `.venv`. Per il resto c'è il comando di preparazione nelle impostazioni del progetto.

## Stato

La versione 1.0 è nuova. I test automatici coprono Linux con modelli simulati, un debugger vero e container veri. macOS, modelli reali e immagine Docker vanno ancora provati sul campo.

## Sviluppo

```sh
.venv/bin/pip install pytest pytest-django pytest-asyncio ruff
.venv/bin/pytest && .venv/bin/ruff check .
cd frontend && npm ci && npm run build
```

Un solo processo ASGI: Django e DRF per l'API, un WebSocket per gli eventi e un event loop in background per ciò che dura più di una richiesta. Le regole stanno in `workbench/services/`. I motori degli agenti stanno in `workbench/services/engines/`, dietro l'interfaccia `Engine`. L'interfaccia compilata è in `workbench/web`: ricompilala quando cambi `frontend`.
