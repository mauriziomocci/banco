import { t } from "./i18n";
import type React from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { type DebugView, type DjangoInfo, type DockerView, type Endpoint, type Hit, type HttpAnswer, type Project, type Task, type Variable, api, useLive, useResource } from "./api";
import { IN_A_FILE, firstOf } from "./hits";
import { FileIcon, Icon, type IconName } from "./icons";
import { Dialog, Letter, Window, useAction, moveInTree } from "./ui";

// --- project files --------------------------------------------------------------------
type Node = { name: string; path: string; children: Node[] | null };

function buildTree(files: string[]): Node[] {
  const top: Node[] = [];
  const folders = new Map<string, Node>();
  const folder = (path: string): Node[] => {
    if (!path) return top;
    let node = folders.get(path);
    if (!node) {
      const cut = path.lastIndexOf("/");
      node = { name: path.slice(cut + 1), path, children: [] };
      folders.set(path, node);
      folder(cut < 0 ? "" : path.slice(0, cut)).push(node);
    }
    return node.children!;
  };
  for (const path of files) {
    const cut = path.lastIndexOf("/");
    folder(cut < 0 ? "" : path.slice(0, cut)).push({ name: path.slice(cut + 1), path, children: null });
  }
  const sort = (nodes: Node[]) => {
    nodes.sort((a, b) => Number(!a.children) - Number(!b.children) || a.name.localeCompare(b.name));
    nodes.forEach((node) => node.children && sort(node.children));
  };
  sort(top);
  return top;
}

const CHANGED: Record<string, string> = { added: t("New since the last commit"), modified: t("Changed since the last commit"), renamed: t("Renamed since the last commit") };

export type FileAction = "create" | "rename" | "delete" | "history" | "local" | "rollback";

