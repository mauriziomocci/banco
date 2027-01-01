import { t } from "./i18n";
import "@fontsource-variable/jetbrains-mono";
import { type Ref, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createPortal } from "react-dom";
import { type AgentSpec, type Project, type Provider, type System, type TaskItem, api, choiceOf, connect, setToken, useLive, useResource, titleOf } from "./api";
import { Backlog } from "./backlog";
import { NONE, connected, remembered, startFrom } from "./connections";
import { waitingTasks } from "./waiting";
import { Icon } from "./icons";
import { type Commands, forgetGone, Ide, saveAll, type Unsaved } from "./ide";
import { MODES, MODE_NOTES } from "./talk";
import { TaskTree } from "./tree";
import { submitKey } from "./review";
import { ModelInput, ProjectSettings, Providers } from "./settings";
import "./style.css";
import { Confirm, Dialog, Field, LanguageField, Notice, Window, store, stored, useAction, useStored } from "./ui";

const never = () => false;

function useDark() {
  const [choice, setChoice] = useState(() => stored("banco-theme"));
  const [system, setSystem] = useState(() => matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    const query = matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystem(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  const dark = choice ? choice === "dark" : system;
  useEffect(() => { document.documentElement.dataset.theme = dark ? "dark" : "light"; }, [dark]);
  const toggle = () => { const next = dark ? "light" : "dark"; store("banco-theme", next); setChoice(next); };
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
  // From here on Banco runs what it finds in the folder: its Python, its checks, its start commands.
  const [asked, setAsked] = useState("");
  const add = (path: string) => void run(async () => onDone((await api<Project>("projects/", "POST", { path })).id), t("Project added."));
  const found = listing?.folders.filter((item) => item.name.toLowerCase().includes(filter.trim().toLowerCase())) ?? [];
  const parts = listing?.path.split("/").filter(Boolean) ?? [];
  if (asked) return <Confirm title={t("Do you trust this project?")} text={t("Banco runs what it finds in {0}: its Python, the checks, the start commands. If you don't know who wrote it, inspect it outside Banco first.", asked)} action={t("I trust it, add")} onYes={() => { setAsked(""); add(asked); }} onClose={() => setAsked("")} />;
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

function NewTask({ project, origin, providers, agents, onClose, onDone }: {
  project: Project; origin?: TaskItem; providers: Provider[]; agents: AgentSpec[]; onClose: () => void; onDone: (id: number) => void;
}) {
  const { busy, run } = useAction();
  const draft = `banco-new-task-${project.id}`;
  const [prompt, setPrompt] = useStored(draft, "");
  const [last, setLast] = useStored("banco-connection", NONE);
  // Until somebody picks, the proposal follows what Banco finds out about the connections.
  const [picked, setPicked] = useState<{ provider?: number; model: string } | null>(null);
  const { provider, model } = picked ?? startFrom(providers, last);
  const [mode, setMode] = useState("acceptEdits");
  const [team, setTeam] = useState<string[]>([]);
  const [planning, setPlanning] = useState(false);
  const chosen = providers.find((item) => item.id === provider);
  const create = (withAgent = true) => (prompt.trim() || !withAgent) && run(async () => {
    const { id } = await api<{ id: number }>("tasks/", "POST", { project: project.id, parent: origin?.id, provider, model, permission_mode: mode, team, planning, prompt: withAgent ? prompt : "" });
    if (withAgent) { setPrompt(""); setLast(remembered(providers, provider ?? 0, model)); }
    onDone(id);
  });
  return (
    <Dialog title={t("New task in {0}", project.name)} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void create(); }}>
        {origin && <p className="muted">{t("It comes from “{0}” and stays under it. It starts from the main branch, with a conversation of its own.", origin.title)}</p>}
        <Field label={t("What needs to be done?")}><textarea id="prompt" autoFocus required rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} onKeyDown={submitKey(() => void create())} /></Field>
        <div className="cols">
          <Field label={t("Who does the work")}><select id="provider" value={provider} onChange={(e) => setPicked({ provider: Number(e.target.value), model: "" })}>{providers.map((p) => <option key={p.id} value={p.id}>{choiceOf(p)}</option>)}</select></Field>
          <Field label={t("Model")}><ModelInput id="model" provider={chosen} value={model} onChange={(model) => setPicked({ provider, model })} /></Field>
        </div>
        <Field label={t("Permissions")}><select id="mode" value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select><small>{MODE_NOTES[mode]}</small></Field>
        <label className="check"><input id="planning" type="checkbox" checked={planning} onChange={(e) => setPlanning(e.target.checked)} /> {t("Plan first: you read it, edit it, and only then is the code touched")}</label>
        <details><summary>{t("Team of subagents{0}", team.length > 0 && `: ${team.join(", ")}`)}</summary>
          <div className="team">{agents.map((agent) => <label key={agent.name}><input type="checkbox" checked={team.includes(agent.name)} onChange={(e) => setTeam(e.target.checked ? [...team, agent.name] : team.filter((n) => n !== agent.name))} /><span><b>{agent.name}</b><small>{agent.description}</small></span></label>)}</div></details>
        <div className="row"><button className="primary" disabled={busy || !prompt.trim()}>{busy ? t("Preparing the worktree…") : planning ? t("Prepare the plan") : t("Start the agent")}</button>
          <button type="button" disabled={busy} title={t("A new branch to work by hand")} onClick={() => void create(false)}>{t("Open without agent")}</button></div>
      </form>
    </Dialog>
  );
}

