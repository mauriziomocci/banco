import { t } from "./i18n";
import "@fontsource-variable/jetbrains-mono";
import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createPortal, flushSync } from "react-dom";
import { type AgentSpec, type Project, type Provider, type System, type TaskItem, api, connect, setToken, useLive, useResource, titleOf, nameOf } from "./api";
import { Backlog } from "./backlog";
import { Icon } from "./icons";
import { type Commands, forgetBuffers, Ide } from "./ide";
import { MODES, MODE_NOTES } from "./talk";
import { TaskTree } from "./tree";
import { submitKey } from "./review";
import { type Job, begin } from "./request";
import { type Goal, useDraft } from "./sheet";
import { ModelInput, ProjectSettings, Providers } from "./settings";
import "./style.css";
import { Confirm, Dialog, Field, LanguageField, Notice, Window, useAction, useStored } from "./ui";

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
    if (creating && data.password !== again) { setError(t("The two passwords don't match.")); return; }
    try {
      const { csrf } = await api<{ csrf: string }>(creating ? "auth/signup/" : "auth/", "POST", data);
      setToken(csrf);
      onDone();
    } catch (reason) { setError((reason as Error).message); }
  };
  return (
    <main className="login"><form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <h1>Banco</h1>
      {creating && <p className="muted">{session.first ? t("This is the first start: choose what to sign in with.") : t("Anyone with an account sees the same projects and can run commands on this computer.")}</p>}
      <Field label={t("Username")}><input id="username" autoFocus autoComplete="username" required value={data.username} onChange={(e) => setData({ ...data, username: e.target.value })} /></Field>
      <Field label={t("Password")}><input id="password" type="password" autoComplete={creating ? "new-password" : "current-password"} required value={data.password} onChange={(e) => setData({ ...data, password: e.target.value })} /></Field>
      {creating && <Field label={t("Repeat password")}><input id="password-again" type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} /></Field>}
      {error && <p className="warn" role="alert">{error}</p>}
      <div className="row"><button className="primary">{creating ? t("Create account") : t("Sign in")}</button>
        {session.signup && !session.first && <button type="button" className="link" onClick={() => { setCreating(!creating); setError(""); }}>{creating ? t("I already have an account") : t("Create an account")}</button>}</div>
    </form><LanguageField bare /></main>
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
    const written = filter;
    setFilter("");
    try {
      const next = await api<Listing>(`projects/folders/?path=${encodeURIComponent(path)}`);
      if (turn !== latest.current) return;
      setListing(next); setLast(next.path); setError("");
    } catch (reason) {
      if (turn !== latest.current) return;
      if (fallback && path) await open(""); else { setError((reason as Error).message); setFilter((now) => now || written); }
    }
  };
  useEffect(() => { void open(last, true); }, []);
  // From here on Banco runs what it finds in the folder: its Python, its checks, its start commands, its hooks.
  const [asked, setAsked] = useState("");
  const add = (path: string) => void run(async () => onDone((await api<Project>("projects/", "POST", { path })).id), t("Project added."));
  const found = listing?.folders.filter((item) => item.name.toLowerCase().includes(filter.trim().toLowerCase())) ?? [];
  const parts = listing?.path.split("/").filter(Boolean) ?? [];
  if (asked) return <Confirm title={t("Do you trust this project?")} text={t("Banco runs what it finds in {0}: its Python, the checks, the start commands. With Claude Code, the hooks and the MCP servers of the project start by themselves too. If you don't know who wrote it, inspect it outside Banco first.", asked)} action={t("I trust it, add")} onYes={() => { setAsked(""); add(asked); }} onClose={() => setAsked("")} />;
  return (
    <Dialog title={t("Add project")} onClose={onClose}>
      <div className="row"><p className="muted grow">{t("Open folders down to your git repository and press Add.")}</p>
        {window.banco && <button disabled={busy} onClick={() => void window.banco!.pickFolder().then((path) => { if (path) setAsked(path); })}>{t("Choose in Finder…")}</button>}</div>
      {/* The rows are here before the list arrives: whoever is already writing the path keeps the cursor and the button where they are. */}
      <nav className="path" aria-label={t("Path")}><button className="text" onClick={() => void open(listing?.home ?? "")}>{t("Home")}</button><button className="text" aria-label={t("Disk")} onClick={() => void open("/")}>/</button>
        {parts.map((part, index) => <button key={index} className="text" aria-current={index === parts.length - 1 || undefined} onClick={() => void open(`/${parts.slice(0, index + 1).join("/")}`)}>{part}</button>)}</nav>
      <div className="row"><button disabled={!listing?.parent} onClick={() => void open(listing!.parent)}>{t("Up")}</button><input id="folder-filter" className="grow" autoFocus aria-label={t("Filter folders")} placeholder={t("Filter")} value={filter} onChange={(e) => setFilter(e.target.value)} />
        {listing?.repository && <button className="primary" disabled={busy} onClick={() => setAsked(listing.path)}>{t("Add this one")}</button>}</div>
      <ul className="folders">{found.map((item) => (
        <li key={item.path}><button className="name" onClick={() => void open(item.path)}><Icon name="files" /><span>{item.name}</span>{item.repository && <em>git</em>}</button>
          {item.added ? <span className="muted">{t("Already added")}</span> : item.repository && <button className="primary" aria-label={t("Add {0}", item.name)} disabled={busy} onClick={() => setAsked(item.path)}>{t("Add")}</button>}</li>))}
        {listing ? !found.length && <li className="empty">{t("No folders")}</li> : !error && <li className="empty" role="status">{t("Reading the folders…")}</li>}</ul>
      {error && <div className="row"><p className="warn grow" role="alert">{error}</p><button onClick={() => void open(listing?.path ?? last, true)}>{t("Retry")}</button></div>}
      <details><summary>{t("Type the path")}</summary>
        <form className="row" onSubmit={(e) => { e.preventDefault(); setAsked(typed); }}><input id="path" className="mono grow" required aria-label={t("Repository path")} placeholder={t("~/Projects/ticketing-api")} value={typed} onChange={(e) => setTyped(e.target.value)} /><button disabled={busy}>{t("Add")}</button></form></details>
    </Dialog>
  );
}

