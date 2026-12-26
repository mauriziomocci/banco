import "@fontsource-variable/inter-tight";
import "@fontsource-variable/jetbrains-mono";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { type AgentSpec, type Project, type Provider, type System, type TaskItem, api, connect, setToken, useLive, useResource } from "./api";
import { Icon } from "./icons";
import { type Commands, Ide, MODES, TaskList, useStored } from "./ide";
import { submitKey } from "./review";
import { ModelInput, ProjectSettings, Providers } from "./settings";
import "./style.css";
import { Confirm, Dialog, Field, Notice, useAction } from "./ui";

const never = () => false;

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

type Session = { authenticated: boolean; csrf: string; signup: boolean; first: boolean };

function Login({ session, onDone }: { session: Session; onDone: () => void }) {
  useDark();
  const [creating, setCreating] = useState(session.first && session.signup);
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [data, setData] = useState({ username: "", password: "" });
  const submit = async () => {
    if (creating && data.password !== again) { setError("Le due password sono diverse."); return; }
    try {
      const { csrf } = await api<{ csrf: string }>(creating ? "auth/signup/" : "auth/", "POST", data);
      setToken(csrf);
      onDone();
    } catch (reason) { setError((reason as Error).message); }
  };
  return (
    <main className="login"><form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <h1>Banco</h1>
      <Field label="Nome utente"><input id="username" autoFocus autoComplete="username" required value={data.username} onChange={(e) => setData({ ...data, username: e.target.value })} /></Field>
      <Field label="Password"><input id="password" type="password" autoComplete={creating ? "new-password" : "current-password"} required value={data.password} onChange={(e) => setData({ ...data, password: e.target.value })} /></Field>
      {creating && <Field label="Ripeti la password"><input id="password-again" type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} /></Field>}
      {error && <p className="warn" role="alert">{error}</p>}
      <button className="primary">{creating ? "Crea account" : "Entra"}</button>
      {session.signup && !session.first && <button type="button" className="link" onClick={() => { setCreating(!creating); setError(""); }}>{creating ? "Ho già un account" : "Crea un account"}</button>}
      {creating && <p className="muted">{session.first ? "È il primo avvio: scegli con cosa entrare." : "Chi ha un account vede gli stessi progetti e può eseguire comandi su questo computer."}</p>}
    </form></main>
  );
}

declare global { interface Window { banco?: { pickFolder: () => Promise<string> } } }
type Folder = { name: string; path: string; repository: boolean; added: boolean };
type Listing = { path: string; parent: string; home: string; repository: boolean; folders: Folder[] };

