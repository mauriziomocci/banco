import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import { type Approval, type Comment, type DiffFile, type DiffLine, type Message, type Question, type Task, api, useResource } from "./api";
import { Rich, useAction } from "./ui";

export const submitKey = (action: () => void) => (event: KeyboardEvent) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); action(); }
};

// --- conversation ---------------------------------------------------------------
function Questions({ approval, decide }: { approval: Approval; decide: (body: object) => void }) {
  const questions = approval.payload.questions as Question[];
  const [answers, setAnswers] = useState<Record<string, string[]>>({});
  const [custom, setCustom] = useState<Record<string, string>>({});
  const toggle = (question: Question, label: string) => setAnswers((old) => {
    const chosen = old[question.question] ?? [];
    const next = chosen.includes(label) ? chosen.filter((item) => item !== label)
      : question.multiSelect ? [...chosen, label] : [label];
    return { ...old, [question.question]: next };
  });
  const value = (question: Question) =>
    [...(answers[question.question] ?? []), custom[question.question]?.trim()].filter(Boolean).join(", ");
  return (
    <>
      {questions.map((question, index) => (
        <fieldset key={question.question}>
          <legend>{question.question}</legend>
          <div className="row">
            {question.options.map((option) => (
              <button key={option.label} title={option.description}
                aria-pressed={(answers[question.question] ?? []).includes(option.label)}
                onClick={() => toggle(question, option.label)}>{option.label}</button>
            ))}
          </div>
          <input id={`custom-${approval.id}-${index}`} aria-label="Altra risposta" placeholder="Altra risposta"
            value={custom[question.question] ?? ""}
            onChange={(e) => setCustom({ ...custom, [question.question]: e.target.value })} />
        </fieldset>
      ))}
      <div className="row">
        <button className="primary" disabled={questions.some((question) => !value(question))}
          onClick={() => decide({ allow: true, answers: Object.fromEntries(questions.map((q) => [q.question, value(q)])) })}>
          Rispondi
        </button>
      </div>
    </>
  );
}

function Request({ approval }: { approval: Approval }) {
  const { busy, run } = useAction();
  const [reason, setReason] = useState("");
  const { payload, tool } = approval;
  const decide = (body: object) => run(() => api(`approvals/${approval.id}/`, "POST", body));
  if (Array.isArray(payload.questions)) {
    return <section className="request"><h3>Una domanda per te</h3><Questions approval={approval} decide={decide} /></section>;
  }
  const plan = typeof payload.plan === "string" ? payload.plan : "";
  const command = typeof payload.command === "string" ? payload.command : "";
  return (
    <section className="request">
      <h3>{plan ? "Il piano è pronto" : command ? "Posso eseguire questo comando?" : `Posso usare ${tool}?`}</h3>
      {plan ? <Rich text={plan} /> : <pre>{command || JSON.stringify(payload, null, 2)}</pre>}
      <input id={`reason-${approval.id}`} aria-label="Cosa fare invece" placeholder="Se neghi: cosa fare invece (facoltativo)"
        value={reason} onChange={(e) => setReason(e.target.value)} />
      <div className="row">
        <button className="primary" disabled={busy} onClick={() => decide({ allow: true })}>
          {plan ? "Approva e procedi" : "Consenti"}
        </button>
        {!plan && <button disabled={busy} onClick={() => decide({ allow: true, always: true })}>Consenti sempre in questo turno</button>}
        <button disabled={busy} onClick={() => decide({ allow: false, message: reason })}>Nega</button>
      </div>
    </section>
  );
}

function Tools({ items }: { items: Message[] }) {
  const last = items[items.length - 1];
  return (
    <details className="tools">
      <summary>{last.author && `${last.author}: `}{last.text}{items.length > 1 && <span> e altre {items.length - 1} operazioni</span>}</summary>
      <ol>{items.map((item) => <li key={item.id}>{item.author && <b>{item.author} </b>}{item.text}</li>)}</ol>
    </details>
  );
}

export function Conversation({ task }: { task: Task }) {
  const { busy, run } = useAction();
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const groups: Message[][] = [];
  for (const message of task.messages) {
    const last = groups[groups.length - 1];
    if (message.role === "tool" && last?.[0].role === "tool") last.push(message);
    else groups.push([message]);
  }
  const working = task.status === "working" || task.status === "queued";
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [task.messages.length, task.approvals.length]);
  const send = async () => {
    if (text.trim() && await run(() => api(`tasks/${task.id}/messages/`, "POST", { text }))) setText("");
  };
  return (
    <div className="talk">
      {groups.map((group) => group[0].role === "tool" ? <Tools key={group[0].id} items={group} /> : (
        <article key={group[0].id} className={group[0].role}>
          <h3>{group[0].role === "user" ? "Tu" : group[0].author || "Agente"}</h3>
          {group[0].role === "user" ? <p className="plain">{group[0].text}</p> : <Rich text={group[0].text} />}
        </article>
      ))}
      {task.approvals.map((approval) => <Request key={approval.id} approval={approval} />)}
      {task.error && <pre className="bad">{task.error}</pre>}
      {working && !task.approvals.length && (
        <p className="pulse">{task.status === "queued" ? "In attesa di una sessione libera" : "Al lavoro"}
          {task.queued > 0 && task.status === "working" && `, ${task.queued} in coda`}</p>
      )}
      <div className="composer">
        <label htmlFor="message"><b>Nuova istruzione</b></label>
        <textarea id="message" rows={3} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={submitKey(send)}
          placeholder={working ? "Verrà letta alla fine del turno in corso" : ""} />
        <div className="row">
          <button className="primary" disabled={busy || !text.trim()} onClick={send}>{working ? "Metti in coda" : "Invia"}</button>
          {working && <button disabled={busy} onClick={() => run(() => api(`tasks/${task.id}/stop/`, "POST"))}>Ferma</button>}
        </div>
      </div>
      <div ref={end} />
    </div>
  );
}

