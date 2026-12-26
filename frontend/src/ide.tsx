import { LOCAL, RunConfigs, debuggable } from "./run";
import { type PointerEvent as ReactPointerEvent, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type AgentSpec, type BlameLine, type DebugView, type DiffFile, type LogRow, type Project, type RunConfig, type Provider, type SourceFile, type System, type Task, type TaskItem, api, useResource } from "./api";
import { type EditAction, Editor, type EditorHandle, placeComment } from "./editor";
import { Kubernetes } from "./kubernetes";
import { Preview, previewKind } from "./preview";
import { FileIcon, Icon, type IconName } from "./icons";
import { MAC, keys } from "./keys";
import { Agents, Checks, Commit, Conversation, Draft, Note, checkText } from "./review";
import { ModelInput } from "./settings";
import { type DebugAction, Debugger, Docker, EMPTY_REQUEST, Endpoints, type FileAction, Files, HttpClient, ManageDialog, QuickOpen, Search } from "./tools";
import { type ShellCommand, Terminals } from "./terminal";
import { type Place, RefactorDialog, type Refactoring, SHORTCUTS, type Usages, UsageList, refactorTitle, refactorings } from "./refactor";
import { DatabaseWindow } from "./database";
import { Deleted, LocalHistory } from "./history";
import { Branches, type GitAction, History, Unfinished } from "./git";
import { EvidenceList, Plan, SpecKit } from "./method";
import { ContextMenu, type Menu, MenuBar, type MenuItem } from "./menubar";
import { Confirm, Dialog, Field, Tabs, useAction } from "./ui";

export const MODES: Record<string, string> = { acceptEdits: "Chiede per i comandi", default: "Chiede sempre", plan: "Prepara solo il piano" };

/** State that comes back at the next visit. */
export function useStored<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try { return JSON.parse(localStorage.getItem(key) ?? "") as T; } catch { return initial; }
  });
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage may be full or off */ } }, [key, value]);
  return [value, setValue] as const;
}

// --- open files -------------------------------------------------------------------------
type Buffer = {
  disk: string; text: string; loaded: { text: string }; original: string; diff: boolean; deleted: boolean; error: string; conflict: boolean;
  uses: string[]; usedBy: string[]; saving: boolean;
};