/** A new conversation, from what one writes or from `job`, an item of the board that begins. */
function NewTask({ project, origin, job, providers, agents, onClose, onDone }: {
  project: Project; origin: TaskItem | null; job: Job | null; providers: Provider[]; agents: AgentSpec[]; onClose: () => void; onDone: (id: number) => Promise<void>;
}) {
  const { busy, run } = useAction();
  const draft = `banco-new-task-${project.id}`;
  const [written, setWritten] = useStored(draft, "");
  // What is changed in the text of an item is kept until the item says something else.
  const [changed, setChanged] = useDraft<string>(job ? `${job.item.id} ${job.text}` : draft);
  const [prompt, setPrompt] = job ? [changed ?? job.text, setChanged] : [written, setWritten];
  const [provider, setProvider] = useState((providers.find((p) => p.is_default) ?? providers[0])?.id);
  const [model, setModel] = useState("");
  const [mode, setMode] = useState("acceptEdits");
  const [team, setTeam] = useState<string[]>([]);
  const [planning, setPlanning] = useState(false);
  const chosen = providers.find((item) => item.id === provider);
  const create = (withAgent = true) => (prompt.trim() || !withAgent) && run(async () => {
    const { id } = await api<{ id: number }>("tasks/", "POST", { project: project.id, parent: origin?.id, provider, model, permission_mode: mode, team, planning, prompt: withAgent && !job?.spec ? prompt : "" });
    // The conversation is there: whatever goes wrong now is said in it, or a second click would make another one.
    const refused = job && await begin(project, job, id, prompt).catch((reason: Error) => reason);
    if (job) setChanged(undefined); else if (withAgent) localStorage.removeItem(draft);
    await onDone(id);
    if (refused) throw refused;
  });
  return (
    <Dialog title={job?.spec ? t("Write a specification") : t("New task in {0}", project.name)} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void create(); }}>
        {origin && <p className="muted">{t("It comes from “{0}” and stays under it. It starts from the main branch, with a conversation of its own.", origin.title)}</p>}
        <Field label={t("What needs to be done?")} hint={job?.spec ? t("What is needed and why, without talking about technology.") : undefined}><textarea id="prompt" autoFocus required rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} onKeyDown={submitKey(() => void create())} /></Field>
        <div className="cols">
          <Field label={t("Who does the work")}><select id="provider" value={provider} onChange={(e) => { setProvider(Number(e.target.value)); setModel(""); }}>{providers.map((p) => <option key={p.id} value={p.id}>{nameOf(p)}</option>)}</select></Field>
          <Field label={t("Model")}><ModelInput id="model" provider={chosen} value={model} onChange={setModel} /></Field>
        </div>
        <Field label={t("Permissions")}><select id="mode" value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select><small>{MODE_NOTES[mode]}</small></Field>
        {!job?.spec && <label className="check"><input id="planning" type="checkbox" checked={planning} onChange={(e) => setPlanning(e.target.checked)} /> {t("Plan first: you read it, edit it, and only then is the code touched")}</label>}
        <details><summary>{t("Team of subagents{0}", team.length > 0 && `: ${team.join(", ")}`)}</summary>
          <div className="team">{agents.map((agent) => <label key={agent.name}><input type="checkbox" checked={team.includes(agent.name)} onChange={(e) => setTeam(e.target.checked ? [...team, agent.name] : team.filter((n) => n !== agent.name))} /><span><b>{agent.name}</b><small>{agent.description}</small></span></label>)}</div></details>
        <div className="row"><button className="primary" disabled={busy || !prompt.trim()}>{busy ? t("Preparing the worktree…") : planning ? t("Prepare the plan") : t("Start the agent")}</button>
          {!job?.spec && <button type="button" disabled={busy} title={t("A new branch to work by hand")} onClick={() => void create(false)}>{t("Open without agent")}</button>}</div>
      </form>
    </Dialog>
  );
}