/** How many wait, for the icon. The title of the browser tab calls from elsewhere, where the open conversation is not seen either. */
function useWaiting(tasks: TaskItem[], open?: number) {
  const calling = waitingTasks(tasks).length;
  useEffect(() => { document.title = calling ? `(${calling}) Banco` : "Banco"; }, [calling]);
  return waitingTasks(tasks, open).length;
}

function Said({ text, bad = false, place, onClose }: { text: string; bad?: boolean; place?: Ref<HTMLDivElement>; onClose: () => void }) {
  return <div ref={place} className={`notice ${bad ? "bad" : ""}`} role={bad ? "alert" : "status"}><span className="grow">{text}</span><button className="icon" aria-label={t("Close notice")} onClick={onClose}><Icon name="close" /></button></div>;
}

/** A dialog, and the project it is about: when that is gone, the dialog is not of another one. */
type Asked = { what: "task" | "project" | "settings" | "interpreter" | "providers"; project?: number; origin?: TaskItem };

// taste-exempt: one component holds the projects, the conversation that is open and the dialogs that share them; splitting it is a rework of its own, not part of a fix.
function Workbench({ onLogout }: { onLogout: () => void }) {
  const { dark, toggle } = useDark();
  // What stays until it is closed, and what leaves by itself: the second never takes the place of the first.
  const [notice, setNotice] = useState<{ text: string; bad: boolean; over?: Element } | null>(null);
  const [news, setNews] = useState<{ text: string } | null>(null);
  // What goes wrong in a dialog is said in it: the page behind cannot be read nor reached.
  const notify = useCallback((text: string, bad = false, stays = bad, only?: string) => {
    if (only !== undefined) return setNotice((now) => now?.text === only ? null : now);
    if (!text) { setNews(null); return setNotice((now) => now?.bad ? now : null); }
    setNews(stays ? null : { text });
    if (stays) setNotice({ text, bad, over: [...document.querySelectorAll("dialog[open]")].pop() });
  }, []);
  const [online, setOnline] = useState(true);
  const projects = useResource<Project[]>("projects/", (e) => e.type === "tasks");
  const providers = useResource<Provider[]>("providers/", never);
  const system = useResource<System>("system/", never);
  const tasks = useResource<TaskItem[]>("tasks/", (e) => e.type === "task" || e.type === "tasks");
  const [projectId, setProjectId] = useState<number | null>(() => Number(stored("banco-project")) || null);
  const [taskId, setTaskId] = useState<number | null>(() => Number(location.hash.match(/^#task-(\d+)$/)?.[1] ?? stored("banco-task")) || null);
  const [board, setBoard] = useState(false);
  const [dialog, setDialog] = useState<Asked | null>(null);

  useEffect(() => connect(setOnline), []);
  // Good news leaves by itself, but not while somebody is reading it or is about to close it.
  const shown = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!news) return;
    const timer = setInterval(() => { if (!shown.current?.matches(":hover, :focus-within")) setNews(null); }, 10000);
    return () => clearInterval(timer);
  }, [news]);
  useLive((event) => { if (event.type === "reconnected") setOnline(true); });
  // What was typed in a task that is no more can never be saved: that is said as soon as it is known.
  useEffect(() => {
    const lost = tasks.data ? forgetGone(tasks.data.map((item) => item.id)) : [];
    if (lost.length) notify(t("The text you had not saved in {0} is lost: its task was deleted.", lost.join(", ")), true);
  }, [tasks.data]);

  const connections = providers.data?.map((item) => ({ ...item, connected: connected(item, system.data?.claude.logged_in) }));
  const list = projects.data ?? [];
  // A conversation whose project is gone goes with it: on another one, what is written in it would end there.
  const selected = tasks.data?.find((item) => item.id === taskId && list.some((one) => one.id === item.project));
  const project = list.find((item) => item.id === (selected?.project ?? projectId)) ?? list[0];
  const ask = (what: Asked["what"], origin?: TaskItem) => setDialog({ what, origin, project: origin?.project ?? project?.id });
  const target = list.find((item) => item.id === dialog?.project);
  const agents = useResource<AgentSpec[]>(project ? `projects/${(target ?? project).id}/agents/` : null, never);
  const mine = tasks.data?.filter((item) => item.project === project?.id) ?? [];
  const waiting = useWaiting(tasks.data ?? [], selected?.id);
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
  // A branch to merge goes with this choice alone: the next one, or the page read again, does not ask for it.
  const [toMerge, setToMerge] = useState("");
  const pick = (id: number | null, branch = "") => { setTaskId(id); setToMerge(branch); setFront(null); store("banco-task", String(id ?? "")); setNotice(null); setNews(null); history.replaceState(null, "", id ? `#task-${id}` : location.pathname); };
  // Like any IDE: opening a project shows its folder, on the branch it is on.
  const openFolder = async (id: number) => {
    pick(null);
    try {
      const { id: task } = await api<{ id: number }>(`projects/${id}/open/`, "POST");
      await tasks.reload();
      pick(task);
    } catch (reason) { notify((reason as Error).message, true); }
  };
  const choose = (id: number) => { setProjectId(id); store("banco-project", String(id)); void openFolder(id); };
  // Leaving would leave behind what is not saved: the file comes in front, and one is told why one stays.
  const [front, setFront] = useState<Unsaved | null>(null);
  const leave = async () => {
    const left = await saveAll();
    if (!left) return onLogout();
    pick(left.task);
    setFront(left);
    notify(t("You are still signed in: {0} is not saved yet.", left.path), true);
  };
  const close = () => setDialog(null);
  const held = useRef(false);
  const tree = <TaskTree held={held} projects={list} tasks={tasks.data ?? []} current={selected?.id ?? null} onPick={pick} onNew={(from) => ask("task", from)} />;

  const picker = (
    <select id="project" aria-label={t("Project")} title={project?.name} value={project?.id ?? ""} onChange={(e) => e.target.value === "add" ? ask("project") : choose(Number(e.target.value))}>
      {!list.length && <option value="">{t("No project")}</option>}{list.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}<option value="add">{t("Add project…")}</option></select>);
  const menu = (
    <details className="related gear"><summary className="icon" title={t("Menu")} aria-label={t("Menu")}><Icon name="gear" /></summary><div className="menu" onClick={(e) => (e.currentTarget.parentElement as HTMLDetailsElement).removeAttribute("open")}>
      {project && <button onClick={() => ask("settings")}>{t("Project settings…")}</button>}<button onClick={() => ask("providers")}>{t("Model connections")}</button>
      {"Notification" in window && Notification.permission === "default" && <button onClick={() => void Notification.requestPermission()}>{t("Turn on notifications")}</button>}
      <button onClick={toggle}>{dark ? t("Light theme") : t("Dark theme")}</button><button onClick={() => void leave()}>{t("Sign out")}</button>
      <span onClick={(e) => e.stopPropagation()}><LanguageField /></span></div></details>);
  const general: Commands = { project: () => ask("project"), settings: () => ask("settings"), interpreter: () => ask("interpreter"), models: () => ask("providers"), theme: toggle, logout: () => void leave() };
  const said = notice && <Said text={notice.text} bad={notice.bad} onClose={() => setNotice(null)} />;
  // A dialog takes its errors with it. What is not an error is about another command: the page says it too, for when the dialog is gone.
  const banner = <>{(!notice?.over || !notice.bad) && said}{notice?.over?.isConnected && createPortal(said, notice.over)}{news && <Said place={shown} text={news.text} onClose={() => setNews(null)} />}</>;

  return (
    <Notice.Provider value={notify}>
      {selected && project && connections
        ? <Ide key={selected.id} id={selected.id} project={project} projects={picker} providers={connections} agents={agents.data ?? []} system={system.data} dark={dark} online={online} front={front} toMerge={toMerge} tasks={mine} tree={tree} waiting={waiting}
          onPick={pick} onNew={() => ask("task")} onProject={() => ask("settings")} onProjectChange={() => void projects.reload()} menu={menu} general={general} notice={banner} />
        : <div className="ide"><header className="bar"><b className="brand">Banco</b>{picker}<span className="grow" />{menu}</header>{banner}
          {board && project ? <main className="work"><Window title={t("Backlog")} onHide={() => setBoard(false)}><Backlog key={project.id} project={project} /></Window></main>
          : <main className="welcome">{!projects.data || !tasks.data ? null : !list.length
            ? <><h1>{t("Choose your first repository")}</h1><p>{t("It opens on the branch it is on, as in any IDE. To have an agent work separately, create a task.")}</p><button className="primary" onClick={() => ask("project")}>{t("Add project")}</button></>
            : <><h1>{project?.name}</h1><p><button className="primary" onClick={() => void openFolder(project!.id)}>{t("Open the folder")}</button></p><p>{t("Or work in a task, which has its own branch, files and conversation.")}</p><p><button onClick={() => ask("task")}>{t("New task")}</button> <button onClick={() => setBoard(true)}>{t("Backlog")}</button></p>{tree}</>}</main>}</div>}
      {dialog?.what === "project" && <AddProject onClose={close} onDone={(id) => { close(); void projects.reload().then(() => choose(id)); }} />}
      {dialog?.what === "task" && target && connections && <NewTask project={target} origin={dialog.origin} providers={connections} agents={agents.data ?? []} onClose={close} onDone={(id) => { close(); void tasks.reload().then(() => pick(id)); }} />}
      {(dialog?.what === "settings" || dialog?.what === "interpreter") && target && <ProjectSettings project={target} onInterpreter={dialog.what === "interpreter"} onClose={close} onChange={() => void projects.reload()}
        onRemoved={() => { void projects.reload(); void tasks.reload(); }} />}
      {dialog?.what === "providers" && providers.data && <Providers providers={providers.data} system={system.data} onClose={close} onChange={() => void providers.reload()} />}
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