export function Files({ title, onHide, name, files, status, active, locked, revertible, onOpen, onAside, onAction }: {
  title: string; onHide: () => void; name: string; files: string[]; status: Map<string, string>; active: string; locked: boolean; revertible: boolean;
  onOpen: (path: string) => void; onAside: (path: string) => void; onAction: (action: FileAction, path: string) => void;
}) {
  const tree = useMemo(() => buildTree(files), [files]);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState("");
  const [menu, setMenu] = useState<{ x: number; y: number; node: Node } | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const reveal = (path: string) => {
    if (!path) return;
    const parts = path.split("/").slice(0, -1);
    setOpen((old) => new Set([...old, ...parts.map((_, index) => parts.slice(0, index + 1).join("/"))]));
    setSelected(path);
  };
  useEffect(() => { reveal(active); }, [active]);
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" }); }, [selected]);
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    window.addEventListener("click", close);
    window.addEventListener("blur", close);
    return () => { window.removeEventListener("click", close); window.removeEventListener("blur", close); };
  }, [menu]);
  const rows: { node: Node; depth: number; open?: boolean }[] = [];
  const walk = (nodes: Node[], depth: number) => nodes.forEach((node) => {
    rows.push({ node, depth, open: node.children ? open.has(node.path) : undefined });
    if (node.children && open.has(node.path)) walk(node.children, depth + 1);
  });
  walk(tree, 0);
  const dirtyFolders = new Set([...status.keys()].flatMap((path) => path.split("/").slice(0, -1).map((_, i, parts) => parts.slice(0, i + 1).join("/"))));
  const toggle = (path: string, value = !open.has(path)) => setOpen((old) => { const next = new Set(old); if (value) next.add(path); else next.delete(path); return next; });
  const activate = (node: Node) => node.children ? toggle(node.path) : onOpen(node.path);
  const parentOf = (path: string) => { const node = rows.find((row) => row.node.path === path)?.node; return node?.children ? `${path}/` : path.includes("/") ? `${path.slice(0, path.lastIndexOf("/"))}/` : ""; };
  const key = (event: React.KeyboardEvent) => {
    const row = rows.find((item) => item.node.path === selected);
    const file = row && !row.node.children ? row.node.path : "";
    if (file && (event.key === "Delete" || event.key === "F6" && event.shiftKey)) { event.preventDefault(); onAction(event.key === "Delete" ? "delete" : "rename", file); return; }
    moveInTree(event, rows, row, { select: ({ node }) => setSelected(node.path), toggle: ({ node }) => toggle(node.path), activate: ({ node }) => activate(node) });
  };
  return (
    <Window title={title} onHide={onHide} extra={<>
        <button className="icon" title={t("New file")} aria-label={t("New file")} disabled={locked} onClick={() => onAction("create", parentOf(selected))}><Icon name="plus" /></button>
        <button className="icon" title={t("Show the open file")} aria-label={t("Show the open file")} onClick={() => reveal(active)}><Icon name="target" /></button>
        <button className="icon" title={t("Collapse all")} aria-label={t("Collapse all")} onClick={() => setOpen(new Set())}><Icon name="collapse" /></button></>}>
      <div className="tree" role="tree" aria-label={t("Files of {0}", name)} tabIndex={0} ref={list} onKeyDown={key}>
        {rows.map(({ node, depth }) => (
          <div key={node.path} role="treeitem" aria-selected={selected === node.path} aria-expanded={node.children ? open.has(node.path) : undefined} aria-level={depth + 1}
            className={node.children ? dirtyFolders.has(node.path) ? "modified" : "" : status.get(node.path) ?? ""} style={{ paddingLeft: 8 + depth * 16 }}
            onClick={(e) => { setSelected(node.path); if ((e.nativeEvent as PointerEvent).pointerType === "touch") activate(node); }} onDoubleClick={() => activate(node)}
            onContextMenu={(e) => { e.preventDefault(); setSelected(node.path); setMenu({ x: Math.min(e.clientX, innerWidth - 200), y: Math.min(e.clientY, innerHeight - 180), node }); }}>
            {node.children ? <span className={`arrow ${open.has(node.path) ? "open" : ""}`} onClick={(e) => { e.stopPropagation(); toggle(node.path); }}><Icon name="chevron" /></span> : <span className="arrow" />}
            {node.children ? <Icon name="files" /> : <FileIcon path={node.path} />}<span>{node.name}</span>
            {!node.children && status.has(node.path) && <><span className="grow" /><Letter status={status.get(node.path)!} since={CHANGED} /></>}
          </div>
        ))}
        {!files.length && <p className="empty">{t("No files")}</p>}
      </div>
      {menu && <div className="menu" role="menu" style={{ left: menu.x, top: menu.y }}>
        {!menu.node.children && <><button role="menuitem" onClick={() => onOpen(menu.node.path)}>{t("Open")}</button><button role="menuitem" onClick={() => onAside(menu.node.path)}>{t("Open beside")}</button></>}
        <button role="menuitem" disabled={locked} onClick={() => onAction("create", parentOf(menu.node.path))}>{t("New file")}</button>
        {!menu.node.children && <><button role="menuitem" disabled={locked} onClick={() => onAction("rename", menu.node.path)}>{t("Rename or move")}</button>
          <button role="menuitem" disabled={locked} onClick={() => onAction("delete", menu.node.path)}>{t("Delete")}</button></>}
        {!menu.node.children && <button role="menuitem" onClick={() => onAction("history", menu.node.path)}>{t("Git history")}</button>}
        {!menu.node.children && <button role="menuitem" onClick={() => onAction("local", menu.node.path)}>{t("Local history")}</button>}
        {revertible && status.has(menu.node.path) && <button role="menuitem" disabled={locked} onClick={() => onAction("rollback", menu.node.path)}>{t("Discard changes")}</button>}
        <button role="menuitem" onClick={() => void navigator.clipboard.writeText(menu.node.path)}>{t("Copy path")}</button>
      </div>}
    </Window>
  );
}