function Workbench({ onLogout }: { onLogout: () => void }) {
  const { dark, toggle } = useDark();
  const [notice, setNotice] = useState<{ text: string; bad: boolean; over?: Element }>({ text: "", bad: false });
  // What goes wrong in a dialog is said in it: the page behind cannot be read nor reached.
  const notify = useCallback((text: string, bad = false) => setNotice({ text, bad, over: bad ? [...document.querySelectorAll("dialog[open]")].pop() : undefined }), []);
  const [online, setOnline] = useState(true);
  const projects = useResource<Project[]>("projects/", never);
  const providers = useResource<Provider[]>("providers/", never);
  const system = useResource<System>("system/", never);
  const tasks = useResource<TaskItem[]>("tasks/", (e) => e.type === "task" || e.type === "tasks");
  const [projectId, setProjectId] = useState<number | null>(() => Number(localStorage.getItem("banco-project")) || null);
  const [taskId, setTaskId] = useState<number | null>(() => Number(location.hash.match(/^#task-(\d+)$/)?.[1] ?? localStorage.getItem("banco-task")) || null);
  const [dialog, setDialog] = useState<"task" | "project" | "settings" | "providers" | null>(null);
  const [board, setBoard] = useState(false);
  const [origin, setOrigin] = useState<TaskItem | null>(null);
  const [job, setJob] = useState<Job | null>(null);

  useEffect(() => connect(setOnline), []);
  // Good news leaves by itself, but not while somebody is reading it or is about to close it.
  const shown = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!notice.text || notice.bad) return;
    const timer = setInterval(() => { if (!shown.current?.matches(":hover, :focus-within")) setNotice({ text: "", bad: false }); }, 10000);
    return () => clearInterval(timer);
  }, [notice]);
  useLive((event) => { if (event.type === "reconnected") setOnline(true); });

  const list = projects.data ?? [];
  const selected = tasks.data?.find((item) => item.id === taskId);
  const project = list.find((item) => item.id === (selected?.project ?? projectId)) ?? list[0];
  // A task from another one is made in the project of that one, whatever is open.
  const target = (dialog === "task" && origin && list.find((item) => item.id === origin.project)) || project;
  const agents = useResource<AgentSpec[]>(target ? `projects/${target.id}/agents/` : null, never);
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
      const text = item.state === "approval" ? t("Waiting for your answer") : item.state === "failed" ? t("Stopped with an error") : was === "working" || was === "checking" ? { review: t("Ready to approve"), checks_failed: t("A check failed"), empty: t("Finished") }[item.state] : "";
      if (text) { const note = new Notification(titleOf(item), { body: text, tag: `task-${item.id}` }); note.onclick = () => { window.focus(); pick(item.id); }; }
    }
  }, [tasks.data]);
  const pick = (id: number | null) => { setTaskId(id); localStorage.setItem("banco-task", String(id ?? "")); setNotice({ text: "", bad: false }); history.replaceState(null, "", id ? `#task-${id}` : location.pathname); };
  const [goal, setGoal] = useState<Goal | null>(null);
  const go = async (next: Goal) => {
    // The folder of the project may have been opened just now.
    if (!tasks.data?.some((task) => task.id === next.task)) await tasks.reload();
    // Drawn at once: what is said after this belongs to the page it leads to, not to a dialog that goes away.
    flushSync(() => { setGoal(next); if (next.task !== taskId) pick(next.task); });
  };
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
  const startTask = (from?: TaskItem, begun?: Job) => { setOrigin(from ?? null); setJob(begun ?? null); setDialog("task"); };
  const startJob = (begun: Job) => startTask(undefined, begun);
  const held = useRef(false);
  const tree = <TaskTree held={held} projects={list} tasks={tasks.data ?? []} current={selected?.id ?? null} onPick={pick} onNew={startTask} />;

  const picker = (
    <select id="project" aria-label={t("Project")} title={project?.name} value={project?.id ?? ""} onChange={(e) => e.target.value === "add" ? setDialog("project") : choose(Number(e.target.value))}>
      {!list.length && <option value="">{t("No project")}</option>}{list.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}<option value="add">{t("Add project…")}</option></select>);
  const menu = (
    <details className="related gear"><summary className="icon" title={t("Menu")} aria-label={t("Menu")}><Icon name="gear" /></summary><div className="menu" onClick={(e) => (e.currentTarget.parentElement as HTMLDetailsElement).removeAttribute("open")}>
      {project && <button onClick={() => setDialog("settings")}>{t("Project settings…")}</button>}<button onClick={() => setDialog("providers")}>{t("Model connections")}</button>
      {"Notification" in window && Notification.permission === "default" && <button onClick={() => void Notification.requestPermission()}>{t("Turn on notifications")}</button>}
      <button onClick={toggle}>{dark ? t("Light theme") : t("Dark theme")}</button><button onClick={onLogout}>{t("Sign out")}</button>
      <span onClick={(e) => e.stopPropagation()}><LanguageField /></span></div></details>);
  const general: Commands = { project: () => setDialog("project"), settings: () => setDialog("settings"), models: () => setDialog("providers"), theme: toggle, logout: onLogout };
  const said = notice.text ? <div ref={shown} className={`notice ${notice.bad ? "bad" : ""}`} role={notice.bad ? "alert" : "status"}><span className="grow">{notice.text}</span><button className="icon" aria-label={t("Close notice")} onClick={() => setNotice({ text: "", bad: false })}><Icon name="close" /></button></div> : null;
  const banner = !notice.over ? said : notice.over.isConnected && createPortal(said, notice.over); // A dialog takes its errors with it.

  return (
    <Notice.Provider value={notify}>
      {selected && project && providers.data
        ? <Ide key={selected.id} id={selected.id} project={project} projects={picker} providers={providers.data} agents={agents.data ?? []} system={system.data} dark={dark} online={online} tasks={mine} tree={tree} waiting={waiting}
          onPick={pick} onGo={(next) => void go(next)} goal={goal} onNew={() => startTask()} onJob={startJob} onProject={() => setDialog("settings")} onProjectChange={() => void projects.reload()} menu={menu} general={general} notice={banner} />
        : <div className="ide"><header className="bar"><b className="brand">Banco</b>{picker}<span className="grow" />{menu}</header>{banner}
          {board && project ? <main className="work"><Window title={t("Backlog")} onHide={() => setBoard(false)}><Backlog key={project.id} project={project} tasks={mine} start={<button onClick={() => void openFolder(project.id)}>{t("Open the folder")}</button>} onJob={startJob} onGo={(next) => void go(next)} onModels={providers.data?.length === 0 ? () => setDialog("providers") : undefined} /></Window></main>
          : <main className="welcome">{!projects.data || !tasks.data ? null : !list.length
            ? <><h1>{t("Choose your first repository")}</h1><p>{t("It opens on the branch it is on, as in any IDE. To have an agent work separately, create a task.")}</p><button className="primary" onClick={() => setDialog("project")}>{t("Add project")}</button></>
            : <><h1>{project?.name}</h1><p><button className="primary" onClick={() => void openFolder(project!.id)}>{t("Open the folder")}</button></p><p>{t("Or work in a task, which has its own branch, files and conversation.")}</p><p><button onClick={() => startTask()}>{t("New task")}</button> <button onClick={() => setBoard(true)}>{t("Backlog")}</button></p>{tree}</>}</main>}</div>}
      {dialog === "project" && <AddProject onClose={close} onDone={(id) => { close(); void projects.reload().then(() => choose(id)); }} />}
      {dialog === "task" && target && providers.data && <NewTask project={target} origin={origin} job={job} providers={providers.data} agents={agents.data ?? []} onClose={close} onDone={async (id) => { close(); if (job) await go({ task: id, at: "talk" }); else { await tasks.reload(); pick(id); } }} />}
      {dialog === "settings" && project && <ProjectSettings project={project} onClose={close} onChange={() => void projects.reload()}
        onRemoved={() => { tasks.data?.forEach((item) => { if (item.project === project.id) forgetBuffers(item.id); }); void projects.reload(); }} />}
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
