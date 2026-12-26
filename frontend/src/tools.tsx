import { FitAddon } from "@xterm/addon-fit";
import { Terminal as XTerm } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import type React from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { type DebugView, type DjangoInfo, type DockerView, type Endpoint, type Hit, type HttpAnswer, type Project, type Task, type Variable, api, emit, useLive, useResource } from "./api";
import { FileIcon, Icon, type IconName } from "./icons";
import { Dialog, useAction } from "./ui";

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

export type FileAction = "create" | "rename" | "delete";

export function Files({ name, files, status, active, locked, onOpen, onAction }: {
  name: string; files: string[]; status: Map<string, string>; active: string; locked: boolean;
  onOpen: (path: string) => void; onAction: (action: FileAction, path: string) => void;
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
  const rows: { node: Node; depth: number }[] = [];
  const walk = (nodes: Node[], depth: number) => nodes.forEach((node) => {
    rows.push({ node, depth });
    if (node.children && open.has(node.path)) walk(node.children, depth + 1);
  });
  walk(tree, 0);
  const dirtyFolders = new Set([...status.keys()].flatMap((path) => path.split("/").slice(0, -1).map((_, i, parts) => parts.slice(0, i + 1).join("/"))));
  const toggle = (path: string, value = !open.has(path)) => setOpen((old) => { const next = new Set(old); if (value) next.add(path); else next.delete(path); return next; });
  const activate = (node: Node) => node.children ? toggle(node.path) : onOpen(node.path);
  const parentOf = (path: string) => { const node = rows.find((row) => row.node.path === path)?.node; return node?.children ? `${path}/` : path.includes("/") ? `${path.slice(0, path.lastIndexOf("/"))}/` : ""; };
  const key = (event: React.KeyboardEvent) => {
    const index = rows.findIndex((row) => row.node.path === selected);
    const node = rows[index]?.node;
    const actions: Record<string, () => void> = {
      ArrowDown: () => setSelected(rows[Math.min(index + 1, rows.length - 1)]?.node.path ?? ""),
      ArrowUp: () => setSelected(rows[Math.max(index - 1, 0)]?.node.path ?? ""),
      ArrowRight: () => node?.children && toggle(node.path, true),
      ArrowLeft: () => node?.children && open.has(node.path) ? toggle(node.path, false) : selected.includes("/") && setSelected(selected.slice(0, selected.lastIndexOf("/"))),
      Enter: () => node && activate(node), F4: () => node && activate(node),
      F6: () => event.shiftKey && node && !node.children && onAction("rename", node.path),
      Delete: () => node && !node.children && onAction("delete", node.path),
    };
    if (actions[event.key]) { event.preventDefault(); actions[event.key](); }
  };
  return (
    <>
      <div className="window-tools">
        <button className="icon" title="Nuovo file" aria-label="Nuovo file" disabled={locked} onClick={() => onAction("create", parentOf(selected))}><Icon name="plus" /></button>
        <button className="icon" title="Mostra il file aperto" aria-label="Mostra il file aperto" onClick={() => reveal(active)}><Icon name="target" /></button>
        <button className="icon" title="Comprimi tutto" aria-label="Comprimi tutto" onClick={() => setOpen(new Set())}><Icon name="hide" /></button>
      </div>
      <div className="tree" role="tree" aria-label={`File di ${name}`} tabIndex={0} ref={list} onKeyDown={key}>
        {rows.map(({ node, depth }) => (
          <div key={node.path} role="treeitem" aria-selected={selected === node.path} aria-expanded={node.children ? open.has(node.path) : undefined} aria-level={depth + 1}
            className={node.children ? dirtyFolders.has(node.path) ? "modified" : "" : status.get(node.path) ?? ""} style={{ paddingLeft: 8 + depth * 16 }}
            onClick={(e) => { setSelected(node.path); if ((e.nativeEvent as PointerEvent).pointerType === "touch") activate(node); }} onDoubleClick={() => activate(node)}
            onContextMenu={(e) => { e.preventDefault(); setSelected(node.path); setMenu({ x: Math.min(e.clientX, innerWidth - 200), y: Math.min(e.clientY, innerHeight - 180), node }); }}>
            {node.children ? <span className={`arrow ${open.has(node.path) ? "open" : ""}`} onClick={(e) => { e.stopPropagation(); toggle(node.path); }}><Icon name="chevron" /></span> : <span className="arrow" />}
            {node.children ? <Icon name="files" /> : <FileIcon path={node.path} />}<span>{node.name}</span>
          </div>
        ))}
        {!files.length && <p className="empty">Nessun file</p>}
      </div>
      {menu && <div className="menu" role="menu" style={{ left: menu.x, top: menu.y }}>
        {!menu.node.children && <button role="menuitem" onClick={() => onOpen(menu.node.path)}>Apri</button>}
        <button role="menuitem" disabled={locked} onClick={() => onAction("create", parentOf(menu.node.path))}>Nuovo file</button>
        {!menu.node.children && <><button role="menuitem" disabled={locked} onClick={() => onAction("rename", menu.node.path)}>Rinomina o sposta</button>
          <button role="menuitem" disabled={locked} onClick={() => onAction("delete", menu.node.path)}>Elimina</button></>}
        <button role="menuitem" onClick={() => void navigator.clipboard.writeText(menu.node.path)}>Copia percorso</button>
      </div>}
    </>
  );
}

// --- search in files ------------------------------------------------------------------------
export function Search({ taskId, onOpen }: { taskId: number; onOpen: (path: string, line: number) => void }) {
  const { busy, run } = useAction();
  const [text, setText] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const go = () => run(async () => setHits(await api<Hit[]>(`tasks/${taskId}/search/?text=${encodeURIComponent(text)}`)));
  const groups = new Map<string, Hit[]>();
  hits?.forEach((hit) => groups.set(hit.path, [...(groups.get(hit.path) ?? []), hit]));
  return (
    <div className="window-body">
      <form onSubmit={(e) => { e.preventDefault(); void go(); }}><input id="search" type="search" autoFocus aria-label="Cerca nei file" placeholder="Cerca nei file, poi Invio" value={text} onChange={(e) => setText(e.target.value)} /></form>
      {busy && <p className="empty">Cerco…</p>}
      {hits && <p className="muted">{hits.length === 300 ? "Primi 300 risultati" : hits.length === 1 ? "1 risultato" : `${hits.length} risultati`}</p>}
      {[...groups].map(([path, found]) => (
        <details key={path} open className="hits"><summary><FileIcon path={path} /> {path}</summary>
          {found.map((hit) => <button key={hit.line} onClick={() => onOpen(hit.path, hit.line)}><i>{hit.line}</i>{hit.text.trim()}</button>)}</details>
      ))}
    </div>
  );
}

/** Double Shift: open a file by typing parts of its name. */
export function QuickOpen({ files, onOpen, onClose }: { files: string[]; onOpen: (path: string) => void; onClose: () => void }) {
  const [text, setText] = useState("");
  const [index, setIndex] = useState(0);
  const parts = text.toLowerCase().split(/\s+/).filter(Boolean);
  const found = files.filter((path) => parts.every((part) => path.toLowerCase().includes(part)))
    .sort((a, b) => { const name = (path: string) => Number(!path.split("/").pop()!.toLowerCase().startsWith(parts[0] ?? "")); return name(a) - name(b) || a.length - b.length; }).slice(0, 40);
  const pick = (path?: string) => { if (path) { onOpen(path); onClose(); } };
  return (
    <Dialog title="Vai al file" onClose={onClose}>
      <input id="quick" autoFocus aria-label="Nome del file" placeholder="Nome del file" value={text} onChange={(e) => { setText(e.target.value); setIndex(0); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setIndex(Math.min(index + 1, found.length - 1)); }
          if (e.key === "ArrowUp") { e.preventDefault(); setIndex(Math.max(index - 1, 0)); }
          if (e.key === "Enter") pick(found[index]);
        }} />
      <ul className="quick">{found.map((path, n) => <li key={path}><button aria-current={n === index || undefined} onClick={() => pick(path)}><FileIcon path={path} />{path.split("/").pop()}<span className="where">{path.split("/").slice(0, -1).join("/")}</span></button></li>)}</ul>
    </Dialog>
  );
}