// --- search in files ------------------------------------------------------------------------
/** The last text looked for lives outside: it is still there when the window opens again. */
export function Search({ taskId, wanted, onWanted, onOpen }: { taskId: number; wanted: string; onWanted: (text: string) => void; onOpen: (path: string, line: number) => void }) {
  const [text, setText] = useState(wanted);
  // The last text wins: one asked while another is looked for is looked for next.
  const { data: hits, error, reload } = useResource<Hit[]>(wanted ? `tasks/${taskId}/search/?text=${encodeURIComponent(wanted)}` : null, () => false);
  // The same text asked again: what it had found stays in sight, a failure does not.
  const { busy, run } = useAction();
  const searching = wanted && (busy || (!hits && !error));
  useEffect(() => { setText(wanted); }, [wanted]);
  const groups = new Map<string, Hit[]>();
  const found = hits && firstOf(hits);
  found?.shown.forEach((hit) => groups.set(hit.path, [...(groups.get(hit.path) ?? []), hit]));
  return (
    <div className="window-body">
      <form onSubmit={(e) => { e.preventDefault(); if (text !== wanted) onWanted(text); else if (!busy) void run(reload); }}><input id="search" type="search" autoFocus aria-label={t("Find in files")} placeholder={t("Search in files, then Enter")} value={text} onChange={(e) => setText(e.target.value)} /></form>
      {searching ? <p className="empty" role="status">{t("Searching…")}</p> : error && <pre className="bad" role="alert">{error}</pre>}
      {found && <p className="muted">{found.more ? t("First {0} results", found.shown.length) : found.shown.length === 1 ? t("1 result") : t("{0} results", found.shown.length)}</p>}
      {[...groups].map(([path, lines]) => (
        <details key={path} open className="hits"><summary><span className="file"><FileIcon path={path} /><span>{path}</span></span>{found?.cut.has(path) && <em>{t("First {0} results", IN_A_FILE)}</em>}</summary>
          {lines.map((hit) => <button key={hit.line} onClick={() => onOpen(hit.path, hit.line)}><i>{hit.line}</i>{hit.text.trim()}</button>)}</details>
      ))}
    </div>
  );
}

/** Double Shift: open a file by typing parts of its name. */
export function QuickOpen({ files, problem, onOpen, onSearch, onClose }: { /** None until the list arrives. */ files: string[] | null; problem: string; onOpen: (path: string) => void; onSearch: (text: string) => void; onClose: () => void }) {
  const [text, setText] = useState("");
  const [index, setIndex] = useState(0);
  const parts = text.toLowerCase().split(/\s+/).filter(Boolean);
  const found = (files ?? []).filter((path) => parts.every((part) => path.toLowerCase().includes(part)))
    .sort((a, b) => { const name = (path: string) => Number(!path.split("/").pop()!.toLowerCase().startsWith(parts[0] ?? "")); return name(a) - name(b) || a.length - b.length; }).slice(0, 40);
  const pick = (path?: string) => { if (path) { onOpen(path); onClose(); } };
  // Enter may come before the list: it is kept until there is one. Writing on takes it back, and so does a list that cannot be read.
  const [entered, setEntered] = useState(false);
  useEffect(() => { if (entered && (files || problem)) { setEntered(false); if (files) pick(found[index]); } }, [files, problem, entered]);
  return (
    <Dialog title={t("Go to file")} onClose={onClose}>
      <input id="quick" autoFocus aria-label={t("File name")} placeholder={t("File name")} value={text} onChange={(e) => { setText(e.target.value); setIndex(0); setEntered(false); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setIndex(Math.max(0, Math.min(index + 1, found.length - 1))); }
          if (e.key === "ArrowUp") { e.preventDefault(); setIndex(Math.max(index - 1, 0)); }
          if (e.key === "Enter") { e.preventDefault(); setEntered(true); }
        }} />
      <ul className="quick">{found.map((path, n) => <li key={path}><button aria-current={n === index || undefined} onClick={() => pick(path)}><FileIcon path={path} />{path.split("/").pop()}<span className="where">{path.split("/").slice(0, -1).join("/")}</span></button></li>)}</ul>
      {!files && (problem ? <pre className="bad" role="alert">{problem}</pre> : <p className="empty" role="status">{t("Reading the files…")}</p>)}
      {files && !found.length && <p className="empty">{t("No file with this name.")} <button className="link" onClick={() => { onClose(); onSearch(text); }}>{t("Search files for “{0}”", text)}</button></p>}
    </Dialog>
  );
}

