import { type KeyboardEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { type Approval, type Comment, type DiffFile, type Message, type Provider, type Question, type Task, api } from "./api";
import { FileIcon, Icon } from "./icons";
import { Confirm, Rich, useAction } from "./ui";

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

export function Conversation({ task, text, setText, actions }: { task: Task; text: string; setText: (text: string) => void; actions: ReactNode }) {
  const { busy, run } = useAction();
  const [undoing, setUndoing] = useState<Message | null>(null);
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
          <header><h3>{group[0].role === "user" ? "Tu" : group[0].author || "Agente"}</h3>
            {group[0].checkpoint && !working && <button className="link" onClick={() => setUndoing(group[0])}>Torna a prima</button>}</header>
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
        {!working && task.queued > 0 && <p className="warn">{task.queued === 1 ? "Un messaggio aspetta ancora: parte prima del prossimo che invii." : `${task.queued} messaggi aspettano ancora: partono prima del prossimo che invii.`}</p>}
        <div className="row"><label htmlFor="message" className="grow"><b>Nuova istruzione</b></label>{actions}</div>
        <textarea id="message" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={submitKey(send)}
          placeholder={working ? "Verrà letta alla fine del turno in corso" : ""} />
        <div className="row">
          <button className="primary" disabled={busy || !text.trim()} onClick={send}>{working ? "Metti in coda" : "Invia"}</button>
          {working && <button disabled={busy} onClick={() => run(() => api(`tasks/${task.id}/stop/`, "POST"))}>Ferma</button>}
        </div>
      </div>
      <div ref={end} />
      {undoing && <Confirm title="Tornare a prima di questo punto?" action="Ripristina i file" onClose={() => setUndoing(null)}
        text="I file del task tornano com'erano. La conversazione e i commit restano, e puoi annullare anche questo ripristino."
        onYes={() => { const { id } = undoing; setUndoing(null); void run(() => api(`tasks/${task.id}/messages/${id}/restore/`, "POST"), "File ripristinati."); }} />}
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

// --- notes on lines ------------------------------------------------------------------
export function Note({ comment, task }: { comment: Comment; task: Task }) {
  const { busy, run } = useAction();
  const url = `tasks/${task.id}/comments/${comment.id}/`;
  return (
    <div className="note">
      <p className="plain">{comment.author && <b>{comment.author}: </b>}{comment.body}</p>
      <div className="row"><span className="grow">{comment.state === "draft" ? "Da inviare" : "Inviato all'agente"}</span>
        <button className="link" disabled={busy} onClick={() => run(() => api(url, comment.state === "draft" ? "DELETE" : "PATCH"))}>
          {comment.state === "draft" ? "Elimina" : "Segna risolto"}</button></div>
    </div>
  );
}

export function Draft({ task, path, line, text, onClose }: { task: Task; path: string; line: number; text: string; onClose: () => void }) {
  const { busy, run } = useAction();
  const [body, setBody] = useState("");
  const save = async () => {
    if (body.trim() && await run(() => api(`tasks/${task.id}/comments/`, "POST", { path, line, side: "new", line_text: text, body }))) onClose();
  };
  return (
    <div className="note">
      <textarea autoFocus rows={2} aria-label="Commento sulla riga" placeholder="Cosa va cambiato qui?" value={body} onChange={(e) => setBody(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); submitKey(save)(e); }} />
      <div className="row"><button className="primary" disabled={busy || !body.trim()} onClick={save}>Aggiungi commento</button><button onClick={onClose}>Annulla</button></div>
    </div>
  );
}

// --- commit window -------------------------------------------------------------------------
const CHECK_TEXT: Record<string, string> = {
  none: "Nessuna verifica configurata", missing: "Verifiche da eseguire", running: "Verifiche in corso", stale: "Verifiche da rieseguire", passed: "Tutte le verifiche superate",
};
export const checkText = ({ state, failed }: Task["gate"]["checks"]) => CHECK_TEXT[state] ?? (failed === 1 ? "1 verifica fallita" : `${failed} verifiche fallite`);

export function Commit({ task, files, providers, unsaved, onOpen, onChecks }: {
  task: Task; files: DiffFile[]; providers: Provider[]; unsaved: boolean; onOpen: (path: string) => void; onChecks: () => void;
}) {
  const { busy, run } = useAction();
  const { gate } = task;
  const [message, setMessage] = useState(task.commit_message);
  const [reviewer, setReviewer] = useState(0);
  const [skipped, setSkipped] = useState<Set<string>>(new Set());
  const [amend, setAmend] = useState(false);
  const [undoing, setUndoing] = useState("");
  const pick = task.in_place;
  const chosenFiles = files.filter((file) => !skipped.has(file.path));
  const commit = (push: boolean) => run(async () => {
    const paths = pick && chosenFiles.length < files.length ? chosenFiles.flatMap((file) => [...new Set([file.path, file.old_path])]) : undefined;
    await api(`tasks/${task.id}/commit/`, "POST", { message, tree: gate.tree, amend, paths });
    setAmend(false);
    if (task.in_place) setMessage("");
    if (push) await api(`tasks/${task.id}/push/`, "POST", {});
  }, push ? "Commit creato e inviato." : "Commit creato.");
  useEffect(() => { setMessage(task.commit_message); }, [task.commit_message]);
  const call = (action: string, body?: object, done?: string) => run(() => api(`tasks/${task.id}/${action}/`, "POST", body ?? {}), done);
  const working = task.status === "working" || task.status === "queued";
  const drafts = task.comments.filter((c) => c.state === "draft").length;
  const others = providers.filter((p) => p.id !== task.provider);
  const chosen = reviewer || others[0]?.id || task.provider;
  return (
    <div className="window-body commit">
      <ul className="changes">
        {files.map((file) => {
          const notes = task.comments.filter((c) => c.path === file.path && c.state !== "resolved").length;
          return (
            <li key={file.path}>{pick && <input type="checkbox" aria-label={`Includi ${file.path}`} checked={!skipped.has(file.path)} onChange={(e) => { const next = new Set(skipped); if (e.target.checked) next.delete(file.path); else next.add(file.path); setSkipped(next); }} />}<button onClick={() => onOpen(file.path)} title={file.path}>
              <FileIcon path={file.path} /><span className={`name ${file.status}`}>{file.path.split("/").pop()}</span>
              <span className="where">{file.path.split("/").slice(0, -1).join("/")}</span>
              {notes > 0 && <span className="badge">{notes}</span>}<span className="count">+{file.added} −{file.removed}</span></button>{pick && <button className="icon" title="Annulla le modifiche" aria-label={`Annulla le modifiche di ${file.path}`} disabled={busy || working} onClick={() => setUndoing(file.path)}><Icon name="undo" /></button>}</li>
          );
        })}
        {!files.length && <li className="empty">Nessuna modifica</li>}
      </ul>
      {drafts > 0 && <button className="primary" disabled={busy} onClick={() => call("comments/send")}>Invia {drafts === 1 ? "1 commento" : `${drafts} commenti`} all'agente</button>}
      {gate.changed && <div className="row review">
        <select id="reviewer" aria-label="Chi rivede" value={chosen} onChange={(e) => setReviewer(Number(e.target.value))}>{providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
        <button disabled={busy || working || task.reviewing} onClick={() => call("review", { provider: chosen })}>{task.reviewing ? "Revisione in corso…" : "Fai rivedere"}</button>
      </div>}
      {gate.changed ? <>
        <textarea id="commit" className="mono" rows={5} aria-label="Messaggio di commit" placeholder="Messaggio di commit" value={message} onChange={(e) => setMessage(e.target.value)} />
        <ul className="gates">
          <li className={gate.checks.state === "passed" || gate.checks.state === "none" ? "" : "warn"}><button className="link" onClick={onChecks}>{working ? "L'agente sta lavorando" : checkText(gate.checks)}</button></li>
          <li className={gate.open_comments ? "warn" : ""}>{gate.open_comments ? gate.open_comments === 1 ? "1 commento aperto" : `${gate.open_comments} commenti aperti` : "Nessun commento aperto"}</li>
          {unsaved && <li className="warn">Salvataggio in corso</li>}
        </ul>
        <button className="primary" disabled={busy || unsaved || !gate.ready || !message.trim() || (pick && !chosenFiles.length)} onClick={() => void commit(false)}>Commit</button>
        {task.in_place && <div className="row"><button disabled={busy || unsaved || !gate.ready || !message.trim() || !chosenFiles.length || !task.repository?.remote} onClick={() => void commit(true)}>Commit e push</button>
          {!task.repository?.operation && <label className="check"><input type="checkbox" checked={amend} onChange={(e) => setAmend(e.target.checked)} /> Aggiungi all'ultimo commit</label>}</div>}
      </> : <p className="empty">{gate.committed ? <>Commit eseguito su <code>{task.branch}</code></> : "Il commit si apre quando c'è una modifica."}</p>}
      <div className="row">
        {gate.can_push && <button className="primary" disabled={busy} onClick={() => call("push", undefined, "Branch inviato al remoto.")}>Push</button>}
        {gate.can_undo && <button disabled={busy} onClick={() => call("uncommit", undefined, "Commit annullato, modifiche conservate.")}>Annulla commit</button>}
        {undoing && <Confirm title="Annullare le modifiche?" text={`${undoing} torna com'era nell'ultimo commit. Se è un file nuovo viene eliminato.`} action="Annulla le modifiche" onClose={() => setUndoing("")}
          onYes={() => { const file = files.find((item) => item.path === undoing)!; setUndoing(""); void call("git", { action: "rollback", paths: [...new Set([file.path, file.old_path])] }); }} />}
        {task.request_url && <a href={task.request_url} target="_blank" rel="noreferrer">Apri la richiesta di merge</a>}
      </div>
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