function AddProject({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const { busy, run } = useAction();
  const [last, setLast] = useStored("banco-folder", "");
  const [listing, setListing] = useState<Listing | null>(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const [typed, setTyped] = useState("");
  const latest = useRef(0);
  const open = async (path: string, fallback = false) => {
    const turn = ++latest.current;
    try {
      const next = await api<Listing>(`projects/folders/?path=${encodeURIComponent(path)}`);
      if (turn !== latest.current) return;
      setListing(next); setLast(next.path); setFilter(""); setError("");
    } catch (reason) {
      if (turn !== latest.current) return;
      if (fallback && path) await open(""); else setError((reason as Error).message);
    }
  };
  useEffect(() => { void open(last, true); }, []);
  // From here on Banco runs what it finds in the folder: its Python, its checks, its start commands.
  const [asked, setAsked] = useState("");
  const add = (path: string) => void run(async () => onDone((await api<Project>("projects/", "POST", { path })).id), "Progetto aggiunto.");
  const found = listing?.folders.filter((item) => item.name.toLowerCase().includes(filter.trim().toLowerCase())) ?? [];
  const parts = listing?.path.split("/").filter(Boolean) ?? [];
  if (asked) return <Confirm title="Ti fidi di questo progetto?" text={`Banco esegue gli strumenti che trova in ${asked}: il suo Python, le verifiche, i comandi di avvio. Se non sai chi l'ha scritto, controllalo prima fuori da Banco.`} action="Mi fido, aggiungi" onYes={() => { setAsked(""); add(asked); }} onClose={() => setAsked("")} />;
  return (
    <Dialog title="Aggiungi progetto" onClose={onClose}>
      <div className="row"><p className="muted grow">Apri le cartelle fino al tuo repository git e premi Aggiungi.</p>
        {window.banco && <button disabled={busy} onClick={() => void window.banco!.pickFolder().then((path) => { if (path) setAsked(path); })}>Scegli dal Finder…</button>}</div>
      {listing && <>
        <nav className="path" aria-label="Percorso"><button className="text" onClick={() => void open(listing.home)}>Inizio</button><button className="text" aria-label="Disco" onClick={() => void open("/")}>/</button>
          {parts.map((part, index) => <button key={index} className="text" aria-current={index === parts.length - 1 || undefined} onClick={() => void open(`/${parts.slice(0, index + 1).join("/")}`)}>{part}</button>)}</nav>
        <div className="row"><button disabled={!listing.parent} onClick={() => void open(listing.parent)}>Su</button><input id="folder-filter" className="grow" autoFocus aria-label="Filtra le cartelle" placeholder="Filtra" value={filter} onChange={(e) => setFilter(e.target.value)} />
          {listing.repository && <button className="primary" disabled={busy} onClick={() => setAsked(listing.path)}>Aggiungi questa</button>}</div>
        <ul className="folders">{found.map((item) => (
          <li key={item.path}><button className="name" onClick={() => void open(item.path)}><Icon name="files" /><span>{item.name}</span>{item.repository && <em>git</em>}</button>
            {item.added ? <span className="muted">Già presente</span> : item.repository && <button className="primary" aria-label={`Aggiungi ${item.name}`} disabled={busy} onClick={() => setAsked(item.path)}>Aggiungi</button>}</li>))}
          {!found.length && <li className="empty">Nessuna cartella</li>}</ul></>}
      {error && <div className="row"><p className="warn grow" role="alert">{error}</p><button onClick={() => void open(listing?.path ?? last, true)}>Riprova</button></div>}
      <details><summary>Scrivi il percorso</summary>
        <form className="row" onSubmit={(e) => { e.preventDefault(); setAsked(typed); }}><input id="path" className="mono grow" required aria-label="Percorso del repository" placeholder="~/Projects/ticketing-api" value={typed} onChange={(e) => setTyped(e.target.value)} /><button disabled={busy}>Aggiungi</button></form></details>
    </Dialog>
  );
}

function NewTask({ project, providers, agents, onClose, onDone }: {
  project: Project; providers: Provider[]; agents: AgentSpec[]; onClose: () => void; onDone: (id: number) => void;
}) {
  const { busy, run } = useAction();
  const draft = `banco-new-task-${project.id}`;
  const [prompt, setPrompt] = useStored(draft, "");
  const [provider, setProvider] = useState((providers.find((p) => p.is_default) ?? providers[0])?.id);
  const [model, setModel] = useState("");
  const [mode, setMode] = useState("acceptEdits");
  const [team, setTeam] = useState<string[]>([]);
  const [planning, setPlanning] = useState(false);
  const chosen = providers.find((item) => item.id === provider);
  const create = (withAgent = true) => (prompt.trim() || !withAgent) && run(async () => {
    const { id } = await api<{ id: number }>("tasks/", "POST", { project: project.id, provider, model, permission_mode: mode, team, planning, prompt: withAgent ? prompt : "" });
    if (withAgent) localStorage.removeItem(draft);
    onDone(id);
  });
  return (
    <Dialog title={`Nuovo task in ${project.name}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void create(); }}>
        <Field label="Cosa va fatto?"><textarea id="prompt" autoFocus required rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} onKeyDown={submitKey(() => void create())} /></Field>
        <div className="cols">
          <Field label="Chi lavora"><select id="provider" value={provider} onChange={(e) => { setProvider(Number(e.target.value)); setModel(""); }}>{providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Modello"><ModelInput id="model" provider={chosen} value={model} onChange={setModel} /></Field>
        </div>
        <Field label="Permessi"><select id="mode" value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
        <label className="check"><input id="planning" type="checkbox" checked={planning} onChange={(e) => setPlanning(e.target.checked)} /> Prima un piano: lo leggi, lo modifichi e solo dopo si tocca il codice</label>
        <details><summary>Team di subagenti{team.length > 0 && `: ${team.join(", ")}`}</summary>
          <div className="team">{agents.map((agent) => <label key={agent.name}><input type="checkbox" checked={team.includes(agent.name)} onChange={(e) => setTeam(e.target.checked ? [...team, agent.name] : team.filter((n) => n !== agent.name))} /><span><b>{agent.name}</b><small>{agent.description}</small></span></label>)}</div></details>
        <div className="row"><button className="primary" disabled={busy || !prompt.trim()}>{busy ? "Preparo il worktree…" : planning ? "Prepara il piano" : "Avvia l'agente"}</button>
          <button type="button" disabled={busy} title="Un branch nuovo per lavorare a mano" onClick={() => void create(false)}>Apri senza agente</button></div>
      </form>
    </Dialog>
  );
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
  const [taskId, setTaskId] = useState<number | null>(() => Number(location.hash.match(/^#task-(\d+)$/)?.[1] ?? localStorage.getItem("banco-task")) || null);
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
  const before = useRef<Map<number, string> | null>(null);
  useEffect(() => {
    if (!tasks.data) return;
    const old = before.current;
    before.current = new Map(tasks.data.map((item) => [item.id, item.state]));
    if (!old || !document.hidden || !("Notification" in window) || Notification.permission !== "granted") return;
    for (const item of tasks.data) {
      const was = old.get(item.id);
      if (was === item.state) continue;
      const text = item.state === "approval" ? "Aspetta una tua risposta" : item.state === "failed" ? "Si è fermato con un errore" : was === "working" || was === "checking" ? { review: "Pronto da approvare", checks_failed: "Una verifica è fallita", empty: "Ha finito" }[item.state] : "";
      if (text) { const note = new Notification(item.title, { body: text, tag: `task-${item.id}` }); note.onclick = () => { window.focus(); pick(item.id); }; }
    }
  }, [tasks.data]);
  const pick = (id: number | null) => { setTaskId(id); localStorage.setItem("banco-task", String(id ?? "")); setNotice({ text: "", bad: false }); history.replaceState(null, "", id ? `#task-${id}` : location.pathname); };
  // Like any IDE: opening a project shows its folder, on the branch it is on.
  const openFolder = async (id: number) => {
    pick(null);
    try {
      const { id: task } = await api<{ id: number }>(`projects/${id}/open/`, "POST");
      await tasks.reload();
      pick(task);
    } catch (reason) { setNotice({ text: (reason as Error).message, bad: true }); }
  };
  const choose = (id: number) => { setProjectId(id); localStorage.setItem("banco-project", String(id)); void openFolder(id); };
  const close = () => setDialog(null);

  const picker = (
    <select id="project" aria-label="Progetto" value={project?.id ?? ""} onChange={(e) => e.target.value === "add" ? setDialog("project") : choose(Number(e.target.value))}>
      {!list.length && <option value="">Nessun progetto</option>}{list.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}<option value="add">Aggiungi progetto…</option></select>);
  const menu = (extra: ReactNode) => (
    <details className="related gear"><summary className="icon" title="Menu" aria-label="Menu"><Icon name="gear" /></summary><div className="menu" onClick={(e) => (e.currentTarget.parentElement as HTMLDetailsElement).removeAttribute("open")}>
      {extra}{project && <button onClick={() => setDialog("settings")}>Impostazioni progetto</button>}<button onClick={() => setDialog("providers")}>Modelli</button>
      {"Notification" in window && Notification.permission === "default" && <button onClick={() => void Notification.requestPermission()}>Attiva le notifiche</button>}
      <button onClick={toggle}>{dark ? "Vista chiara" : "Vista scura"}</button><button onClick={onLogout}>Esci</button></div></details>);
  const general: Commands = { project: () => setDialog("project"), settings: () => setDialog("settings"), models: () => setDialog("providers"), theme: toggle, logout: onLogout };
  const banner = notice.text ? <div className={`notice ${notice.bad ? "bad" : ""}`} role={notice.bad ? "alert" : "status"}><span className="grow">{notice.text}</span><button className="icon" aria-label="Chiudi avviso" onClick={() => setNotice({ text: "", bad: false })}><Icon name="close" /></button></div> : null;

  return (
    <Notice.Provider value={notify}>
      {selected && project && providers.data
        ? <Ide key={selected.id} id={selected.id} project={project} projects={picker} providers={providers.data} agents={agents.data ?? []} system={system.data} dark={dark} online={online} tasks={mine}
          onPick={pick} onNew={() => setDialog("task")} onProject={() => setDialog("settings")} onProjectChange={() => void projects.reload()} menu={menu} general={general} notice={banner} />
        : <div className="ide"><header className="bar"><b className="brand">Banco</b>{picker}<span className="grow" />{menu(null)}</header>{banner}
          <main className="welcome">{!projects.data || !tasks.data ? null : !list.length
            ? <><h1>Scegli il primo repository</h1><p>Si apre sul branch in cui si trova, come in ogni IDE. Per far lavorare un agente a parte, poi, crei un task.</p><button className="primary" onClick={() => setDialog("project")}>Aggiungi progetto</button></>
            : <><h1>{project?.name}</h1><p><button className="primary" onClick={() => void openFolder(project!.id)}>Apri la cartella</button></p><p>Oppure lavora in un task, che ha il suo branch, i suoi file e la sua conversazione.</p><TaskList tasks={mine} current={null} onPick={pick} onNew={() => setDialog("task")} /></>}</main></div>}
      {dialog === "project" && <AddProject onClose={close} onDone={(id) => { close(); void projects.reload().then(() => choose(id)); }} />}
      {dialog === "task" && project && providers.data && <NewTask project={project} providers={providers.data} agents={agents.data ?? []} onClose={close} onDone={(id) => { close(); void tasks.reload().then(() => pick(id)); }} />}
      {dialog === "settings" && project && <ProjectSettings project={project} onClose={close} onChange={() => void projects.reload()} />}
      {dialog === "providers" && providers.data && <Providers providers={providers.data} system={system.data} onClose={close} onChange={() => void providers.reload()} />}
    </Notice.Provider>
  );
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const check = useCallback(async () => {
    const found = await api<Session>("auth/");
    setToken(found.csrf);
    setSession(found);
  }, []);
  useEffect(() => {
    void check();
    const leave = () => void check();
    window.addEventListener("banco:logout", leave);
    return () => window.removeEventListener("banco:logout", leave);
  }, [check]);
  if (!session) return null;
  return session.authenticated ? <Workbench onLogout={() => void api("auth/", "DELETE").then(check)} /> : <Login session={session} onDone={() => void check()} />;
}

createRoot(document.getElementById("root")!).render(<App />);