// --- Django: endpoints, HTTP client, commands --------------------------------------------------
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];

export function Endpoints({ task, onOpen, onRequest }: { task: Task; onOpen: (path: string, line: number) => void; onRequest: (endpoint: Endpoint, method: string) => void }) {
  const { data, error, reload } = useResource<DjangoInfo>(`tasks/${task.id}/django/`, () => false);
  const [filter, setFilter] = useState("");
  if (error) return <div className="window-body"><pre className="bad">{error}</pre><button onClick={() => void reload()}>{t("Retry")}</button></div>;
  if (!data) return <p className="empty">{t("Reading the project's endpoints…")}</p>;
  if (!data.django) return <p className="empty">{t("This window is for Django projects: there is no manage.py here.")}</p>;
  const found = data.endpoints.filter((item) => `${item.route} ${item.view} ${item.name}`.toLowerCase().includes(filter.toLowerCase()));
  return (
    <div className="window-body">
      <div className="row"><input id="endpoint-filter" type="search" className="grow" aria-label={t("Filter endpoints")} placeholder={t("Filter")} value={filter} onChange={(e) => setFilter(e.target.value)} />
        <button className="icon" title={t("Refresh")} aria-label={t("Refresh")} onClick={() => void reload()}><Icon name="refresh" /></button></div>
      <ul className="endpoints">{found.map((item, index) => (
        <li key={index}>
          <button className="route" disabled={!item.path} title={item.path ? t("Open the view") : t("View outside the project")} onClick={() => onOpen(item.path, item.line)}><code>{item.route}</code><small>{item.view}{item.name && `, ${item.name}`}</small></button>
          <div className="row">{(item.methods.length ? item.methods : ["GET"]).map((method) => <button key={method} className={`method ${method}`} title={t("Prepare the request")} onClick={() => onRequest(item, method)}>{method}</button>)}</div>
        </li>))}</ul>
      {!found.length && <p className="empty">{t("No endpoints")}</p>}
    </div>
  );
}

export type RequestDraft = { method: string; url: string; headers: string; body: string };
export const EMPTY_REQUEST: RequestDraft = { method: "GET", url: "http://localhost:8001/", headers: "Content-Type: application/json", body: "" };

