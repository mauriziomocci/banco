import { FitAddon } from "@xterm/addon-fit";
import { Terminal as XTerm } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { type DebugView, type DockerView, type Project, type SourceFile, type Task, type Variable, api, emit, useLive, useResource } from "./api";
import { Editor } from "./editor";
import { useAction } from "./ui";

// --- file tree --------------------------------------------------------------------
type Folder = { folders: Map<string, Folder>; files: string[] };

function Branch({ folder, prefix, current, onPick }: { folder: Folder; prefix: string; current: string; onPick: (path: string) => void }) {
  return (
    <ul>
      {[...folder.folders].map(([name, child]) => {
        const path = `${prefix}${name}/`;
        return (
          <li key={path}>
            <details open={current.startsWith(path) || undefined}><summary>{name}</summary>
              <Branch folder={child} prefix={path} current={current} onPick={onPick} /></details>
          </li>
        );
      })}
      {folder.files.map((name) => (
        <li key={name}><button aria-pressed={current === prefix + name} onClick={() => onPick(prefix + name)}>{name}</button></li>
      ))}
    </ul>
  );
}

function Tree({ files, current, onPick }: { files: string[]; current: string; onPick: (path: string) => void }) {
  const [filter, setFilter] = useState("");
  const root = useMemo(() => {
    const top: Folder = { folders: new Map(), files: [] };
    for (const path of files) {
      const parts = path.split("/");
      let folder = top;
      for (const part of parts.slice(0, -1)) {
        if (!folder.folders.has(part)) folder.folders.set(part, { folders: new Map(), files: [] });
        folder = folder.folders.get(part)!;
      }
      folder.files.push(parts[parts.length - 1]);
    }
    return top;
  }, [files]);
  const needle = filter.toLowerCase();
  const found = needle ? files.filter((path) => path.toLowerCase().includes(needle)).slice(0, 100) : [];
  return (
    <nav className="tree" aria-label="File">
      <input id="file-filter" type="search" placeholder="Cerca un file" aria-label="Cerca un file" value={filter} onChange={(e) => setFilter(e.target.value)} />
      {needle
        ? <ul>{found.map((path) => <li key={path}><button aria-pressed={current === path} onClick={() => onPick(path)}>{path}</button></li>)}{!found.length && <li>Nessun file</li>}</ul>
        : <Branch folder={root} prefix="" current={current} onPick={onPick} />}
    </nav>
  );
}

// --- code and debug -----------------------------------------------------------------
function VariableRow({ item, taskId }: { item: Variable; taskId: number }) {
  const { run } = useAction();
  const [children, setChildren] = useState<Variable[] | null>(null);
  const text = <><b>{item.name}</b> = {item.value}</>;
  if (!item.ref) return <li>{text}</li>;
  return (
    <li><details onToggle={(event) => {
      if (event.currentTarget.open && !children) {
        void run(async () => setChildren(await api(`tasks/${taskId}/debug/`, "POST", { action: "expand", ref: item.ref })));
      }
    }}><summary>{text}</summary>
      <ul>{children?.map((child) => <VariableRow key={child.name} item={child} taskId={taskId} />)}</ul></details></li>
  );
}

export type Place = { path: string; line: number | null };