// --- agents ------------------------------------------------------------------------
const AGENT_STATE: Record<string, string> = { running: "Attivo", completed: "Finito", failed: "Errore", stopped: "Fermato" };

export function Agents({ task, available }: { task: Task; available: { name: string; description: string; source: string }[] }) {
  const { busy, run } = useAction();
  const setTeam = (team: string[]) => run(() => api(`tasks/${task.id}/`, "PATCH", { team }));
  return (
    <div className="stack">
      <h3>Team per i prossimi turni</h3>
      <div className="team">
        {available.map((agent) => (
          <label key={agent.name}>
            <input type="checkbox" checked={task.team.includes(agent.name)} disabled={busy}
              onChange={(e) => setTeam(e.target.checked ? [...task.team, agent.name] : task.team.filter((n) => n !== agent.name))} />
            <span><b>{agent.name}</b>{agent.source !== "banco" && <em> {agent.source === "user" ? "tuo" : "del progetto"}</em>}
              <small>{agent.description}</small></span>
          </label>
        ))}
      </div>
      <h3>Attività</h3>
      {!task.agents.length && <p>Nessun subagente ancora. Il coordinatore li avvia quando servono.</p>}
      <ul className="rows">
        {[...task.agents].reverse().map((agent) => (
          <li key={agent.id}>
            <div className="grow"><b>{agent.name}</b><small>{agent.description}</small>
              {agent.status === "running" && agent.activity && <code>{agent.activity}</code>}</div>
            <span className={`state ${agent.status}`}>{AGENT_STATE[agent.status]}</span>
            {agent.can_stop && <button disabled={busy} onClick={() => run(() => api(`tasks/${task.id}/agents/${agent.id}/stop/`, "POST"))}>Ferma</button>}
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- diff ---------------------------------------------------------------------------
const SIGN = { add: "+", del: "−", ctx: " ", hunk: " " };
type Spot = { path: string; side: "new" | "old"; line: number; text: string };

function Note({ comment, task }: { comment: Comment; task: Task }) {
  const { busy, run } = useAction();
  const url = `tasks/${task.id}/comments/${comment.id}/`;
  return (
    <div className="note">
      <p className="plain">{comment.body}</p>
      <div className="row">
        <span>{comment.state === "draft" ? "Da inviare" : "Inviato"}</span>
        <button disabled={busy} onClick={() => run(() => api(url, comment.state === "draft" ? "DELETE" : "PATCH"))}>
          {comment.state === "draft" ? "Elimina" : "Segna risolto"}
        </button>
      </div>
    </div>
  );
}

function Draft({ task, spot, onClose }: { task: Task; spot: Spot; onClose: () => void }) {
  const { busy, run } = useAction();
  const [body, setBody] = useState("");
  const save = async () => {
    const data = { path: spot.path, line: spot.line, side: spot.side, line_text: spot.text, body };
    if (body.trim() && await run(() => api(`tasks/${task.id}/comments/`, "POST", data))) onClose();
  };
  return (
    <div className="note draft">
      <textarea autoFocus rows={2} aria-label="Commento sulla riga" placeholder="Cosa va cambiato qui?" value={body}
        onChange={(e) => setBody(e.target.value)} onKeyDown={submitKey(save)} />
      <div className="row">
        <button className="primary" disabled={busy || !body.trim()} onClick={save}>Aggiungi commento</button>
        <button onClick={onClose}>Annulla</button>
      </div>
    </div>
  );
}

function FileDiff({ file, task, spot, setSpot, onOpen }: {
  file: DiffFile; task: Task; spot: Spot | null; setSpot: (spot: Spot | null) => void;
  onOpen: (path: string, line: number) => void;
}) {
  const comments = task.comments.filter((c) => c.path === file.path && c.state !== "resolved");
  const placed = new Set<number>();
  const at = (line: DiffLine) => {
    const side = line.kind === "del" ? "old" : "new";
    const found = comments.filter((c) => c.side === side && c.line === (side === "old" ? line.old : line.new) && c.line_text === line.text);
    found.forEach((c) => placed.add(c.id));
    return found;
  };
  const first = file.lines.find((line) => line.kind === "add")?.new ?? 1;
  const rows = file.lines.map((line, index) => {
    if (line.kind === "hunk") return <div key={index} className="hunk">{line.text || "⋯"}</div>;
    const side = line.kind === "del" ? "old" as const : "new" as const;
    const number = (side === "old" ? line.old : line.new)!;
    const active = spot?.path === file.path && spot.side === side && spot.line === number;
    return (
      <div key={index}>
        <button className={`line ${line.kind}`} onClick={() => setSpot({ path: file.path, side, line: number, text: line.text })}>
          <i>{line.old}</i><i>{line.new}</i><i>{SIGN[line.kind]}</i><span>{line.text || " "}</span>
        </button>
        {at(line).map((comment) => <Note key={comment.id} comment={comment} task={task} />)}
        {active && <Draft task={task} spot={spot} onClose={() => setSpot(null)} />}
      </div>
    );
  });
  const moved = comments.filter((comment) => !placed.has(comment.id));
  return (
    <details className="file" open={file.lines.length < 800}>
      <summary><b>{file.old_path !== file.path && `${file.old_path} → `}{file.path}</b>
        <span>+{file.added} −{file.removed}</span></summary>
      {file.status !== "deleted" && !file.binary && <button className="link" onClick={() => onOpen(file.path, first)}>Apri nell'editor</button>}
      {moved.map((comment) => (
        <div key={comment.id}><p className="hunk">Commento su una riga che è cambiata: {comment.line_text.trim()}</p><Note comment={comment} task={task} /></div>
      ))}
      {file.binary ? <p className="hunk">File binario</p> : <div className="lines"><div>{rows}</div></div>}
      {file.truncated && <p className="hunk">Diff troppo lungo: apri il file per vedere il resto.</p>}
    </details>
  );
}

export function Diff({ task, onOpen }: { task: Task; onOpen: (path: string, line: number) => void }) {
  const { data: files, error, reload } = useResource<DiffFile[]>(`tasks/${task.id}/diff/`, () => false);
  const { busy, run } = useAction();
  const [spot, setSpot] = useState<Spot | null>(null);
  useEffect(() => { void reload(); }, [task.gate.tree, reload]);
  if (error) return <pre className="bad">{error}</pre>;
  if (!files) return <p>Carico il diff…</p>;
  if (!files.length) return <p>Ancora nessuna modifica. Il diff compare qui appena un file cambia.</p>;
  const drafts = task.comments.filter((c) => c.state === "draft").length;
  return (
    <div className="stack">
      <p className="muted">Seleziona una riga per commentarla. Blu: aggiunta. Arancio: rimossa.</p>
      {drafts > 0 && (
        <button className="primary sticky" disabled={busy} onClick={() => run(() => api(`tasks/${task.id}/comments/send/`, "POST"))}>
          Invia {drafts === 1 ? "1 commento" : `${drafts} commenti`} all'agente
        </button>
      )}
      {files.map((file) => <FileDiff key={file.path} {...{ file, task, spot, setSpot, onOpen }} />)}
    </div>
  );
}

// --- checks ---------------------------------------------------------------------------
const CHECK_STATE = { running: "In corso", passed: "Superata", failed: "Fallita" };

export function Checks({ task, onSettings }: { task: Task; onSettings: () => void }) {
  const { busy, run } = useAction();
  const { state } = task.gate.checks;
  const working = task.status === "working" || task.status === "queued";
  return (
    <div className="stack">
      {state === "none" && <p>Il progetto non ha verifiche. Senza, il commit dipende solo dalla tua lettura del diff.</p>}
      {state === "missing" && <p>Verifiche non ancora eseguite su questo task.</p>}
      {state === "stale" && <p className="warn">Il codice è cambiato dopo l'ultima esecuzione: rieseguile prima del commit.</p>}
      <ul className="rows">
        {task.checks.map((check) => (
          <li key={check.id} className="wrap">
            <span className={`state ${check.status}`}>{CHECK_STATE[check.status]}</span>
            <code className="grow">{check.command}</code>
            {check.status !== "running" && <span className="muted">{check.seconds.toLocaleString("it")} s</span>}
            {check.status === "failed" && (
              <button className="primary" disabled={busy || working} onClick={() => run(() => api(`tasks/${task.id}/checks/${check.id}/fix/`, "POST"), "Errore passato all'agente.")}>
                Passa l'errore all'agente
              </button>
            )}
            {check.output && <details open={check.status === "failed"}><summary>Output</summary><pre className={check.status === "failed" ? "bad" : ""}>{check.output}</pre></details>}
          </li>
        ))}
      </ul>
      <div className="row">
        {state !== "none" && <button disabled={busy || working || state === "running"} onClick={() => run(() => api(`tasks/${task.id}/checks/run/`, "POST"))}>Esegui tutte</button>}
        <button onClick={onSettings}>Modifica verifiche</button>
      </div>
    </div>
  );
}