export function HttpClient({ taskId, draft, setDraft }: { taskId: number; draft: RequestDraft; setDraft: (draft: RequestDraft) => void }) {
  const { busy, run } = useAction();
  const [answer, setAnswer] = useState<HttpAnswer | null>(null);
  const send = () => run(async () => {
    const headers = Object.fromEntries(draft.headers.split("\n").filter((row) => row.includes(":")).map((row) => [row.slice(0, row.indexOf(":")).trim(), row.slice(row.indexOf(":") + 1).trim()]));
    setAnswer(await api(`tasks/${taskId}/http/`, "POST", { ...draft, headers }));
  });
  const set = (values: Partial<RequestDraft>) => setDraft({ ...draft, ...values });
  return (
    <div className="split"><form className="stack" onSubmit={(e) => { e.preventDefault(); void send(); }}>
      <div className="row"><select id="http-method" aria-label={t("Method")} value={draft.method} onChange={(e) => set({ method: e.target.value })}>{METHODS.map((m) => <option key={m}>{m}</option>)}</select>
        <input id="http-url" className="grow mono" aria-label={t("Address")} value={draft.url} onChange={(e) => set({ url: e.target.value })} /><button className="primary" disabled={busy}>{busy ? t("Sending…") : t("Send")}</button></div>
      <textarea id="http-headers" className="mono" rows={2} aria-label={t("Headers")} placeholder={t("Headers, one per line")} value={draft.headers} onChange={(e) => set({ headers: e.target.value })} />
      {draft.method !== "GET" && <textarea id="http-body" className="mono" rows={6} aria-label={t("Body")} placeholder={t("{\"field\": \"value\"}")} value={draft.body} onChange={(e) => set({ body: e.target.value })} />}
    </form>
      <div className="stack">{answer ? <><p><b className={answer.status < 400 ? "ok" : "warn"}>{answer.status} {answer.reason}</b> <span className="muted">{answer.ms} ms</span> <button className="link" disabled={busy} onClick={() => void run(() => api(`tasks/${taskId}/evidence/`, "POST", { kind: "http", title: `${draft.method} ${draft.url}`, text: `${draft.method} ${draft.url}\n${draft.body}\n\n${answer.status} ${answer.reason} (${answer.ms} ms)\n${answer.body}` }), t("Saved to evidence."))}>{t("Save as evidence")}</button></p>{answer.cut && <p className="warn">{answer.cut === "size" ? t("Response cut: it is too long. This is its beginning.") : t("Response interrupted: the server had not finished.")}</p>}<pre className="output">{answer.body || t("Empty response")}</pre>
        <details><summary>{t("Headers")}</summary><pre>{Object.entries(answer.headers).map(([key, value]) => `${key}: ${value}`).join("\n")}</pre></details></> : <p className="empty">{t("The response appears here. The project's server must be running.")}</p>}</div>
    </div>
  );
}

/** `asked` is the command another window proposes: it is read here before it runs. */
export function ManageDialog({ taskId, asked, onRun, onClose }: { taskId: number; asked: string; onRun: (command: string) => void; onClose: () => void }) {
  const { data, error } = useResource<DjangoInfo>(`tasks/${taskId}/django/`, () => false);
  const [text, setText] = useState(asked);
  const word = text.trim().split(/\s+/)[0] ?? "";
  const found = data?.commands.filter((item) => item.name.includes(word)) ?? [];
  const go = (command: string) => { onRun(command); onClose(); };
  return (
    <Dialog title={t("manage.py commands")} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) go(text.trim()); }}><input id="manage" className="mono" autoFocus aria-label={t("Command")} placeholder={t("migrate, makemigrations app, dbshell…")} value={text} onChange={(e) => setText(e.target.value)} /></form>
      {error && <pre className="bad">{error}</pre>}
      {data && !data.django && <p>{t("There is no manage.py here.")}</p>}
      <ul className="quick">{found.map((item) => <li key={item.name}><button onClick={() => go(item.name)}>{item.name}<span className="where">{item.app}</span></button></li>)}</ul>
    </Dialog>
  );
}

// --- debugger ---------------------------------------------------------------------------------
function VariableRow({ item, taskId }: { item: Variable; taskId: number }) {
  const { run } = useAction();
  const [children, setChildren] = useState<Variable[] | null>(null);
  const text = <><b>{item.name}</b> = <span className="muted">{item.type && `{${item.type}} `}</span>{item.value}</>;
  if (!item.ref) return <li>{text}</li>;
  return (
    <li><details onToggle={(event) => {
      if (event.currentTarget.open && !children) void run(async () => setChildren(await api(`tasks/${taskId}/debug/`, "POST", { action: "expand", ref: item.ref })));
    }}><summary>{text}</summary><ul>{children?.map((child) => <VariableRow key={child.name} item={child} taskId={taskId} />)}</ul></details></li>
  );
}

export type DebugAction = "launch" | "attach" | "stop" | "pause" | "continue" | "next" | "step_in" | "step_out";