export function Code({ task, project, dark, place, setPlace }: {
  task: Task; project: Project; dark: boolean; place: Place | null; setPlace: (place: Place) => void;
}) {
  const { busy, run } = useAction();
  const files = useResource<string[]>(`tasks/${task.id}/files/`, () => false);
  const debug = useResource<DebugView>(`tasks/${task.id}/debug/`, (e) => e.type === "debug" && e.task === task.id);
  const [source, setSource] = useState<SourceFile | null>(null);
  const [text, setText] = useState("");
  const [frame, setFrame] = useState(0);
  const [variables, setVariables] = useState<Variable[] | null>(null);
  const [expression, setExpression] = useState("");
  const [results, setResults] = useState<string[]>([]);
  const view = debug.data;
  const active = view && ["starting", "running", "stopped"].includes(view.state);
  const dirty = source !== null && text !== source.content;
  const path = place?.path ?? "";
  const { tree } = task.gate;

  const load = async (target: string) => {
    const file = await api<SourceFile>(`tasks/${task.id}/file/?path=${encodeURIComponent(target)}`);
    setSource(file);
    setText(file.content);
  };
  const open = (target: string, line: number | null = null) => {
    if (dirty && target !== path && !window.confirm("Ci sono modifiche non salvate. Le scarto?")) return;
    setPlace({ path: target, line });
  };
  useEffect(() => { void files.reload(); }, [tree]);
  useEffect(() => { if (path && !(dirty && source?.path === path)) void run(() => load(path)); }, [path, tree]);
  const top = view?.state === "stopped" ? view.frames[0] : undefined;
  useEffect(() => {
    setFrame(top?.id ?? 0);
    setVariables(null);
    const own = view?.frames.find((item) => item.path);
    if (own) setPlace({ path: own.path, line: own.line });
  }, [top?.id, top?.line]);

  const act = (body: object) => run(async () => { await api(`tasks/${task.id}/debug/`, "POST", body); await debug.reload(); });
  const save = () => dirty && run(async () => {
    const file = await api<SourceFile>(`tasks/${task.id}/file/`, "PUT", { path, content: text, expected: source!.content });
    setSource(file);
    setText(file.content);
  }, "Salvato.");
  const points = task.breakpoints[path] ?? [];
  const toggle = (line: number) => run(() => api(`tasks/${task.id}/breakpoints/`, "PUT",
    { path, lines: points.includes(line) ? points.filter((n) => n !== line) : [...points, line] }));
  const current = view?.frames.find((item) => item.id === frame);
  const evaluate = () => expression.trim() && run(async () => {
    const { result } = await api<{ result: string }>(`tasks/${task.id}/debug/`, "POST", { action: "evaluate", expression, frame });
    setResults((old) => [...old.slice(-20), `${expression}\n${result}`]);
    setExpression("");
  });
  const pickFrame = (id: number) => run(async () => {
    setVariables(await api(`tasks/${task.id}/debug/`, "POST", { action: "scope", frame: id }));
    setFrame(id);
    const target = view?.frames.find((item) => item.id === id);
    if (target?.path) setPlace({ path: target.path, line: target.line });
  });

  return (
    <div className="stack">
      <div className="row">
        {!active ? <>
          <button className="primary" disabled={busy} onClick={() => act({ action: "launch" })}>Avvia debug</button>
          {project.debug_attach && <button disabled={busy} onClick={() => act({ action: "attach" })}>Collega a {project.debug_attach}</button>}
          <span className="muted">python {project.debug_command}</span>
        </> : <>
          {view.state === "stopped" ? <>
            <button className="primary" disabled={busy} onClick={() => act({ action: "continue" })}>Continua</button>
            <button disabled={busy} onClick={() => act({ action: "next" })}>Riga successiva</button>
            <button disabled={busy} onClick={() => act({ action: "step_in" })}>Entra</button>
            <button disabled={busy} onClick={() => act({ action: "step_out" })}>Esci</button>
          </> : <button disabled={busy} onClick={() => act({ action: "pause" })}>Pausa</button>}
          <button disabled={busy} onClick={() => act({ action: "stop" })}>Ferma</button>
          <span className="muted">{view.state === "stopped" ? `Fermo in ${top?.file}, riga ${top?.line}` : "In esecuzione"}</span>
        </>}
      </div>
      {view?.reason && <p className="warn">{view.reason}</p>}
      <div className="code">
        <Tree files={files.data ?? []} current={path} onPick={open} />
        <div className="pane">
          {source && source.path === path ? <>
            <div className="row bar"><code className="grow">{path}</code>
              <button disabled={!dirty || busy || task.status === "working"} onClick={save}>{dirty ? "Salva" : "Salvato"}</button></div>
            <Editor path={path} content={source.content} dark={dark} readOnly={task.status === "working"} line={place?.line ?? null}
              points={points} stoppedAt={current?.path === path ? current.line : null} onChange={setText} onSave={save} onToggle={toggle}
              onDefinition={(line, column) => run(async () => {
                const found = await api<{ path: string; line: number }>(`tasks/${task.id}/definition/?path=${encodeURIComponent(path)}&line=${line}&column=${column}`);
                open(found.path, found.line);
              })} />
            <div className="links">
              {source.uses.length > 0 && <div><b>Usa</b>{[...new Set(source.uses.map((item) => item.path))].map((p) => <button className="link" key={p} onClick={() => open(p)}>{p}</button>)}</div>}
              {source.used_by.length > 0 && <div><b>Usato da</b>{source.used_by.map((p) => <button className="link" key={p} onClick={() => open(p)}>{p}</button>)}</div>}
            </div>
          </> : <p className="empty">Scegli un file. Clic sul margine: breakpoint. Cmd o Ctrl + clic su un nome: definizione.</p>}
        </div>
        {view?.state === "stopped" && (
          <aside className="inspect">
            <h3>Variabili</h3>
            <ul className="vars" key={`${frame}-${top?.line}`}>{(variables ?? view.variables).map((item) => <VariableRow key={item.name} item={item} taskId={task.id} />)}</ul>
            <h3>Stack</h3>
            <ul>{view.frames.map((item) => <li key={item.id}><button aria-pressed={item.id === frame} onClick={() => pickFrame(item.id)}>{item.name}<small>{item.path || item.file}:{item.line}</small></button></li>)}</ul>
            <h3>Valuta</h3>
            {results.map((item, index) => <pre key={index}>{item}</pre>)}
            <input id="expression" aria-label="Espressione" placeholder="Espressione Python, poi Invio" value={expression}
              onChange={(e) => setExpression(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void evaluate(); }} />
          </aside>
        )}
      </div>
      {view?.output && <details open={view.state === "ended"}><summary>Output del programma</summary><pre>{view.output}</pre></details>}
    </div>
  );
}

