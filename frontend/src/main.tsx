import "@fontsource-variable/inter-tight";
import "@fontsource-variable/jetbrains-mono";
import { useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { type AgentSpec, type Project, type Provider, type System, type Task, type TaskItem, api, connect, setToken, useLive, useResource } from "./api";
import { Agents, Checks, Conversation, Diff, submitKey } from "./review";
import { ModelInput, ProjectSettings, Providers } from "./settings";
import "./style.css";
import { Code, Docker, type Place, Terminal } from "./tools";
import { Confirm, Dialog, Field, Notice, useAction } from "./ui";

const never = () => false;
const MODES: Record<string, string> = { acceptEdits: "Modifica i file, chiede per i comandi", default: "Chiede sempre", plan: "Solo piano, nessuna modifica" };
const STATES: Record<string, [string, string]> = {
  approval: ["Aspetta te", "warn"], queued: ["In coda", "info"], working: ["Al lavoro", "info"], failed: ["Errore", "warn"],
  checking: ["Verifiche in corso", "info"], checks_failed: ["Verifica fallita", "warn"], comments: ["Commenti aperti", "warn"],
  review: ["Da approvare", ""], empty: ["Nessuna modifica", "quiet"], committed: ["Committato", "quiet"], missing: ["Worktree mancante", "warn"],
};

function useDark() {
  const [choice, setChoice] = useState<string | null>(() => localStorage.getItem("banco-theme"));
  const [system, setSystem] = useState(() => matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    const query = matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystem(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  const dark = choice ? choice === "dark" : system;
  useEffect(() => { document.documentElement.dataset.theme = dark ? "dark" : "light"; }, [dark]);
  const toggle = () => { const next = dark ? "light" : "dark"; localStorage.setItem("banco-theme", next); setChoice(next); };
  return { dark, toggle };
}

function Login({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState("");
  const [data, setData] = useState({ username: "", password: "" });
  const submit = async () => {
    try {
      const { csrf } = await api<{ csrf: string }>("auth/", "POST", data);
      setToken(csrf);
      onDone();
    } catch (reason) { setError((reason as Error).message); }
  };
  return (
    <main className="login"><form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <h1>Banco</h1>
      <Field label="Nome utente"><input id="username" autoFocus autoComplete="username" required value={data.username} onChange={(e) => setData({ ...data, username: e.target.value })} /></Field>
      <Field label="Password"><input id="password" type="password" autoComplete="current-password" required value={data.password} onChange={(e) => setData({ ...data, password: e.target.value })} /></Field>
      {error && <p className="warn" role="alert">{error}</p>}
      <button className="primary">Entra</button>
    </form></main>
  );
}

function AddProject({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const { busy, run } = useAction();
  const [path, setPath] = useState("");
  return (
    <Dialog title="Aggiungi progetto" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void run(async () => onDone((await api<Project>("projects/", "POST", { path })).id), "Progetto aggiunto."); }}>
        <Field label="Cartella del repository git" hint="Sulla macchina dove gira Banco. Verifiche e debug vengono riconosciuti da soli.">
          <input id="path" className="mono" autoFocus required placeholder="~/Projects/ticketing-api" value={path} onChange={(e) => setPath(e.target.value)} /></Field>
        <button className="primary" disabled={busy}>Aggiungi</button>
      </form>
    </Dialog>
  );
}

function NewTask({ project, providers, agents, onClose, onDone }: {
  project: Project; providers: Provider[]; agents: AgentSpec[]; onClose: () => void; onDone: (id: number) => void;
}) {
  const { busy, run } = useAction();
  const [prompt, setPrompt] = useState("");
  const [provider, setProvider] = useState((providers.find((p) => p.is_default) ?? providers[0])?.id);
  const [model, setModel] = useState("");
  const [mode, setMode] = useState("acceptEdits");
  const [team, setTeam] = useState<string[]>([]);
  const chosen = providers.find((item) => item.id === provider);
  const create = () => prompt.trim() && run(async () => onDone((await api<{ id: number }>("tasks/", "POST",
    { project: project.id, provider, model, permission_mode: mode, team, prompt })).id));
  return (
    <Dialog title={`Nuovo task in ${project.name}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void create(); }}>
        <Field label="Cosa va fatto?"><textarea id="prompt" autoFocus required rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} onKeyDown={submitKey(create)} /></Field>
        <div className="cols">
          <Field label="Chi lavora"><select id="provider" value={provider} onChange={(e) => { setProvider(Number(e.target.value)); setModel(""); }}>{providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Modello"><ModelInput id="model" provider={chosen} value={model} onChange={setModel} /></Field>
        </div>
        <Field label="Permessi"><select id="mode" value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
        <details><summary>Team di subagenti{team.length > 0 && `: ${team.join(", ")}`}</summary>
          <div className="team">{agents.map((agent) => <label key={agent.name}><input type="checkbox" checked={team.includes(agent.name)} onChange={(e) => setTeam(e.target.checked ? [...team, agent.name] : team.filter((n) => n !== agent.name))} /><span><b>{agent.name}</b><small>{agent.description}</small></span></label>)}</div></details>
        <button className="primary" disabled={busy || !prompt.trim()}>{busy ? "Preparo il worktree…" : "Avvia in un nuovo worktree"}</button>
      </form>
    </Dialog>
  );
}

function CommitBar({ task }: { task: Task }) {
  const { busy, run } = useAction();
  const { gate } = task;
  const [message, setMessage] = useState(task.commit_message);
  useEffect(() => { setMessage(task.commit_message); }, [task.commit_message]);
  const call = (action: string, body?: object, done?: string) => run(() => api(`tasks/${task.id}/${action}/`, "POST", body ?? {}), done);
  if (!gate.changed) {
    return (
      <footer className="commit">
        <div className="grow"><h2>{gate.committed ? "Commit eseguito" : "Niente da approvare"}</h2>
          <p>{gate.committed ? <>Sul branch <code>{task.branch}</code>{task.pushed_sha && !gate.can_push && ", inviato al remoto"}</> : "Il commit si apre quando c'è una modifica."}</p></div>
        {gate.can_push && <button className="primary" disabled={busy} onClick={() => call("push", undefined, "Branch inviato al remoto.")}>Invia al remoto</button>}
        {gate.can_undo && <button disabled={busy} onClick={() => call("uncommit", undefined, "Commit annullato, modifiche conservate.")}>Annulla commit</button>}
      </footer>
    );
  }
  const texts: Record<string, string> = {
    none: "Nessuna verifica configurata", missing: "Verifiche da eseguire", running: "Verifiche in corso", stale: "Verifiche da rieseguire",
    passed: "Tutte le verifiche superate", failed: gate.checks.failed === 1 ? "1 verifica fallita" : `${gate.checks.failed} verifiche fallite`,
  };
  const working = task.status === "working" || task.status === "queued";
  return (
    <footer className="commit">
      <div><h2>{gate.ready ? "Pronto per il commit" : "Non ancora approvabile"}</h2>
        <p className={working || !["passed", "none"].includes(gate.checks.state) ? "warn" : ""}>{working ? "L'agente sta lavorando" : texts[gate.checks.state]}</p>
        <p className={gate.open_comments ? "warn" : ""}>{gate.open_comments ? gate.open_comments === 1 ? "1 commento aperto" : `${gate.open_comments} commenti aperti` : "Nessun commento aperto"}</p></div>
      <label className="grow">Messaggio di commit<textarea id="commit" className="mono" rows={3} value={message} onChange={(e) => setMessage(e.target.value)} /></label>
      <button className="primary" disabled={busy || !gate.ready || !message.trim()} onClick={() => call("commit", { message, tree: gate.tree }, "Commit creato.")}>Approva e committa</button>
    </footer>
  );
}

type Tab = "task" | "agents" | "diff" | "checks" | "code" | "run" | "terminal";

function TaskView({ id, project, providers, agents, system, dark, onDeleted, onProject }: {
  id: number; project: Project; providers: Provider[]; agents: AgentSpec[]; system: System | null; dark: boolean; onDeleted: () => void; onProject: () => void;
}) {
  const { data: task, error } = useResource<Task>(`tasks/${id}/`, (e) => e.type === "task" && e.task === id);
  const { busy, run } = useAction();
  const [tab, setTab] = useState<Tab>("task");
  const [place, setPlace] = useState<Place | null>(null);
  const [removing, setRemoving] = useState(false);
  if (error && !task) return <main className="main"><pre className="bad">{error}</pre></main>;
  if (!task) return <main className="main"><p className="empty">Apro il task…</p></main>;
  const provider = providers.find((item) => item.id === task.provider);
  const update = (body: object) => run(() => api(`tasks/${id}/`, "PATCH", body));
  const active = task.agents.filter((agent) => agent.status === "running").length;
  const tabs: [Tab, string][] = [["task", task.approvals.length ? "Task (1 richiesta)".replace("1 richiesta", task.approvals.length === 1 ? "1 richiesta" : `${task.approvals.length} richieste`) : "Task"],
    ["agents", active ? `Agenti (${active} attivi)` : "Agenti"], ["diff", "Diff"], ["checks", task.gate.checks.failed ? `Verifiche (${task.gate.checks.failed} fallite)`.replace("(1 fallite)", "(1 fallita)") : "Verifiche"],
    ["code", "Codice e debug"], ["run", "Esegui"], ["terminal", "Terminale"]];
  return (
    <main className="main">
      <header className="head">
        <div className="row top"><div className="grow"><h1>{task.title}</h1><code>{task.branch}</code></div>
          {system?.ide && <button disabled={busy} onClick={() => run(() => api(`tasks/${id}/open-ide/`, "POST"))}>Apri nell'IDE</button>}
          <button onClick={() => setRemoving(true)}>Elimina</button></div>
        <div className="row options">
          <label>Chi lavora <select id="task-provider" value={task.provider} disabled={busy} onChange={(e) => update({ provider: Number(e.target.value) })}>{providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <TaskModel key={`${task.provider}-${task.model}`} task={task} provider={provider} onSave={(model) => update({ model })} />
          <label>Permessi <select id="task-mode" value={task.permission_mode} disabled={busy} onChange={(e) => update({ permission_mode: e.target.value })}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        </div>
        <nav className="tabs" aria-label="Sezioni">{tabs.map(([key, label]) => <button key={key} aria-current={tab === key ? "page" : undefined} onClick={() => setTab(key)}>{label}</button>)}</nav>
      </header>
      <section className={`body tab-${tab}`}>
        {tab === "task" && <Conversation task={task} />}
        {tab === "agents" && <Agents task={task} available={agents} />}
        {tab === "diff" && <Diff task={task} onOpen={(path, line) => { setPlace({ path, line }); setTab("code"); }} />}
        {tab === "checks" && <Checks task={task} onSettings={onProject} />}
        {tab === "code" && <Code task={task} project={project} dark={dark} place={place} setPlace={setPlace} />}
        {tab === "run" && <Docker task={task} />}
        {tab === "terminal" && <Terminal task={task} />}
      </section>
      <CommitBar task={task} />
      {removing && <Confirm title="Eliminare il task?" action="Elimina il task" onClose={() => setRemoving(false)}
        text={`Si perdono la conversazione e le modifiche non committate.${task.gate.committed || task.commit_sha ? ` Il branch ${task.branch} con i suoi commit resta nel repository.` : ""}`}
        onYes={() => run(() => api(`tasks/${id}/`, "DELETE"), "Task eliminato.").then((ok) => { setRemoving(false); if (ok) onDeleted(); })} />}
    </main>
  );
}

function TaskModel({ task, provider, onSave }: { task: Task; provider?: Provider; onSave: (model: string) => void }) {
  const [model, setModel] = useState(task.model);
  return <label onBlur={() => { if (model !== task.model) onSave(model); }}>Modello <ModelInput id="task-model" provider={provider} value={model} onChange={setModel} /></label>;
}

function Workbench({ onLogout }: { onLogout: () => void }) {
  const { dark, toggle } = useDark();
  const [notice, setNotice] = useState({ text: "", bad: false });
  const notify = useCallback((text: string, bad = false) => setNotice({ text, bad }), []);
  const [online, setOnline] = useState(true);
  const projects = useResource<Project[]>("projects/", never);
  const providers = useResource<Provider[]>("providers/", never);
  const system = useResource<System>("system/", never);
  const tasks = useResource<TaskItem[]>("tasks/", (e) => e.type === "task" || e.type === "tasks");
  const [projectId, setProjectId] = useState<number | null>(() => Number(localStorage.getItem("banco-project")) || null);
  const [taskId, setTaskId] = useState<number | null>(() => Number(location.hash.slice(6)) || null);
  const [dialog, setDialog] = useState<"task" | "project" | "settings" | "providers" | null>(null);

  useEffect(() => connect(setOnline), []);
  useEffect(() => { if (notice.text && !notice.bad) { const timer = setTimeout(() => setNotice({ text: "", bad: false }), 4000); return () => clearTimeout(timer); } }, [notice]);
  useLive((event) => { if (event.type === "reconnected") setOnline(true); });

  const list = projects.data ?? [];
  const selected = tasks.data?.find((item) => item.id === taskId);
  const project = list.find((item) => item.id === (selected?.project ?? projectId)) ?? list[0];
  const agents = useResource<AgentSpec[]>(project ? `projects/${project.id}/agents/` : null, never);
  const mine = tasks.data?.filter((item) => item.project === project?.id) ?? [];
  const waiting = tasks.data?.filter((item) => item.state === "approval").length ?? 0;
  useEffect(() => { document.title = waiting ? `(${waiting}) Banco` : "Banco"; }, [waiting]);
  const pick = (id: number | null) => { setTaskId(id); setNotice({ text: "", bad: false }); history.replaceState(null, "", id ? `#task-${id}` : location.pathname); };
  const choose = (id: number) => { setProjectId(id); localStorage.setItem("banco-project", String(id)); pick(null); };
  const close = () => setDialog(null);

  return (
    <Notice.Provider value={notify}>
      <div className="app">
        <aside className="side">
          <div className="row"><h1 className="grow">Banco</h1><button className="primary" disabled={!project} onClick={() => setDialog("task")}>Nuovo task</button></div>
          <div className="row"><select id="project" aria-label="Progetto" className="grow" value={project?.id ?? ""} onChange={(e) => choose(Number(e.target.value))}>
            {!list.length && <option value="">Nessun progetto</option>}{list.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
            <button onClick={() => setDialog("project")} aria-label="Aggiungi progetto">Aggiungi</button></div>
          <nav className="tasks" aria-label="Task">
            {mine.map((item) => { const [label, tone] = STATES[item.state] ?? [item.state, ""]; return (
              <button key={item.id} aria-current={item.id === taskId ? "page" : undefined} onClick={() => pick(item.id)}><b>{item.title}</b><span className={tone}>{label}</span></button>); })}
          </nav>
          <div className="foot">
            {project && <button onClick={() => setDialog("settings")}>Impostazioni progetto</button>}
            <button onClick={() => setDialog("providers")}>Modelli</button>
            <button onClick={toggle}>{dark ? "Vista chiara" : "Vista scura"}</button>
            <button onClick={onLogout}>Esci</button>
            <small>{online ? `Le sessioni girano su ${system.data?.host ?? "…"}` : "Connessione persa. Riprovo…"}</small>
          </div>
        </aside>
        <div className="content">
          {notice.text && <div className={`notice ${notice.bad ? "bad" : ""}`} role={notice.bad ? "alert" : "status"}><span className="grow">{notice.text}</span><button onClick={() => setNotice({ text: "", bad: false })}>Chiudi</button></div>}
          {selected && project && providers.data
            ? <TaskView key={selected.id} id={selected.id} project={project} providers={providers.data} agents={agents.data ?? []} system={system.data} dark={dark} onDeleted={() => pick(null)} onProject={() => setDialog("settings")} />
            : <main className="main welcome">{!projects.data ? null : !list.length
              ? <><h1>Scegli il primo repository</h1><p>Banco lavora su copie isolate: la tua cartella non viene toccata finché non fai merge.</p><button className="primary" onClick={() => setDialog("project")}>Aggiungi progetto</button></>
              : <><h1>{mine.length ? "Scegli un task" : `Nessun task in ${project?.name}`}</h1><p>Ogni task ha il suo branch, la sua sessione e le sue verifiche.</p><button className="primary" onClick={() => setDialog("task")}>Nuovo task</button></>}</main>}
        </div>
      </div>
      {dialog === "project" && <AddProject onClose={close} onDone={(id) => { close(); void projects.reload(); choose(id); }} />}
      {dialog === "task" && project && providers.data && <NewTask project={project} providers={providers.data} agents={agents.data ?? []} onClose={close} onDone={(id) => { close(); void tasks.reload().then(() => pick(id)); }} />}
      {dialog === "settings" && project && <ProjectSettings project={project} onClose={close} onChange={() => void projects.reload()} />}
      {dialog === "providers" && providers.data && <Providers providers={providers.data} system={system.data} onClose={close} onChange={() => void providers.reload()} />}
    </Notice.Provider>
  );
}

function App() {
  const [entered, setEntered] = useState<boolean | null>(null);
  const check = useCallback(async () => {
    const session = await api<{ authenticated: boolean; csrf: string }>("auth/");
    setToken(session.csrf);
    setEntered(session.authenticated);
  }, []);
  useEffect(() => {
    void check();
    const leave = () => void check();
    window.addEventListener("banco:logout", leave);
    return () => window.removeEventListener("banco:logout", leave);
  }, [check]);
  if (entered === null) return null;
  return entered ? <Workbench onLogout={() => void api("auth/", "DELETE").then(check)} /> : <Login onDone={() => setEntered(true)} />;
}

createRoot(document.getElementById("root")!).render(<App />);