export function Debugger({ taskId, project, command, view, frame, onAction, onFrame }: {
  taskId: number; project: Project; command: string; view: DebugView | null; frame: number; onAction: (action: DebugAction) => void; onFrame: (id: number) => void;
}) {
  const { run } = useAction();
  const [variables, setVariables] = useState<Variable[] | null>(null);
  const [expression, setExpression] = useState("");
  const [results, setResults] = useState<string[]>([]);
  const output = useRef<HTMLPreElement>(null);
  const top = view?.frames[0];
  useEffect(() => {
    setVariables(null);
    if (view?.state === "stopped" && frame && frame !== top?.id) void run(async () => setVariables(await api(`tasks/${taskId}/debug/`, "POST", { action: "scope", frame })));
  }, [frame, top?.id, top?.line]);
  useEffect(() => { const box = output.current; if (box) box.scrollTop = box.scrollHeight; }, [view?.output]);
  const active = view && ["starting", "running", "stopped"].includes(view.state);
  const halted = view?.state === "stopped";
  const button = (action: DebugAction, icon: IconName, label: string, enabled: boolean) => <button className="icon" title={label} aria-label={label} disabled={!enabled} onClick={() => onAction(action)}><Icon name={icon} /></button>;
  const evaluate = () => expression.trim() && run(async () => {
    const { result } = await api<{ result: string }>(`tasks/${taskId}/debug/`, "POST", { action: "evaluate", expression, frame });
    setResults((old) => [...old.slice(-30), `${expression} = ${result}`]);
    setExpression("");
  });
  return (
    <div className="debug">
      <div className="window-tools">
        {active ? button("stop", "stop", t("Stop"), true) : button("launch", "bug", t("Start debugging (Shift+F9)"), true)}
        {button("continue", "resume", t("Resume (F9)"), halted ?? false)}{button("pause", "pause", t("Pause"), view?.state === "running")}
        {button("next", "over", t("Step over (F8)"), halted ?? false)}{button("step_in", "into", t("Step into (F7)"), halted ?? false)}{button("step_out", "out", t("Step out (Shift+F8)"), halted ?? false)}
        {!active && project.debug_attach && <button onClick={() => onAction("attach")}>{t("Attach to {0}", project.debug_attach)}</button>}
        <span className="muted doing" title={active ? undefined : command}>{halted ? t("Paused at {0}:{1}", top?.file, top?.line) : active ? t("Program running") : command}</span>
        {view?.reason && <span className="warn">{view.reason}</span>}
      </div>
      <div className="columns">
        {halted && <>
          <ul className="frames" aria-label={t("Stack")}>{view.frames.map((item) => <li key={item.id}><button aria-current={item.id === frame || undefined} title={`${item.name}, ${item.file}:${item.line}`} onClick={() => onFrame(item.id)}><span>{item.name}</span><span className="where">{item.file}:{item.line}</span></button></li>)}</ul>
          <div className="vars"><input id="expression" className="mono" aria-label={t("Evaluate an expression")} placeholder={t("Evaluate an expression, then Enter")} value={expression} onChange={(e) => setExpression(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void evaluate(); }} />
            {results.map((item, index) => <code key={index} className="result">{item}</code>)}
            <ul key={`${frame}-${top?.line}`}>{(variables ?? view.variables).map((item) => <VariableRow key={item.name} item={item} taskId={taskId} />)}</ul></div>
        </>}
        <pre className="console" ref={output}>{view?.output || t("The program's output appears here.")}</pre>
      </div>
    </div>
  );
}

// --- docker --------------------------------------------------------------------------
const SERVICE_STATE: Record<string, string> = { running: t("Active"), exited: t("Stopped"), absent: t("Not created"), created: t("Created"), restarting: t("Restarting"), paused: t("Paused"), dead: t("Error") };