// --- docker --------------------------------------------------------------------------
const SERVICE_STATE: Record<string, string> = { running: "Attivo", exited: "Fermo", absent: "Non creato", created: "Creato", restarting: "Riavvio", paused: "In pausa", dead: "Errore" };

export function Docker({ task }: { task: Task }) {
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
            <button disabled={busy} onClick={() => act(service.state === "running" ? "stop" : "start", service.name)}>{service.state === "running" ? "Ferma" : "Avvia"}</button>
          </li>))}</ul>
      </>}
      {view.dockerfile && <div className="row"><h3 className="grow">Dockerfile</h3>
        {view.container && <><span className="state">{SERVICE_STATE[view.container.state] ?? view.container.state}</span><span className="ports">{view.container.ports.map(link)}</span>
          <button disabled={busy} onClick={() => act("container_logs")}>Log</button>
          <button disabled={busy} onClick={() => act("stop_container")}>Rimuovi</button></>}
        <button className={view.compose ? "" : "primary"} disabled={busy} onClick={() => act("run")}>{view.container ? "Ricostruisci" : "Costruisci e avvia"}</button></div>}
      {(log || view.running) && <><div className="row"><h3 className="grow">Output</h3>{view.running && <button onClick={() => act("cancel")}>Interrompi</button>}</div><pre className="log" ref={output}>{log}</pre></>}
    </div>
  );
}

// --- terminal --------------------------------------------------------------------------
const bytes = (data: string) => Uint8Array.from(data, (char) => char.charCodeAt(0));

export function Terminal({ task }: { task: Task }) {
  const host = useRef<HTMLDivElement>(null);
  const terminal = useRef<XTerm>(null);
  const [closed, setClosed] = useState(false);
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