// --- Django: endpoints, HTTP client, commands --------------------------------------------------
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];

export function Endpoints({ task, onOpen, onRequest }: { task: Task; onOpen: (path: string, line: number) => void; onRequest: (endpoint: Endpoint, method: string) => void }) {
  const { data, error, reload } = useResource<DjangoInfo>(`tasks/${task.id}/django/`, () => false);
  const [filter, setFilter] = useState("");
  if (error) return <div className="window-body"><pre className="bad">{error}</pre><button onClick={() => void reload()}>Riprova</button></div>;
  if (!data) return <p className="empty">Leggo gli endpoint del progetto…</p>;
  if (!data.django) return <p className="empty">Questa finestra è per i progetti Django: qui non c'è manage.py.</p>;
  const found = data.endpoints.filter((item) => `${item.route} ${item.view} ${item.name}`.toLowerCase().includes(filter.toLowerCase()));
  return (
    <div className="window-body">
      <div className="row"><input id="endpoint-filter" type="search" className="grow" aria-label="Filtra endpoint" placeholder="Filtra" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <button className="icon" title="Aggiorna" aria-label="Aggiorna" onClick={() => void reload()}><Icon name="refresh" /></button></div>
      <ul className="endpoints">{found.map((item, index) => (
        <li key={index}>
          <button className="route" disabled={!item.path} title={item.path ? "Apri la view" : "View esterna al progetto"} onClick={() => onOpen(item.path, item.line)}><code>{item.route}</code><small>{item.view}{item.name && `, ${item.name}`}</small></button>
          <div className="row">{(item.methods.length ? item.methods : ["GET"]).map((method) => <button key={method} className={`method ${method}`} title="Prepara la richiesta" onClick={() => onRequest(item, method)}>{method}</button>)}</div>
        </li>))}</ul>
      {!found.length && <p className="empty">Nessun endpoint</p>}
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
      <div className="row"><select id="http-method" aria-label="Metodo" value={draft.method} onChange={(e) => set({ method: e.target.value })}>{METHODS.map((m) => <option key={m}>{m}</option>)}</select>
        <input id="http-url" className="grow mono" aria-label="Indirizzo" value={draft.url} onChange={(e) => set({ url: e.target.value })} /><button className="primary" disabled={busy}>{busy ? "Invio…" : "Invia"}</button></div>
      <textarea id="http-headers" className="mono" rows={2} aria-label="Intestazioni" placeholder="Intestazioni, una per riga" value={draft.headers} onChange={(e) => set({ headers: e.target.value })} />
      {draft.method !== "GET" && <textarea id="http-body" className="mono" rows={6} aria-label="Corpo" placeholder='{"campo": "valore"}' value={draft.body} onChange={(e) => set({ body: e.target.value })} />}
    </form>
      <div className="stack">{answer ? <><p><b className={answer.status < 400 ? "ok" : "warn"}>{answer.status} {answer.reason}</b> <span className="muted">{answer.ms} ms</span></p><pre className="output">{answer.body || "Risposta vuota"}</pre>
        <details><summary>Intestazioni</summary><pre>{Object.entries(answer.headers).map(([key, value]) => `${key}: ${value}`).join("\n")}</pre></details></> : <p className="empty">La risposta compare qui. Il server del progetto deve essere avviato.</p>}</div>
    </div>
  );
}