export function Docker({ task, onShell }: { task: Task; onShell: (name: string, command: string) => void }) {
  const { busy, run } = useAction();
  const { data: view, error, reload } = useResource<DockerView>(`tasks/${task.id}/docker/`, (e) => e.type === "docker" && e.task === task.id);
  const [log, setLog] = useState("");
  const output = useRef<HTMLPreElement>(null);
  useEffect(() => { if (view) setLog(view.log); }, [view]);
  useLive((event) => { if (event.type === "docker_log" && event.task === task.id) setLog((old) => (old + event.text).slice(-200_000)); });
  useEffect(() => { const box = output.current; if (box) box.scrollTop = box.scrollHeight; }, [log]);
  if (error) return <pre className="bad">{error}</pre>;
  if (!view) return <p>{t("Reading Docker status…")}</p>;
  if (!view.available) return <div className="stack"><p>{view.error}</p><div className="row"><button onClick={() => void reload()}>{t("Retry")}</button></div></div>;
  const act = (action: string, service = "") => run(async () => { setLog(""); await api(`tasks/${task.id}/docker/`, "POST", { action, service }); await reload(); });
  const link = (port: number) => <a key={port} href={`http://${location.hostname}:${port}`} target="_blank" rel="noreferrer">{location.hostname}:{port}</a>;
  return (
    <div className="stack">
      {!view.compose && !view.dockerfile && <p>{t("The worktree has neither a Compose file nor a Dockerfile.")}</p>}
      {view.error && <pre className="bad">{view.error}</pre>}
      {view.compose && <>
        <div className="row"><h3 className="grow">{t("Docker Compose")} <span className="muted">{view.compose}</span></h3>
          <button className="primary" disabled={busy} onClick={() => act("up")}>{t("Start all")}</button>
          <button disabled={busy} onClick={() => act("logs")}>Log</button>
          <button disabled={busy} onClick={() => act("down")}>{t("Stop all")}</button></div>
        <ul className="rows">{view.services.map((service) => (
          <li key={service.name}>
            <b className="of-row">{service.name}</b>
            <span className={`state ${service.state === "running" ? "passed" : ""}`}>{SERVICE_STATE[service.state] ?? service.state}{service.health && `, ${service.health}`}</span>
            <span className="ports grow">{service.ports.map(link)}</span>
            <button disabled={busy} onClick={() => act("logs", service.name)}>Log</button>
            {service.state === "running" && <><button onClick={() => onShell(t("{0} (container)", service.name), `docker compose -p "$BANCO_DOCKER" -f ${view.compose} exec ${service.name} sh`)}>{t("Terminal")}</button><button disabled={busy} onClick={() => act("restart", service.name)}>{t("Restart")}</button></>}
            <button disabled={busy} onClick={() => act(service.state === "running" ? "stop" : "start", service.name)}>{service.state === "running" ? t("Stop") : t("Start")}</button>
          </li>))}</ul>
      </>}
      {view.dockerfile && <div className="row"><h3 className="grow">{t("Dockerfile")}</h3>
        {view.container && <><span className="state">{SERVICE_STATE[view.container.state] ?? view.container.state}</span><span className="ports">{view.container.ports.map(link)}</span>
          {view.container.state === "running" && <button onClick={() => onShell("container", `docker exec -it ${view.container!.name} sh`)}>{t("Terminal")}</button>}
          <button disabled={busy} onClick={() => act("container_logs")}>Log</button>
          <button disabled={busy} onClick={() => act("stop_container")}>{t("Remove")}</button></>}
        <button className={view.compose ? "" : "primary"} disabled={busy} onClick={() => act("run")}>{view.container ? t("Rebuild") : t("Build and start")}</button></div>}
      {(log || view.running) && <><div className="row"><h3 className="grow">{t("Output")}</h3>{view.running && <button onClick={() => act("cancel")}>{t("Interrupt")}</button>}</div><pre className="log" ref={output}>{log}</pre></>}
    </div>
  );
}