function useBuffers(task: Task, files: DiffFile[]) {
  const buffers = useRef(new Map<string, Buffer>());
  const timers = useRef(new Map<string, number>());
  const [tabs, setTabs] = useStored<string[]>(`banco-tabs-${task.id}`, []);
  const [active, setActive] = useStored(`banco-active-${task.id}`, "");
  const [, redraw] = useState(0);
  const refresh = () => redraw((n) => n + 1);
  const blocked = useRef(false);
  const latestFiles = useRef(files);
  latestFiles.current = files;
  blocked.current = task.status === "working" || task.status === "queued" || task.gate.checks.state === "running";
  const url = `tasks/${task.id}/file/`;
  const origin = useRef(task.base_commit);
  const tip = useRef(task.base_commit);
  tip.current = task.base_commit;

  const load = async (path: string, wantDiff?: boolean) => {
    const old = buffers.current.get(path);
    const change = latestFiles.current.find((item) => item.path === path);
    const base = { text: "", disk: "", original: "", diff: wantDiff ?? old?.diff ?? false, deleted: false, error: "", conflict: false, uses: [] as string[], usedBy: [] as string[], saving: false };
    if (previewKind(path) === "media") {
      buffers.current.set(path, { ...base, loaded: { text: "" } });
      refresh();
      return;
    }
    try {
      const original = old?.original !== undefined && !old.error && origin.current === tip.current ? old.original
        : (await api<{ content: string }>(`tasks/${task.id}/original/?path=${encodeURIComponent(change?.old_path ?? path)}`)).content;
      if (change?.status === "deleted") {
        buffers.current.set(path, { ...base, original, deleted: true, diff: true, loaded: { text: "" } });
      } else {
        const source = await api<SourceFile>(`${url}?path=${encodeURIComponent(path)}`);
        const now = buffers.current.get(path);
        const links = { uses: [...new Set(source.uses.map((item) => item.path))], usedBy: source.used_by };
        if (now && now.text !== now.disk) { Object.assign(now, links, { original }); if (source.content !== now.disk) now.conflict = true; }
        else if (now && now.disk === source.content && !now.error && !now.deleted) Object.assign(now, links, { original });
        else buffers.current.set(path, { ...base, ...links, original, disk: source.content, text: source.content, loaded: { text: source.content } });
      }
    } catch (error) {
      buffers.current.set(path, { ...base, loaded: { text: "" }, error: (error as Error).message });
    }
    refresh();
  };

  const flush = async (path: string): Promise<void> => {
    clearTimeout(timers.current.get(path));
    const buffer = buffers.current.get(path);
    if (!buffer || buffer.saving || buffer.conflict || buffer.text === buffer.disk || blocked.current) return;
    buffer.saving = true;
    const { text } = buffer;
    try {
      await api(url, "PUT", { path, content: text, expected: buffer.disk });
      buffer.disk = text;
    } catch (error) {
      // Either the file changed on disk, or a turn or check has just started: tell them apart.
      const now = await api<SourceFile>(`${url}?path=${encodeURIComponent(path)}`).catch(() => null);
      if (now && now.content !== buffer.disk) buffer.conflict = true;
      else buffer.error = "";
      void error;
    }
    buffer.saving = false;
    refresh();
    if (buffer.text !== buffer.disk && !buffer.conflict) schedule(path);
  };
  const schedule = (path: string) => {
    clearTimeout(timers.current.get(path));
    timers.current.set(path, window.setTimeout(() => void flush(path), 900));
  };

  const change = (path: string, text: string) => {
    const buffer = buffers.current.get(path);
    if (!buffer) return;
    const before = buffer.text !== buffer.disk;
    buffer.text = text;
    schedule(path);
    if (before !== (text !== buffer.disk) || previewKind(path)) refresh();
  };
  const open = useCallback((path: string, wantDiff?: boolean) => {
    setTabs((old) => old.includes(path) ? old : [...old, path]);
    setActive(path);
    const buffer = buffers.current.get(path);
    if (buffer && !buffer.error) { if (wantDiff !== undefined && !buffer.deleted) { buffer.diff = wantDiff; refresh(); } } else void load(path, wantDiff);
  }, [task.id]);
  const close = (path: string, save = true) => {
    clearTimeout(timers.current.get(path));
    if (save) void flush(path).then(() => buffers.current.delete(path)); else buffers.current.delete(path);
    setTabs((old) => {
      const next = old.filter((item) => item !== path);
      if (active === path) setActive(next[Math.min(old.indexOf(path), next.length - 1)] ?? "");
      return next;
    });
  };
  const resolve = async (path: string, mine: boolean) => {
    const buffer = buffers.current.get(path)!;
    const now = await api<SourceFile>(`${url}?path=${encodeURIComponent(path)}`);
    buffer.conflict = false;
    buffer.disk = now.content;
    if (mine) await flush(path);
    else { buffer.text = now.content; buffer.loaded = { text: now.content }; }
    refresh();
  };
  const rename = (from: string, to: string) => {
    buffers.current.delete(from);
    setTabs((old) => old.map((item) => item === from ? to : item));
    if (active === from) setActive(to);
  };

  // A tab without a buffer: restored from the last visit, or just renamed.
  useEffect(() => { tabs.forEach((path) => { if (!buffers.current.has(path)) void load(path); }); }, [tabs]);
  // The tree hash changes with every edit on disk, ours or the agent's.
  useEffect(() => { void Promise.all(tabs.map((path) => load(path))).then(() => { origin.current = task.base_commit; }); }, [task.gate.tree, task.base_commit, files]);
  useEffect(() => { if (!blocked.current) tabs.forEach((path) => { const b = buffers.current.get(path); if (b && b.text !== b.disk) schedule(path); }); }, [task.status, task.gate.checks.state]);
  const unsaved = tabs.some((path) => { const b = buffers.current.get(path); return b && b.text !== b.disk; });
  useEffect(() => {
    if (!unsaved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);
  return { buffers: buffers.current, tabs, active, setActive, open, close, change, flush, resolve, rename, unsaved, toggleDiff: (path: string) => { const b = buffers.current.get(path); if (b) { b.diff = !b.diff; refresh(); } } };
}

// --- layout -------------------------------------------------------------------------------
type Left = "files" | "commit" | "tasks" | "search" | "endpoints";
type Right = "agent" | "spec" | "plan" | "team";
type Bottom = "evidence" | "database" | "usages" | "git" | "kubernetes" | "terminal" | "debug" | "run" | "checks" | "http";
const LEFT: [Left, IconName, string][] = [["files", "files", `Progetto (${keys("⌘1")})`], ["commit", "commit", `Commit (${keys("⌘K")})`], ["tasks", "tasks", `Task (${keys("⌘2")})`], ["search", "search", `Cerca nei file (${keys("⇧⌘F")})`], ["endpoints", "endpoints", "Endpoint"]];
const BOTTOM: [Bottom, IconName, string][] = [["git", "branch", `Git (${keys("⌘9")})`], ["database", "database", "Database"], ["run", "docker", "Docker"], ["kubernetes", "kubernetes", "Kubernetes"], ["checks", "checks", "Verifiche"], ["evidence", "evidence", "Prove"], ["debug", "bug", `Debug (${keys("⌘5")})`], ["terminal", "terminal", `Terminale (${keys("⌥F12")})`]];
const RIGHT: [Right, IconName, string][] = [["agent", "agent", `Agente (${keys("⌘3")})`], ["spec", "spec", `Spec Kit (${keys("⌘4")})`], ["plan", "plan", "Piano"], ["team", "team", "Subagenti"]];
const TITLES: Record<Left | Right | Bottom, string> = { files: "Progetto", commit: "Commit", tasks: "Task", search: "Cerca", endpoints: "Endpoint", agent: "Agente", spec: "Spec Kit", plan: "Piano", evidence: "Prove", team: "Subagenti", terminal: "Terminale", debug: "Debug", run: "Docker", database: "Database", usages: "Utilizzi", git: "Git", kubernetes: "Kubernetes", checks: "Verifiche", http: "Client HTTP" };

function Window({ title, onHide, children, extra, className = "" }: { title: string; onHide: () => void; children: ReactNode; extra?: ReactNode; className?: string }) {
  return <section className={`window ${className}`} aria-label={title}><header><h2>{title}</h2><span className="grow" />{extra}<button className="icon" title="Nascondi" aria-label={`Nascondi ${title}`} onClick={onHide}><Icon name="hide" /></button></header>{children}</section>;
}

function Splitter({ axis, onMove }: { axis: "x" | "y"; onMove: (delta: number) => void }) {
  const down = (event: ReactPointerEvent) => {
    event.preventDefault();
    let last = axis === "x" ? event.clientX : event.clientY;
    const move = (e: PointerEvent) => { const now = axis === "x" ? e.clientX : e.clientY; onMove(now - last); last = now; };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); document.body.classList.remove("dragging"); };
    document.body.classList.add("dragging");
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  return <div className={`splitter ${axis}`} role="separator" aria-orientation={axis === "x" ? "vertical" : "horizontal"} onPointerDown={down} />;
}

const ACTIONS: [string, string][] = [
  ["Spiega", "Spiegami come funziona {file}: scopo, flusso e punti delicati. Non modificare niente."],
  ["Scrivi i test", "Scrivi i test mancanti per {file}, compresi casi limite ed errori. Eseguili."],
  ["Documenta", "Scrivi la documentazione di {file} in docs/, in Markdown, con esempi d'uso reali e un diagramma Mermaid dove aiuta."],
  ["Disegna l'architettura", "Crea docs/architecture.md con diagrammi Mermaid dell'architettura reale del progetto: componenti, flusso delle richieste e modello dei dati. Ricavali dal codice, senza inventare."],
  ["Aggiorna il README", "Aggiorna il README: installazione, configurazione, comandi e variabili d'ambiente. Verifica ogni comando sul codice."],
  ["Prepara Docker", "Prepara o migliora Dockerfile e compose.yaml: build a più stadi, utente non root, healthcheck e dipendenze tra servizi."],
  ["Prepara Kubernetes", "Prepara i manifest Kubernetes in k8s/: Deployment con probe, risorse e securityContext, Service, ConfigMap e, dove serve, Ingress. Nessun segreto in chiaro. Non applicarli al cluster."],
];
const STATES: Record<string, [string, string]> = {
  approval: ["Aspetta te", "warn"], queued: ["In coda", "info"], working: ["Al lavoro", "info"], failed: ["Errore", "warn"], checking: ["Verifiche in corso", "info"],
  plan: ["Piano da approvare", "warn"], checks_failed: ["Verifica fallita", "warn"], comments: ["Commenti aperti", "warn"], review: ["Da approvare", ""], empty: ["Nessuna modifica", "quiet"], folder: ["Sul branch attuale", "quiet"], committed: ["Committato", "quiet"], missing: ["Worktree mancante", "warn"],
};
export function TaskList({ tasks, current, onPick, onNew }: { tasks: TaskItem[]; current: number | null; onPick: (id: number) => void; onNew: () => void }) {
  return (
    <div className="window-body tasks"><button className="primary" onClick={onNew}>Nuovo task</button>
      {tasks.map((item) => { const [label, tone] = STATES[item.state] ?? [item.state, ""]; return <button key={item.id} aria-current={item.id === current || undefined} onClick={() => onPick(item.id)}><b>{item.title}</b><span className={tone}>{label}</span></button>; })}
      {!tasks.length && <p className="empty">Nessun task in questo progetto</p>}</div>
  );
}

export type Commands = Record<"project" | "settings" | "models" | "theme" | "logout", () => void>;
type Props = {
  general: Commands;
  id: number; project: Project; projects: ReactNode; providers: Provider[]; agents: AgentSpec[]; system: System | null; dark: boolean; online: boolean; tasks: TaskItem[];
  onPick: (id: number | null) => void; onNew: () => void; onProject: () => void; onProjectChange: () => void; menu: (extra: ReactNode) => ReactNode; notice: ReactNode;
};

export function Ide(props: Props) {
  const { data: task, error, reload } = useResource<Task>(`tasks/${props.id}/`, (e) => e.type === "task" && e.task === props.id);
  // Branches and files may change outside Banco: look again when the user comes back.
  useEffect(() => { const look = () => void reload(); window.addEventListener("focus", look); return () => window.removeEventListener("focus", look); }, [reload]);
  if (!task) return <div className="loading">{error ? <><pre className="bad">{error}</pre><button onClick={() => props.onPick(null)}>Torna ai task</button></> : <p className="empty">Apro il task…</p>}</div>;
  return <TaskIde {...props} task={task} onRefresh={reload} />;
}

function TaskIde({ task, project, projects, providers, agents, system, dark, online, tasks, onPick, onNew, onProject, onProjectChange, onRefresh, menu, general, notice }: Props & { task: Task; onRefresh: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [left, setLeft] = useStored<Left | null>("banco-left", "files");
  const [right, setRight] = useStored<Right | null>("banco-right", "agent");
  const [bottom, setBottom] = useStored<Bottom | null>("banco-bottom", null);
  // The conversation in the place of the editor. A task starts there, a folder starts from its files.
  const [wide, setWide] = useStored(`banco-wide-${task.id}`, !task.in_place);
  useEffect(() => { if (right !== "agent") setWide(false); }, [right]);
  const [size, setSize] = useStored("banco-size", { left: 280, right: 380, bottom: 280 });
  const diff = useResource<DiffFile[]>(`tasks/${task.id}/diff/`, () => false);
  const listing = useResource<string[]>(`tasks/${task.id}/files/`, () => false);
  const debug = useResource<DebugView>(`tasks/${task.id}/debug/`, (e) => e.type === "debug" && e.task === task.id);
  const changes = useMemo(() => diff.data ?? [], [diff.data]);
  const open = useBuffers(task, changes);
  const [target, setTarget] = useState<{ path: string; line: number } | null>(null);
  const [cursor, setCursor] = useState({ line: 1, column: 1 });
  const [frame, setFrame] = useState(0);
  const [command, setCommand] = useState<ShellCommand | null>(null);
  const [past, setPast] = useState("");
  const [commit, setCommit] = useState<LogRow | null>(null);
  const [wrap, setWrap] = useStored("banco-wrap", false);
  const [annotated, setAnnotated] = useState("");
  const [blame, setBlame] = useState<BlameLine[] | null>(null);
  const [wanted, setWanted] = useState("");
  const [views, setViews] = useStored<Record<string, "code" | "split" | "preview">>(`banco-views-${task.id}`, {});
  const [message, setMessage] = useStored(`banco-message-${task.id}`, "");
  const [request, setRequest] = useState(EMPTY_REQUEST);
  const [dialog, setDialog] = useState<"deleted" | "branches" | "quick" | "manage" | "delete" | "configs" | "keys" | null>(null);
  const [fileDialog, setFileDialog] = useState<{ action: FileAction; path: string; to: string } | null>(null);
  const handles = useRef(new Map<string, EditorHandle>());
  const working = task.status === "working" || task.status === "queued";
  const view = debug.data;
  const debugging = view ? ["starting", "running", "stopped"].includes(view.state) : false;
  const status = useMemo(() => new Map(changes.map((item) => [item.path, item.status])), [changes]);
  const files = listing.data ?? [];
  useEffect(() => { void diff.reload(); void listing.reload(); }, [task.gate.tree, task.base_commit]);
  useEffect(() => { if (task.approvals.length) setRight("agent"); }, [task.approvals.length]);
  useEffect(() => { if (task.plan_state === "draft" && task.plan) setRight("plan"); }, [task.plan_state, task.plan]);

  const show = (path: string, line?: number, asDiff?: boolean) => { open.open(path, asDiff); setWide(false); setTarget(line ? { path, line } : null); };
  const go = (path: string, line?: number, asDiff?: boolean) => { show(path, line, asDiff); if (matchMedia("(max-width: 900px)").matches) { setLeft(null); setBottom(null); setRight(null); } };
  const toggle = <T,>(value: T | null, set: (next: T | null) => void, next: T) => set(value === next ? null : next);
  const shell = (name: string, text: string) => { setCommand({ name, text }); setBottom("terminal"); };

  // --- git
  useEffect(() => {
    let current = true;
    if (annotated) void api<BlameLine[]>(`tasks/${task.id}/blame/?path=${encodeURIComponent(annotated)}`).then((lines) => { if (current) setBlame(lines); }).catch(() => setBlame(null)); else setBlame(null);
    return () => { current = false; };
  }, [annotated, task.gate.tree, task.base_commit]);
  const gitAction = async (path: string, body: object): Promise<string> => {
    const before = new Set(files);
    try {
      await Promise.all(open.tabs.map(open.flush));
      await api(`tasks/${task.id}/${path}/`, "POST", body);
      return "";
    } catch (reason) { return (reason as Error).message; } finally {
      await onRefresh();
      const after = new Set(await api<string[]>(`tasks/${task.id}/files/`).catch(() => files));
      // Files that exist only on the other branch lose their tab, like in any IDE.
      open.tabs.forEach((item) => { if (before.has(item) && !after.has(item)) open.close(item, false); });
    }
  };
  const git: GitAction = (action, values = {}, done) => run(async () => { const failure = await gitAction("git", { action, ...values }); if (failure) throw new Error(failure); }, done);
  const askFor = (text: string) => { setMessage(text); setRight("agent"); setTimeout(() => document.getElementById("message")?.focus(), 60); };

  // --- debugger
  const [picked, setPicked] = useStored(`banco-run-${project.id}`, "");
  const config = project.run_configs.find((item) => item.name === picked) ?? project.run_configs[0];
  const act = (action: DebugAction, what: RunConfig | undefined = config) => {
    if (action === "launch" && !what) { setDialog("configs"); return; }
    setBottom("debug");
    void run(async () => {
      await marking.current;
      await Promise.all(open.tabs.map(open.flush));
      await api(`tasks/${task.id}/debug/`, "POST", { action, ...(action === "launch" && { type: what!.type, command: what!.command, interpreter: what!.interpreter }) });
      await debug.reload();
    });
  };
  // The server knows how to reach the interpreter: here, in a Compose service or in an image.
  const start = (what: RunConfig | undefined = config) => {
    if (!what) { setDialog("configs"); return; }
    void run(async () => {
      await Promise.all(open.tabs.map(open.flush));
      shell(what.name, (await api<{ text: string }>(`tasks/${task.id}/run-line/`, "POST", what)).text);
    });
  };
  const python = (name: string, command: string): RunConfig => ({ name, type: "python", command, interpreter: "" });
  const top = view?.state === "stopped" ? view.frames[0] : undefined;
  useEffect(() => {
    setFrame(top?.id ?? 0);
    const own = view?.frames.find((item) => item.path);
    if (own) { setBottom("debug"); show(own.path); setFrame(own.id); }
  }, [top?.id, top?.line]);
  const current = view?.state === "stopped" ? view.frames.find((item) => item.id === frame) : undefined;
  const pickFrame = (id: number) => { setFrame(id); const item = view?.frames.find((f) => f.id === id); if (item?.path) show(item.path); };
  // On its own: a breakpoint just clicked must not make the next command get lost, and a start waits for it.
  const marking = useRef<Promise<unknown>>(Promise.resolve());
  const togglePoint = (path: string, line: number) => {
    const lines = task.breakpoints[path] ?? [];
    marking.current = api(`tasks/${task.id}/breakpoints/`, "PUT", { path, lines: lines.includes(line) ? lines.filter((n) => n !== line) : [...lines, line] }).then(() => onRefresh(), () => onRefresh());
  };
  const runTest = (path: string, name: string, withDebug: boolean) => {
    const test = python("Test singolo", `-m pytest ${path}::${name}`);
    if (withDebug) act("launch", test); else start(test);
  };
  const ask = () => {
    const selected = handles.current.get(open.active)?.selection();
    if (!open.active || !selected) return;
    const where = selected.from === selected.to ? `${open.active}:${selected.from}` : `${open.active}:${selected.from}-${selected.to}`;
    setMessage((old) => `${old ? `${old}\n\n` : ""}In ${where}${selected.text.trim() ? `\n\`\`\`\n${selected.text}\n\`\`\`` : ""}\n`);
    setRight("agent");
    setTimeout(() => { const box = document.getElementById("message") as HTMLTextAreaElement | null; box?.focus(); box?.setSelectionRange(box.value.length, box.value.length); }, 60);
  };

  const quick = (template: string) => {
    setMessage(template.replaceAll("{file}", open.active || "il progetto"));
    setTimeout(() => document.getElementById("message")?.focus(), 60);
  };

  // --- shortcuts, the ones PyCharm users have in their fingers
  const shift = useRef(0);
  const pressed = useRef<(event: KeyboardEvent) => void>(() => {});
  pressed.current = (event) => {
    if (event.key === "Shift" && !event.repeat) {
      if (event.timeStamp - shift.current < 350) setDialog("quick");
      shift.current = event.timeStamp;
      return;
    }
    shift.current = 0;
    const mod = event.metaKey || event.ctrlKey;
    const name = `${mod ? "Mod-" : ""}${event.altKey ? "Alt-" : ""}${event.shiftKey ? "Shift-" : ""}${event.altKey && /^Key[A-Z]$/.test(event.code) ? event.code.slice(3).toLowerCase() : event.key.length === 1 ? event.key.toLowerCase() : event.key}`;
    const halted = view?.state === "stopped";
    const actions: Record<string, (() => void) | false> = {
      "Mod-1": () => toggle(left, setLeft, "files"), "Mod-2": () => toggle(left, setLeft, "tasks"), "Mod-3": () => toggle(right, setRight, "agent"), "Mod-4": () => toggle(right, setRight, "spec"), "Mod-5": () => toggle(bottom, setBottom, "debug"), "Mod-w": () => { if (open.active && !wide) open.close(open.active); }, "Mod-9": () => toggle(bottom, setBottom, "git"), "Mod-Shift-k": task.in_place && (() => setDialog("branches")),
      "Mod-k": () => setLeft("commit"), "Mod-Shift-f": () => setLeft("search"), "Mod-Shift-o": () => setDialog("quick"), "Mod-Shift-n": () => setDialog("quick"), "Alt-F12": () => toggle(bottom, setBottom, "terminal"), "Mod-Shift-F12": () => { setLeft(null); setRight(null); setBottom(null); }, "Mod-Alt-r": () => setDialog("manage"),
      "Shift-F10": () => start(), "Shift-F9": () => { if (debuggable(config)) act("launch"); }, F9: halted && (() => act("continue")), F8: halted && (() => act("next")), F7: halted && (() => act("step_in")), "Shift-F8": halted && (() => act("step_out")), "Mod-F2": debugging && (() => act("stop")),
    };
    const action = actions[name];
    if (action) { event.preventDefault(); action(); }
  };
  useEffect(() => { 
    // The terminal swallows every key. Ctrl with a letter belongs to the shell (Ctrl+K cuts a line there):
    // take before it only what no shell uses, that is function keys, Cmd, and Ctrl with Shift or a digit.
    const inShell = (event: KeyboardEvent) => event.target instanceof Element && !!event.target.closest(".shell");
    const early = (event: KeyboardEvent) => {
      if (!inShell(event) || !(/^F\d+$/.test(event.key) || event.metaKey || (event.ctrlKey && (event.shiftKey || /^Digit/.test(event.code))))) return;
      pressed.current(event);
      if (event.defaultPrevented) event.stopPropagation();
    };
    const late = (event: KeyboardEvent) => { if (!inShell(event)) pressed.current(event); };
    window.addEventListener("keydown", early, true);
    window.addEventListener("keydown", late);
    return () => { window.removeEventListener("keydown", early, true); window.removeEventListener("keydown", late); };
  }, []);

  const fileAction = (action: FileAction, path: string) => {
    if (action === "local") { void open.flush(path).then(() => setOlder(path)); return; }
    if (action === "history") { setPast(path); setBottom("git"); } else setFileDialog({ action, path, to: path });
  };

  // --- refactoring
  const [refactoring, setRefactoring] = useState<{ action: Refactoring; place: Place } | null>(null);
  const [menuAt, setMenuAt] = useState<{ x: number; y: number; items: MenuItem[] } | null>(null);
  const closeMenu = useCallback(() => setMenuAt(null), []);
  const [found, setFound] = useState<Usages | null>(null);
  const [older, setOlder] = useState("");
  const here = (): Place | null => { const place = handles.current.get(open.active)?.place(); return place ? { path: open.active, ...place } : null; };
  const refactor = (action: Refactoring) => {
    const place = here();
    if (!place || working) return;
    if (!refactorings(place.path).includes(action)) return;
    void Promise.all(open.tabs.map(open.flush)).then(() => setRefactoring({ action, place }));
  };
  const showAuthors = (path: string) => setAnnotated(annotated === path ? "" : path);
  const marginMenu = (path: string, line: number): MenuItem[] => {
    const written = annotated === path ? blame?.[line - 1] : undefined;
    return [
      { label: annotated === path ? "Nascondi gli autori (Git Blame)" : "Mostra gli autori (Git Blame)", run: () => showAuthors(path) },
      ...(written?.sha ? [{ label: `Apri il commit ${written.sha.slice(0, 7)}`, run: () => {
        setPast(path); setBottom("git");
        setCommit({ sha: written.sha, author: written.author, date: new Date(Number(written.time) * 1000).toISOString(), subject: written.summary, merge: false, refs: [] });
      } }] : []),
      { label: "Storia del file", run: () => fileAction("history", path) }, "-",
      { label: (task.breakpoints[path] ?? []).includes(line) ? "Togli il breakpoint" : "Metti il breakpoint", keys: "⌘F8", run: () => togglePoint(path, line) }, "-",
      { label: "Manda a capo le righe lunghe", on: wrap, run: () => setWrap(!wrap) },
    ];
  };
  const codeMenu = (path: string): MenuItem[] => {
    const act = (action: EditAction) => () => void run(async () => { await handles.current.get(path)?.edit(action); });
    const editing: MenuItem[] = working ? [] : [
      ...refactorings(path).map((action) => ({ label: `${refactorTitle(action)}…`, keys: SHORTCUTS[action], run: () => refactor(action) })),
      { label: "Annulla l'ultimo refactoring", run: () => void undoRefactoring() }, "-",
      ...(/\.(pyi?|[mc]?jsx?|tsx?|json|css|scss|html|md|ya?ml)$/.test(path) ? [{ label: "Riformatta il file", keys: "⌥⌘L", run: () => void run(async () => { await handles.current.get(path)?.reformat(); }) }] : []),
    ];
    return [
      { label: "Vai alla definizione", keys: SHORTCUTS.definition, run: define }, { label: "Trova utilizzi", keys: SHORTCUTS.usages, run: usages }, "-", ...editing,
      { label: "Storia locale", run: () => fileAction("local", path) },
      { label: "Metti o togli il breakpoint", keys: "⌘F8", run: () => { const place = here(); if (place) togglePoint(path, place.line); } }, { label: "Chiedi all'agente", keys: "⌥↩", run: ask }, "-",
      ...(working ? [] : [{ label: "Taglia", keys: "⌘X", run: act("cut") }]), { label: "Copia", keys: "⌘C", run: act("copy") }, ...(working ? [] : [{ label: "Incolla", keys: "⌘V", run: act("paste") }]),
    ];
  };
  const define = () => { const place = here(); if (place) void run(async () => { await open.flush(place.path); const found = await api<{ path: string; line: number }>(`tasks/${task.id}/definition/?path=${encodeURIComponent(place.path)}&line=${place.line}&column=${place.column}`); go(found.path, found.line); }); };
  const usages = () => {
    const place = here();
    if (!place) return;
    setFound(null); setBottom("usages");
    void run(async () => { await open.flush(place.path); setFound(await api<Usages>(`tasks/${task.id}/usages/?${new URLSearchParams({ path: place.path, line: String(place.line), column: String(place.column) })}`)); }).then((ok) => { if (!ok) setBottom(null); });
  };
  const undoRefactoring = () => run(async () => { await Promise.all(open.tabs.map(open.flush)); await api(`tasks/${task.id}/refactor/`, "POST", { action: "undo" }); await onRefresh(); }, "Refactoring annullato.");

  // --- file operations
  const [fixImports, setFixImports] = useState(true);
  const applyFile = () => {
    const { action, path, to } = fileDialog!;
    if (action === "rollback") { setFileDialog(null); void git("rollback", { paths: [path] }, "Modifiche annullate."); return; }
    void run(async () => {
      await open.flush(path);
      await api(`tasks/${task.id}/files/`, "POST", action === "create" ? { action, path: to } : { action, path, to, imports: action === "rename" && fixImports });
      setFileDialog(null);
      await listing.reload();
      if (action === "create") go(to);
      if (action === "rename") open.rename(path, to);
      if (action === "delete") open.close(path);
    });
  };

  const buffer = open.buffers.get(open.active);
  const kind = previewKind(open.active);
  const look = kind === "media" ? "preview" : kind === "text" ? views[open.active] ?? (/\.(md|markdown|mmd|mermaid)$/i.test(open.active) ? "split" : "code") : "code";
  const provider = providers.find((item) => item.id === task.provider);
  const update = (body: object) => run(() => api(`tasks/${task.id}/`, "PATCH", body));
  const stripe = <T extends string>(items: [T, IconName, string][], value: T | null, set: (next: T | null) => void, badge?: (key: T) => number | string) => items.map(([key, icon, label]) => (
    <button key={key} className="icon" title={label} aria-label={label} aria-pressed={value === key} onClick={() => toggle(value, set, key)}><Icon name={icon} />{badge?.(key) ? <span className="badge">{badge(key)}</span> : null}</button>));
  const orphans = buffer?.diff ? task.comments.filter((c) => c.path === open.active && c.state !== "resolved" && !placeComment(c, buffer.loaded.text.split("\n"))) : [];

  // --- the menus: everything that the windows and the shortcuts can do, in one place
  const text = !wide && !!buffer && !buffer.error && kind !== "media"; // what works on a file needs to see it
  const writable = text && !working && !buffer?.deleted;
  const edit = (action: EditAction) => () => void run(async () => { await handles.current.get(open.active)?.edit(action); });
  const pane = (key: Bottom, label: string, keys?: string) => ({ label, keys, on: bottom === key, run: () => toggle(bottom, setBottom, key) });
  const flow = (action: "next" | "step_in" | "step_out" | "continue", label: string, keys: string) => ({ label, keys, off: view?.state !== "stopped", run: () => act(action) });
  const possible = writable ? refactorings(open.active) : [];
  const menus: Menu[] = [
    { title: "File", items: [
      { label: "Aggiungi progetto…", run: general.project }, { label: "Nuovo file…", off: working, run: () => fileAction("create", open.active.split("/").slice(0, -1).concat("").join("/")) }, { label: "Nuovo task…", run: onNew }, "-",
      { label: "Storia locale del file", off: !text, run: () => fileAction("local", open.active) }, { label: "File eliminati di recente", run: () => setDialog("deleted") }, { label: "Chiudi la scheda", keys: "⌘W", off: !open.active || wide, run: () => open.close(open.active) }, { label: "Chiudi tutte le schede", off: !open.tabs.length, run: () => open.tabs.forEach((path) => open.close(path)) }, "-",
      { label: "Impostazioni del progetto…", run: general.settings }, { label: "Modelli…", run: general.models }, ...(system?.ide ? [{ label: "Apri nell'IDE esterno", run: () => void run(() => api(`tasks/${task.id}/open-ide/`, "POST")) }] : []), "-",
      { label: task.in_place ? "Chiudi la cartella…" : "Elimina il task…", run: () => setDialog("delete") }, { label: "Esci dall'account", run: general.logout }] },
    { title: "Modifica", items: [
      { label: "Annulla", keys: "⌘Z", off: !writable, run: edit("undo") }, { label: "Ripeti", keys: "⇧⌘Z", off: !writable, run: edit("redo") }, "-",
      { label: "Taglia", keys: "⌘X", off: !writable, run: edit("cut") }, { label: "Copia", keys: "⌘C", off: !text, run: edit("copy") }, { label: "Incolla", keys: "⌘V", off: !writable, run: edit("paste") }, { label: "Seleziona tutto", keys: "⌘A", off: !text, run: edit("selectAll") }, "-",
      { label: "Trova e sostituisci nel file", keys: "⌘F", off: !text, run: edit("find") }, { label: "Cerca nei file", keys: "⇧⌘F", run: () => setLeft("search") }] },
    { title: "Vista", items: [
      { label: "Progetto", keys: "⌘1", on: left === "files", run: () => toggle(left, setLeft, "files") }, { label: "Commit", keys: "⌘K", on: left === "commit", run: () => toggle(left, setLeft, "commit") }, { label: "Task", keys: "⌘2", on: left === "tasks", run: () => toggle(left, setLeft, "tasks") }, { label: "Endpoint", on: left === "endpoints", run: () => toggle(left, setLeft, "endpoints") }, "-",
      { label: "Agente", keys: "⌘3", on: right === "agent", run: () => toggle(right, setRight, "agent") }, { label: "Allarga la conversazione", on: wide, run: () => { setRight("agent"); setWide(!wide); } }, { label: "Spec Kit", keys: "⌘4", on: right === "spec", run: () => toggle(right, setRight, "spec") }, { label: "Piano", on: right === "plan", run: () => toggle(right, setRight, "plan") }, { label: "Subagenti", on: right === "team", run: () => toggle(right, setRight, "team") }, "-",
      pane("terminal", "Terminale", "⌥F12"), pane("git", "Git", "⌘9"), pane("debug", "Debug", "⌘5"), pane("checks", "Verifiche"), pane("evidence", "Prove"), pane("database", "Database"), pane("run", "Docker"), pane("kubernetes", "Kubernetes"), "-",
      { label: "Nascondi tutte le finestre", keys: "⇧⌘F12", run: () => { setLeft(null); setRight(null); setBottom(null); } }, { label: dark ? "Tema chiaro" : "Tema scuro", run: general.theme }] },
    { title: "Naviga", items: [
      { label: "Vai al file…", keys: "⇧⇧", run: () => setDialog("quick") }, { label: "Vai alla riga…", keys: "⌘L", off: !text, run: edit("line") }, { label: "Vai alla definizione", keys: SHORTCUTS.definition, off: !text, run: () => define() }, { label: "Trova utilizzi", keys: SHORTCUTS.usages, off: !text, run: usages }, { label: "Prossimo problema", keys: "F2", off: !text, run: edit("problem") }] },
    { title: "Codice", items: [
      { label: "Riformatta il file", keys: "⌥⌘L", off: !writable, run: () => void run(async () => { await handles.current.get(open.active)?.reformat(); }) }, { label: "Commenta o decommenta", keys: "⌘/", off: !writable, run: edit("comment") }, "-",
      { label: "Differenze con l'ultimo commit", on: !!buffer?.diff, off: !text, run: () => open.toggleDiff(open.active) }, { label: "Autori delle righe", on: annotated === open.active && !!open.active, off: !text, run: () => showAuthors(open.active) }, { label: "Manda a capo le righe lunghe", on: wrap, run: () => setWrap(!wrap) }, "-",
      { label: "Chiedi all'agente", keys: "⌥↩", off: !text, run: ask }] },
    { title: "Refactor", items: [
      ...(["rename", "extract_variable", "extract_function", "inline", "move", "signature", "imports"] as Refactoring[]).map((action) => ({ label: `${refactorTitle(action)}…`, keys: SHORTCUTS[action], off: !possible.includes(action), run: () => refactor(action) })), "-",
      { label: "Annulla l'ultimo refactoring", off: working, run: () => void undoRefactoring() }] },
    { title: "Esegui", items: [
      { label: config ? `Esegui «${config.name}»` : "Esegui…", keys: "⇧F10", run: () => start() }, { label: config ? `Debug «${config.name}»` : "Debug…", keys: "⇧F9", off: debugging || !debuggable(config), run: () => act("launch") }, { label: "Ferma", keys: "⌘F2", off: !debugging, run: () => act("stop") }, "-",
      flow("continue", "Riprendi", "F9"), flow("next", "Passo successivo", "F8"), flow("step_in", "Entra", "F7"), flow("step_out", "Esci dalla funzione", "⇧F8"), { label: "Metti o togli il breakpoint", off: !text, run: () => { const place = here(); if (place) togglePoint(open.active, place.line); } }, "-",
      { label: "Esegui le verifiche", off: working || task.gate.checks.state === "none", run: () => { setBottom("checks"); void run(() => api(`tasks/${task.id}/checks/run/`, "POST")); } }, { label: "Modifica configurazioni…", run: () => setDialog("configs") }] },
    { title: "Git", items: [
      { label: "Commit…", keys: "⌘K", run: () => setLeft("commit") }, { label: "Push…", keys: "⇧⌘K", off: !task.in_place, run: () => setDialog("branches") }, { label: "Aggiorna dal remoto", off: !task.repository?.upstream || working, run: () => void git("pull", {}, "Branch aggiornato.") }, "-",
      { label: "Branch…", off: !task.in_place, run: () => setDialog("branches") }, { label: "Cronologia", keys: "⌘9", run: () => { setPast(""); setBottom("git"); } }, { label: "Cronologia del file", off: !text, run: () => fileAction("history", open.active) }, { label: "Annulla le modifiche del file…", off: !task.in_place || !status.has(open.active) || working || wide, run: () => fileAction("rollback", open.active) }] },
    { title: "Strumenti", items: [
      { label: "Comandi manage.py…", keys: "⌥⌘R", run: () => setDialog("manage") }, pane("http", "Client HTTP"), pane("database", "Database"), pane("run", "Docker"), pane("kubernetes", "Kubernetes")] },
    { title: "Aiuto", items: [{ label: "Scorciatoie da tastiera", run: () => setDialog("keys") }] },
  ];
  const commands = menus.flatMap((menu) => menu.items.flatMap((item) => item === "-" || !item.keys ? [] : [{ menu: menu.title, ...item }]));

  return (
    <div className="ide">
      <MenuBar menus={menus} />
      <header className="bar">
        {projects}
        <select id="task" className="grow-little" aria-label="Task" value={task.id} onChange={(e) => onPick(Number(e.target.value))}>{tasks.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select>
        <button className="icon" title="Nuovo task" aria-label="Nuovo task" onClick={onNew}><Icon name="plus" /></button>
        <button className="branch" title={task.in_place ? "Branch della cartella" : "Branch del task"} onClick={() => task.in_place ? setDialog("branches") : setBottom("git")}><Icon name="branch" /><span>{task.branch}</span>{task.repository && task.repository.behind > 0 && <small>↓{task.repository.behind}</small>}{task.repository && task.repository.ahead > 0 && <small>↑{task.repository.ahead}</small>}</button>
        <span className="grow" />
        {working && <span className="pulse">{task.approvals.length ? "L'agente aspetta te" : "Agente al lavoro"}</span>}
        <select id="run-config" aria-label="Configurazione di avvio" title={config?.command} value={config?.name ?? ""} onChange={(e) => { if (e.target.value === "\n") setDialog("configs"); else setPicked(e.target.value); }}>
          {!config && <option value="">Nessuna configurazione</option>}{project.run_configs.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}<option value={"\n"}>Modifica configurazioni…</option></select>
        <button className="icon go" title={`Esegui (${keys("⇧F10")})`} aria-label="Esegui" disabled={busy} onClick={() => start()}><Icon name="play" /></button>
        <button className="icon go" title={debuggable(config) ? `Debug (${keys("⇧F9")})` : "Il debug c'è per Python, Node e Java"} aria-label="Debug" disabled={busy || debugging || !debuggable(config)} onClick={() => act("launch")}><Icon name="bug" /></button>
        <button className="icon halt" title={`Ferma (${keys("⌘F2")})`} aria-label="Ferma" disabled={!debugging} onClick={() => act("stop")}><Icon name="stop" /></button>
        {menu(<>
          <button onClick={() => setDialog("quick")}>Vai al file <kbd>{keys("⇧⇧")}</kbd></button><button onClick={() => setDialog("manage")}>Comandi manage.py <kbd>{keys("⌥⌘R")}</kbd></button><button onClick={() => setBottom("http")}>Client HTTP</button><button onClick={() => setDialog("deleted")}>File eliminati di recente</button>
          {system?.ide && <button onClick={() => run(() => api(`tasks/${task.id}/open-ide/`, "POST"))}>Apri nell'IDE esterno</button>}<button onClick={() => setDialog("delete")}>{task.in_place ? "Chiudi la cartella" : "Elimina il task"}</button></>)}
      </header>
      {notice}
      {task.in_place && <Unfinished task={task} onOpen={(path) => go(path)} onAct={git} onAsk={askFor} />}
      <div className="work">
        <nav className="stripe" aria-label="Finestre">{stripe(LEFT, left, setLeft, (key) => key === "commit" ? changes.length : key === "tasks" ? tasks.filter((t) => t.state === "approval").length : 0)}<span className="grow" />{stripe(BOTTOM, bottom, setBottom, (key) => key === "checks" ? task.gate.checks.failed : 0)}</nav>
        <div className="center">
          <div className={`upper ${wide ? "talking" : ""}`}>
            {left && <><div className="side" style={{ width: size.left }}><Window title={left === "files" ? project.name : TITLES[left]} onHide={() => setLeft(null)}>
              {left === "files" && <Files name={project.name} files={files} status={status} active={open.active} locked={working} onOpen={(path) => go(path)} revertible={task.in_place} onAction={fileAction} />}
              {left === "commit" && <Commit task={task} files={changes} providers={providers} unsaved={open.unsaved} onOpen={(path) => go(path, undefined, true)} onChecks={() => setBottom("checks")} />}
              {left === "tasks" && <TaskList tasks={tasks} current={task.id} onPick={onPick} onNew={onNew} />}
              {left === "search" && <Search taskId={task.id} wanted={wanted} onWanted={setWanted} onOpen={go} />}
              {left === "endpoints" && <Endpoints task={task} onOpen={go} onRequest={(item, method) => { setRequest({ ...request, method, url: `${request.url.match(/^https?:\/\/[^/]+/)?.[0] ?? "http://localhost:8001"}${item.route}` }); setBottom("http"); }} />}
            </Window></div><Splitter axis="x" onMove={(d) => setSize((old) => ({ ...old, left: Math.min(Math.max(old.left + d, 180), 700) }))} /></>}
            <main className="editors">
              <Tabs label="File aperti" className="file-tabs" items={open.tabs} active={open.active} title={(path) => path} onPick={(path) => { open.setActive(path); setTarget(null); }} onClose={(path) => open.close(path)}>{(path) => { const b = open.buffers.get(path); return <>
                <FileIcon path={path} /><span className={`name ${status.get(path) ?? ""}`}>{path.split("/").pop()}</span>{b && b.text !== b.disk && <span className="unsaved" title="Salvataggio in corso" />}</>; }}</Tabs>
              {buffer && !buffer.error && <div className="crumbs"><span className="grow">{open.active.split("/").join(" › ")}</span>
                {(buffer.uses.length > 0 || buffer.usedBy.length > 0) && <details className="related"><summary>Moduli collegati</summary><div className="menu">
                  {buffer.uses.length > 0 && <b>Usa</b>}{buffer.uses.map((path) => <button key={path} onClick={() => go(path)}>{path}</button>)}{buffer.usedBy.length > 0 && <b>Usato da</b>}{buffer.usedBy.map((path) => <button key={path} onClick={() => go(path)}>{path}</button>)}</div></details>}
                {kind === "text" && (["code", "split", "preview"] as const).map((item) => <button key={item} className="text" aria-pressed={look === item} onClick={() => setViews({ ...views, [open.active]: item })}>{{ code: "Codice", split: "Affiancati", preview: "Anteprima" }[item]}</button>)}
                <button className="text" onClick={ask} title={keys("⌥↩")}>Chiedi all'agente</button>
                {!buffer.deleted && kind !== "media" && <button className="text" title="Chi ha scritto ogni riga" aria-pressed={annotated === open.active} onClick={() => showAuthors(open.active)}>Autori</button>}
                {!buffer.deleted && kind !== "media" && <button className="text" aria-pressed={buffer.diff} onClick={() => open.toggleDiff(open.active)}>Differenze</button>}</div>}
              {buffer?.conflict && <div className="notice bad"><span className="grow">Il file è cambiato su disco mentre lo modificavi.</span><button onClick={() => run(() => open.resolve(open.active, false))}>Ricarica dal disco</button><button onClick={() => run(() => open.resolve(open.active, true))}>Tieni la mia versione</button></div>}
              {orphans.length > 0 && <div className="orphans">{orphans.map((comment) => <Note key={comment.id} comment={comment} task={task} />)}</div>}
              {buffer?.error && <p className="empty">{buffer.error}</p>}
              <div className="panes">
              {open.tabs.map((path) => { const b = open.buffers.get(path); return b && !b.error && previewKind(path) !== "media" ? (
                <Editor key={path} taskId={task.id} path={path} version={task.gate.tree} loaded={b.loaded} original={b.diff ? b.original : null} dark={dark} readOnly={working || b.deleted} visible={path === open.active && look !== "preview"} target={target?.path === path ? target : null}
                  blame={annotated === path ? blame : null} breakpoints={task.breakpoints[path] ?? []} stoppedAt={current?.path === path ? current.line : null} comments={task.comments.filter((c) => c.path === path && c.state !== "resolved")}
                  renderComment={(comment) => <Note comment={comment} task={task} />} renderDraft={(line, text, close) => <Draft task={task} path={path} line={line} text={text} onClose={close} />}
                  onChange={(text) => open.change(path, text)} onBlur={() => void open.flush(path)} onToggle={(line) => togglePoint(path, line)} onCursor={(line, column) => setCursor({ line, column })} onTest={(name, withDebug) => runTest(path, name, withDebug)} onAsk={ask} onFormat={() => void run(async () => { await handles.current.get(path)?.reformat(); })} onRefactor={refactor} onUsages={usages} onMenu={(x, y) => setMenuAt({ x, y, items: codeMenu(path) })} onMargin={(x, y, line) => setMenuAt({ x, y, items: marginMenu(path, line) })} wrap={wrap}
                  onDefinition={(line, column) => run(async () => { await open.flush(path); const found = await api<{ path: string; line: number }>(`tasks/${task.id}/definition/?path=${encodeURIComponent(path)}&line=${line}&column=${column}`); go(found.path, found.line); })}
                  handle={(handle) => { if (handle) handles.current.set(path, handle); else handles.current.delete(path); }} />) : null; })}
              {buffer && !buffer.error && !buffer.deleted && look !== "code" && <Preview key={open.active} taskId={task.id} path={open.active} text={buffer.text} version={task.gate.tree} dark={dark} onOpen={(path) => go(path)} />}
              </div>
              {!open.tabs.length && <div className="hints"><p>Vai al file <kbd>{keys("⇧⇧")}</kbd></p><p>Cerca nei file <kbd>{keys("⇧⌘F")}</kbd></p><p>Commit <kbd>{keys("⌘K")}</kbd></p><p>Agente <kbd>{keys("⌘3")}</kbd></p><p>Terminale <kbd>{keys("⌥F12")}</kbd></p><p className="muted">Doppio clic su un file per aprirlo</p></div>}
            </main>
            {right && <>{!wide && <Splitter axis="x" onMove={(d) => setSize((old) => ({ ...old, right: Math.min(Math.max(old.right - d, 260), 900) }))} />}<div className="side" style={{ width: size.right }}><Window title={TITLES[right]} onHide={() => setRight(null)} className="right" extra={right === "agent" && <button className="icon expand" title={wide ? "Riporta di lato" : "Allarga"} aria-label="Allarga la conversazione" aria-pressed={wide} onClick={() => setWide(!wide)}><Icon name="expand" /></button>}>
              {right === "agent" ? <div className="window-body"><Conversation controls={<>
                <select id="quick-actions" aria-label="Azioni rapide" title="Azioni rapide" value="" onChange={(e) => quick(e.target.value)}><option value="">+</option>{ACTIONS.map(([label, text]) => <option key={label} value={text}>{label}</option>)}</select>
                <select id="task-mode" aria-label="Permessi" title="Permessi" value={task.permission_mode} disabled={busy} onChange={(e) => update({ permission_mode: e.target.value })}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
                <select id="task-provider" aria-label="Chi lavora" title="Chi lavora" value={task.provider} disabled={busy} onChange={(e) => update({ provider: Number(e.target.value) })}>{providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
                <TaskModel key={`${task.provider}-${task.model}`} task={task} provider={provider} onSave={(model) => update({ model })} /></>} task={task} text={message} setText={setMessage} /></div> : right === "spec" ? <div className="window-body"><SpecKit task={task} onOpen={(path) => go(path)} onNew={onNew} /></div>
                : right === "plan" ? <div className="window-body"><Plan key={task.plan_state} task={task} dark={dark} onOpen={(path) => go(path)} /></div> : <div className="window-body"><Agents task={task} available={agents} /></div>}
            </Window></div></>}
          </div>
          {bottom && <><Splitter axis="y" onMove={(d) => setSize((old) => ({ ...old, bottom: Math.min(Math.max(old.bottom - d, 120), innerHeight - 220) }))} /><div className="under" style={{ height: size.bottom }}><Window title={TITLES[bottom]} onHide={() => setBottom(null)}>
            {bottom === "terminal" && <Terminals task={task} command={command} onSent={() => setCommand(null)} />}
            {bottom === "database" && <DatabaseWindow taskId={task.id} dark={dark} onAsk={askFor} />}
            {bottom === "usages" && <UsageList found={found} onOpen={(path, line) => go(path, line)} />}
            {bottom === "git" && <History task={task} path={past} chosen={commit} onTaken={() => setCommit(null)} onPath={setPast} onOpen={(path) => go(path)} onAct={git} />}
            {bottom === "debug" && <Debugger taskId={task.id} project={project} command={config ? `${config.type === "python" ? "python " : ""}${config.command}` : ""} view={view} frame={frame} onAction={act} onFrame={pickFrame} />}
            {bottom === "run" && <div className="window-body"><Docker task={task} onShell={shell} /></div>}
            {bottom === "kubernetes" && <div className="window-body"><Kubernetes task={task} onOpen={(path) => go(path)} /></div>}
            {bottom === "checks" && <div className="window-body"><Checks task={task} onSettings={onProject} /></div>}
            {bottom === "evidence" && <div className="window-body"><EvidenceList task={task} /></div>}
            {bottom === "http" && <div className="window-body"><HttpClient taskId={task.id} draft={request} setDraft={setRequest} /></div>}
          </Window></div></>}
        </div>
        <nav className="stripe" aria-label="Finestre dell'agente">{stripe(RIGHT, right, setRight, (key) => key === "agent" ? task.approvals.length : key === "spec" ? 0 : key === "plan" ? (task.plan_state === "draft" ? 1 : 0) : task.agents.filter((a) => a.status === "running").length)}</nav>
      </div>
      <footer className="status">
        <button onClick={() => task.in_place ? setDialog("branches") : setLeft("commit")} title="Branch">{task.branch}</button>
        <button className={["passed", "none"].includes(task.gate.checks.state) ? "" : "warn"} onClick={() => setBottom("checks")}>{checkText(task.gate.checks)}</button><span className="grow" />
        {open.unsaved && <span>Salvo…</span>}<button className="wide" title="Interprete del progetto" onClick={onProject}>{project.interpreter === LOCAL ? "Python locale" : project.interpreter.replace(/^compose:/, "Compose: ").replace(/^image:/, "Docker: ")}</button>{buffer && <span>{cursor.line}:{cursor.column}</span>}<span className="wide">UTF-8</span><span>{online ? `Sessioni su ${system?.host ?? "…"}` : "Connessione persa. Riprovo…"}</span>
      </footer>
      {refactoring && <RefactorDialog taskId={task.id} {...refactoring} files={files} onClose={() => setRefactoring(null)} onDone={async (text) => { setRefactoring(null); await run(onRefresh, text); }} />}
      {menuAt && <ContextMenu at={menuAt} items={menuAt.items} onClose={closeMenu} />}
      {older && <LocalHistory taskId={task.id} path={older} locked={working} onClose={() => setOlder("")} onRestored={async () => { await onRefresh(); await listing.reload(); }} />}
      {dialog === "deleted" && <Deleted taskId={task.id} onClose={() => setDialog(null)} onPick={(path) => { setDialog(null); setOlder(path); }} />}
      {dialog === "branches" && task.in_place && <Branches task={task} onClose={() => setDialog(null)} onPush={() => gitAction("push", {})} onAct={(action, values) => gitAction("git", { action, ...values })} />}
      {dialog === "quick" && <QuickOpen files={files} onOpen={(path) => go(path)} onSearch={(text) => { setWanted(text); setLeft("search"); }} onClose={() => setDialog(null)} />}
      {dialog === "configs" && <RunConfigs project={project} selected={config?.name ?? ""} onClose={() => setDialog(null)} onSaved={(name) => { setPicked(name); onProjectChange(); setDialog(null); }} />}
      {dialog === "keys" && <Dialog title="Scorciatoie da tastiera" onClose={() => setDialog(null)}><ul className="keys">{commands.map((item) => <li key={`${item.menu}-${item.label}`}><span>{item.label}</span><kbd>{keys(item.keys!)}</kbd></li>)}</ul>{!MAC && <p className="muted">Nel terminale Ctrl con una lettera resta alla shell: per usare queste scorciatoie torna prima nell'editor.</p>}</Dialog>}
      {dialog === "manage" && <ManageDialog taskId={task.id} onRun={(command) => start(python("manage.py", `manage.py ${command}`))} onClose={() => setDialog(null)} />}
      {dialog === "delete" && <Confirm title={task.in_place ? "Chiudere la cartella?" : "Eliminare il task?"} action={task.in_place ? "Chiudi la cartella" : "Elimina il task"} onClose={() => setDialog(null)} text={task.in_place ? "Si perde la conversazione con l'agente. I tuoi file e i tuoi branch restano come sono." : `Si perdono la conversazione e le modifiche non committate.${task.gate.committed || task.commit_sha ? ` Il branch ${task.branch} con i suoi commit resta nel repository.` : ""}`}
        onYes={() => run(() => api(`tasks/${task.id}/`, "DELETE"), "Task eliminato.").then((ok) => { setDialog(null); if (ok) onPick(null); })} />}
      {fileDialog?.action === "delete" && <Confirm title="Eliminare il file?" text={fileDialog.path} action="Elimina" onYes={applyFile} onClose={() => setFileDialog(null)} />}
      {fileDialog?.action === "rollback" && <Confirm title="Annullare le modifiche?" text={`${fileDialog.path} torna com'era nell'ultimo commit. Se è un file nuovo viene eliminato.`} action="Annulla le modifiche" onYes={applyFile} onClose={() => setFileDialog(null)} />}
      {fileDialog && ["create", "rename"].includes(fileDialog.action) && <Dialog title={fileDialog.action === "create" ? "Nuovo file" : "Rinomina o sposta"} onClose={() => setFileDialog(null)}>
        <form onSubmit={(e) => { e.preventDefault(); applyFile(); }}><Field label="Percorso nel progetto"><input id="file-path" className="mono" autoFocus required value={fileDialog.to} onChange={(e) => setFileDialog({ ...fileDialog, to: e.target.value })} /></Field>{fileDialog.action === "rename" && refactorings(fileDialog.path).length > 1 && <label className="check"><input type="checkbox" checked={fixImports} onChange={(e) => setFixImports(e.target.checked)} /> Correggi gli import negli altri file</label>}<button className="primary" disabled={busy}>{fileDialog.action === "create" ? "Crea" : "Rinomina"}</button></form></Dialog>}
    </div>
  );
}

function TaskModel({ task, provider, onSave }: { task: Task; provider?: Provider; onSave: (model: string) => void }) {
  const [model, setModel] = useState(task.model);
  return <span className="model" onBlur={() => { if (model !== task.model) onSave(model); }}><ModelInput id="task-model" label="Modello" provider={provider} value={model} onChange={setModel} /></span>;
}