export function ManageDialog({ taskId, onRun, onClose }: { taskId: number; onRun: (command: string) => void; onClose: () => void }) {
  const { data, error } = useResource<DjangoInfo>(`tasks/${taskId}/django/`, () => false);
  const [text, setText] = useState("");
  const word = text.trim().split(/\s+/)[0] ?? "";
  const found = data?.commands.filter((item) => item.name.includes(word)) ?? [];
  const go = (command: string) => { onRun(command); onClose(); };
  return (
    <Dialog title="Comandi manage.py" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) go(text.trim()); }}><input id="manage" className="mono" autoFocus aria-label="Comando" placeholder="migrate, makemigrations app, dbshell…" value={text} onChange={(e) => setText(e.target.value)} /></form>
      {error && <pre className="bad">{error}</pre>}
      {data && !data.django && <p>Qui non c'è manage.py.</p>}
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
        {active ? button("stop", "stop", "Ferma", true) : button("launch", "bug", "Avvia debug (Maiusc+F9)", true)}
        {button("continue", "resume", "Riprendi (F9)", halted ?? false)}{button("pause", "pause", "Pausa", view?.state === "running")}
        {button("next", "over", "Riga successiva (F8)", halted ?? false)}{button("step_in", "into", "Entra (F7)", halted ?? false)}{button("step_out", "out", "Esci (Maiusc+F8)", halted ?? false)}
        {!active && project.debug_attach && <button onClick={() => onAction("attach")}>Collega a {project.debug_attach}</button>}
        <span className="muted">{halted ? `Fermo in ${top?.file}:${top?.line}` : active ? "In esecuzione" : command && `python ${command}`}</span>
        {view?.reason && <span className="warn">{view.reason}</span>}
      </div>
      <div className="columns">
        {halted && <>
          <ul className="frames" aria-label="Stack">{view.frames.map((item) => <li key={item.id}><button aria-current={item.id === frame || undefined} onClick={() => onFrame(item.id)}>{item.name}<span className="where">{item.file}:{item.line}</span></button></li>)}</ul>
          <div className="vars"><input id="expression" className="mono" aria-label="Valuta un'espressione" placeholder="Valuta un'espressione, poi Invio" value={expression} onChange={(e) => setExpression(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void evaluate(); }} />
            {results.map((item, index) => <code key={index} className="result">{item}</code>)}
            <ul key={`${frame}-${top?.line}`}>{(variables ?? view.variables).map((item) => <VariableRow key={item.name} item={item} taskId={taskId} />)}</ul></div>
        </>}
        <pre className="console" ref={output}>{view?.output || "L'output del programma compare qui."}</pre>
      </div>
    </div>
  );
}

// --- docker --------------------------------------------------------------------------
const SERVICE_STATE: Record<string, string> = { running: "Attivo", exited: "Fermo", absent: "Non creato", created: "Creato", restarting: "Riavvio", paused: "In pausa", dead: "Errore" };

export function Docker({ task, onShell }: { task: Task; onShell: (command: string) => void }) {
  const { busy, run } = useAction();
  const { data: view, error, reload } = useResource<DockerView>(`tasks/${task.id}/docker/`, (e) => e.type === "docker" && e.task === task.id);
  const [log, setLog] = useState("");
  const output = useRef<HTMLPreElement>(null);
  useEffect(() => { if (view) setLog(view.log); }, [view]);
  useLive((event) => { if (event.type === "docker_log" && event.task === task.id) setLog((old) => (old + event.text).slice(-200_000)); });
  useEffect(() => { const box = output.current; if (box) box.scrollTop = box.scrollHeight; }, [log]);
  if (error) return <pre className="bad">{error}</pre>;
  if (!view) return <p>Leggo lo stato di Docker…</p>;
  if (!view.available) return <div className="stack"><p>{view.error}</p><div className="row"><button onClick={() => void reload()}>Riprova</button></div></div>;
  const act = (action: string, service = "") => run(async () => { setLog(""); await api(`tasks/${task.id}/docker/`, "POST", { action, service }); await reload(); });
  const link = (port: number) => <a key={port} href={`http://${location.hostname}:${port}`} target="_blank" rel="noreferrer">{location.hostname}:{port}</a>;
  return (
    <div className="stack">
      {!view.compose && !view.dockerfile && <p>Nel worktree non ci sono né un file Compose né un Dockerfile.</p>}
      {view.compose && <>
        <div className="row"><h3 className="grow">Docker Compose <span className="muted">{view.compose}</span></h3>
          <button className="primary" disabled={busy} onClick={() => act("up")}>Avvia tutto</button>
          <button disabled={busy} onClick={() => act("logs")}>Log</button>
          <button disabled={busy} onClick={() => act("down")}>Ferma tutto</button></div>
        {view.error && <pre className="bad">{view.error}</pre>}
        <ul className="rows">{view.services.map((service) => (
          <li key={service.name}>
            <b className="grow">{service.name}</b>
            <span className={`state ${service.state === "running" ? "passed" : ""}`}>{SERVICE_STATE[service.state] ?? service.state}{service.health && `, ${service.health}`}</span>
            <span className="ports">{service.ports.map(link)}</span>
            <button disabled={busy} onClick={() => act("logs", service.name)}>Log</button>
            {service.state === "running" && <><button onClick={() => onShell(`docker compose -p banco-${task.id} -f ${view.compose} exec ${service.name} sh`)}>Terminale</button><button disabled={busy} onClick={() => act("restart", service.name)}>Riavvia</button></>}
            <button disabled={busy} onClick={() => act(service.state === "running" ? "stop" : "start", service.name)}>{service.state === "running" ? "Ferma" : "Avvia"}</button>
          </li>))}</ul>
      </>}
      {view.dockerfile && <div className="row"><h3 className="grow">Dockerfile</h3>
        {view.container && <><span className="state">{SERVICE_STATE[view.container.state] ?? view.container.state}</span><span className="ports">{view.container.ports.map(link)}</span>
          {view.container.state === "running" && <button onClick={() => onShell(`docker exec -it banco-${task.id} sh`)}>Terminale</button>}
          <button disabled={busy} onClick={() => act("container_logs")}>Log</button>
          <button disabled={busy} onClick={() => act("stop_container")}>Rimuovi</button></>}
        <button className={view.compose ? "" : "primary"} disabled={busy} onClick={() => act("run")}>{view.container ? "Ricostruisci" : "Costruisci e avvia"}</button></div>}
      {(log || view.running) && <><div className="row"><h3 className="grow">Output</h3>{view.running && <button onClick={() => act("cancel")}>Interrompi</button>}</div><pre className="log" ref={output}>{log}</pre></>}
    </div>
  );
}

// --- terminal --------------------------------------------------------------------------
const bytes = (data: string) => Uint8Array.from(data, (char) => char.charCodeAt(0));

export function Terminal({ task, command, onSent }: { task: Task; command: string; onSent: () => void }) {
  const host = useRef<HTMLDivElement>(null);
  const terminal = useRef<XTerm>(null);
  const [closed, setClosed] = useState(false);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!ready || !command) return;
    // Ctrl+U clears a half-typed line before the command goes in.
    emit({ type: "terminal.input", task: task.id, data: `\u0015${command}\r` });
    onSent();
  }, [ready, command]);
  const start = () => { setClosed(false); terminal.current?.reset(); emit({ type: "terminal.open", task: task.id }); };
  useEffect(() => {
    const xterm = new XTerm({ fontFamily: '"JetBrains Mono Variable", monospace', fontSize: 13, cursorBlink: true, theme: { background: "#101114", foreground: "#eeeef0" } });
    const fit = new FitAddon();
    xterm.loadAddon(fit);
    xterm.open(host.current!);
    terminal.current = xterm;
    xterm.onData((data) => emit({ type: "terminal.input", task: task.id, data }));
    xterm.onResize(({ rows, cols }) => emit({ type: "terminal.resize", task: task.id, rows, columns: cols }));
    const observer = new ResizeObserver(() => fit.fit());
    observer.observe(host.current!);
    emit({ type: "terminal.open", task: task.id });
    xterm.focus();
    return () => { observer.disconnect(); xterm.dispose(); };
  }, [task.id]);
  useLive((event) => {
    const xterm = terminal.current;
    if (event.type === "reconnected") start();
    if (!xterm || event.task !== task.id) return;
    if (event.type === "terminal_replay") {
      xterm.reset();
      xterm.write(bytes(event.data!));
      emit({ type: "terminal.resize", task: task.id, rows: xterm.rows, columns: xterm.cols });
      setReady(true);
    } else if (event.type === "terminal") xterm.write(bytes(event.data!));
    else if (event.type === "terminal_closed") setClosed(true);
  });
  return (
    <div className="stack fill">
      {closed && <div className="row"><span>La shell è terminata.</span><button onClick={start}>Riapri</button></div>}
      <div className="shell" ref={host} />
    </div>
  );
}
