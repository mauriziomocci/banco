import { useEffect, useMemo, useState } from "react";
import { type DiffFile, type LogRow, type Repository, type Task, api, useResource } from "./api";
import { FileIcon, Icon } from "./icons";
import { Confirm, Dialog, moment, useAction } from "./ui";

export type GitAction = (action: string, values?: object, done?: string) => Promise<boolean>;
const never = () => false;
const OPERATIONS: Record<string, string> = { merge: "Merge", rebase: "Rebase", "cherry-pick": "Cherry-pick", revert: "Revert" };

/** Shown while a merge or a rebase waits for the user. */
export function Unfinished({ task, onOpen, onAct, onAsk }: { task: Task; onOpen: (path: string) => void; onAct: GitAction; onAsk: (text: string) => void }) {
  const { operation, conflicts } = task.repository!;
  if (!operation && !conflicts.length) return null;
  return (
    <div className="notice bad unfinished"><span className="grow">{operation ? `${OPERATIONS[operation]} in corso` : "Modifiche riprese dallo stash"}{conflicts.length ? `, conflitti in: ` : ". Tutto risolto."}
      {conflicts.map((path) => <button key={path} className="link" onClick={() => onOpen(path)}>{path}</button>)}</span>
      {conflicts.length > 0 && <button onClick={() => onAsk(`Risolvi i conflitti di questo ${operation || "stash"} in ${conflicts.join(", ")}. Tieni l'intenzione di entrambe le versioni, togli i marcatori ed esegui i test. Spiegami le scelte fatte.`)}>Chiedi all'agente</button>}
      {operation && <><button onClick={() => void onAct("abort", {}, `${OPERATIONS[operation]} annullato.`)}>Annulla {operation}</button><button className="primary" onClick={() => void onAct("continue")}>Continua</button></>}
    </div>
  );
}

export function Branches({ task, onAct, onPush, onClose }: { task: Task; onAct: (action: string, values?: object) => Promise<string>; onPush: () => Promise<string>; onClose: () => void }) {
  const { data, error, reload } = useResource<Repository>(`tasks/${task.id}/git/`, never);
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState("");
  const [creating, setCreating] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState("");
  const [problem, setProblem] = useState("");
  const [force, setForce] = useState("");
  const [note, setNote] = useState("");
  const state = task.repository!;
  const go = async (action: string, values: object = {}, label = "Un momento…", leave = false) => {
    setBusy(label); setProblem("");
    const failure = action === "push" ? await onPush() : await onAct(action, values);
    setBusy("");
    if (failure) { setProblem(failure); if (action === "delete" && failure.includes("non sono in quello")) setForce((values as { name: string }).name); return; }
    if (leave) onClose(); else await reload();
  };
  const match = (item: { name: string }) => item.name.toLowerCase().includes(filter.trim().toLowerCase());
  const tracked = new Set(data?.local.map((item) => item.upstream));
  const local = data?.local.filter(match) ?? [];
  const remote = data?.remote.filter((item) => match(item) && !tracked.has(item.name)) ?? [];
  const diverged = state.ahead > 0 && state.behind > 0;
  const row = (item: Repository["local"][number], kind: "local" | "remote") => {
    const current = kind === "local" && item.name === task.branch;
    const open = picked === `${kind}:${item.name}`;
    const leave = () => void go("switch", { name: item.name }, "Cambio branch…", true);
    return (
      <li key={item.name} className={open ? "open" : ""}><button className="name" aria-expanded={open} onClick={() => setPicked(open ? "" : `${kind}:${item.name}`)} onDoubleClick={() => { if (!current) leave(); }}>
        <Icon name="branch" /><span>{item.name}</span>{current && <em>attuale</em>}<small>{item.track.replace("ahead", "avanti di").replace("behind", "indietro di").replace("gone", "remoto eliminato")}</small></button>
        {open && <div className="row">
          {!current && <button className="primary" disabled={!!busy} onClick={leave}>Passa a questo</button>}
          <button disabled={!!busy} onClick={() => { setCreating(item.name); setName(""); }}>Nuovo branch da qui</button>
          {!current && <><button disabled={!!busy} onClick={() => void go("merge", { name: item.name }, "Merge…", true)}>Unisci in {task.branch}</button>
            <button disabled={!!busy} onClick={() => void go("rebase", { name: item.name }, "Rebase…", true)}>Rebase di {task.branch} su questo</button></>}
          {!current && kind === "local" && <button disabled={!!busy} onClick={() => void go("delete", { name: item.name })}>Elimina</button>}</div>}</li>);
  };
  return (
    <Dialog title={`Branch: ${task.branch}`} onClose={onClose}>
      <div className="row">
        {state.remote && <><button disabled={!!busy} onClick={() => void go("fetch", {}, "Fetch…")}>Fetch</button>
          {diverged ? <><button disabled={!!busy} onClick={() => void go("pull", { mode: "merge" }, "Pull…")}>Pull con merge</button><button disabled={!!busy} onClick={() => void go("pull", { mode: "rebase" }, "Pull…")}>Pull con rebase</button></>
            : <button disabled={!!busy || !state.upstream} onClick={() => void go("pull", {}, "Pull…")}>Pull{state.behind > 0 && ` (${state.behind})`}</button>}
          <button disabled={!!busy || !task.gate.can_push} onClick={() => void go("push", {}, "Push…")}>Push{state.ahead > 0 && ` (${state.ahead})`}</button></>}
        <button className={state.remote ? "" : "primary"} disabled={!!busy} onClick={() => { setCreating(""); setName(""); }}>Nuovo branch</button>
        {busy && <span className="pulse">{busy}</span>}
      </div>
      {creating !== null && <form className="row" onSubmit={(e) => { e.preventDefault(); void go("create", { name: name.trim(), base: creating }, "Creo il branch…", true); }}>
        <input id="new-branch" className="mono grow" autoFocus required aria-label="Nome del nuovo branch" placeholder="feature/nome" value={name} onChange={(e) => setName(e.target.value)} /><button className="primary" disabled={!!busy}>Crea{creating ? ` da ${creating}` : ""}</button></form>}
      {(problem || error) && <pre className="bad" role="alert">{problem || error}</pre>}
      <input id="branch-filter" aria-label="Filtra i branch" placeholder="Filtra i branch" value={filter} onChange={(e) => setFilter(e.target.value)} />
      <ul className="folders branches">{local.map((item) => row(item, "local"))}{remote.length > 0 && <li className="head">Remoti</li>}{remote.map((item) => row(item, "remote"))}{data && !local.length && !remote.length && <li className="empty">Nessun branch</li>}</ul>
      <details open={!!data?.stashes.length || problem.includes("non committate")}><summary>Stash: modifiche messe da parte{data?.stashes.length ? ` (${data.stashes.length})` : ""}</summary>
        <form className="row" onSubmit={(e) => { e.preventDefault(); void go("stash", { name: note.trim() }).then(() => setNote("")); }}><input id="stash-note" className="grow" aria-label="Descrizione" placeholder="Descrizione" value={note} onChange={(e) => setNote(e.target.value)} /><button disabled={!!busy || !task.gate.changed}>Metti da parte le modifiche</button></form>
        <ul className="rows">{data?.stashes.map((item) => <li key={item.ref}><span className="grow">{item.text}<small className="muted"> {moment(item.date)}</small></span><button disabled={!!busy} onClick={() => void go("unstash", { name: item.ref })}>Riprendi</button><button disabled={!!busy} onClick={() => setForce(item.ref)}>Elimina</button></li>)}</ul></details>
      {force && <Confirm title={force.startsWith("stash@") ? "Eliminare lo stash?" : `Eliminare ${force}?`} text={force.startsWith("stash@") ? "Le modifiche messe da parte si perdono." : "I suoi commit non sono in quello attuale e si perdono, se non sono anche su un altro branch o sul remoto."} action="Elimina" onClose={() => setForce("")}
        onYes={() => { const name = force; setForce(""); void go(name.startsWith("stash@") ? "drop" : "delete", { name, force: true }); }} />}
    </Dialog>
  );
}

export function DiffText({ file }: { file: DiffFile }) {
  if (file.binary) return <p className="muted">File binario</p>;
  return <pre className="history-diff">{file.lines.map((line, index) => <span key={index} className={line.kind}>{line.kind === "hunk" ? `⋯ ${line.text}` : `${{ add: "+", del: "-", ctx: " " }[line.kind]}${line.text}`}{"\n"}</span>)}{file.truncated && "…"}</pre>;
}

export function History({ task, path, chosen, onTaken, onPath, onOpen, onAct }: { task: Task; path: string; chosen: LogRow | null; onTaken: () => void; onPath: (path: string) => void; onOpen: (path: string) => void; onAct: GitAction }) {
  const { busy, run } = useAction();
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [ref, setRef] = useState("");
  const [rows, setRows] = useState<LogRow[] | null>(null);
  const [more, setMore] = useState(false);
  const [sha, setSha] = useState("");
  // Opened from a line of code: it is shown once, and may be older than the rows read so far.
  const [opened, setOpened] = useState<LogRow | null>(null);
  useEffect(() => { if (chosen) { setOpened(chosen); setSha(chosen.sha); onTaken(); } }, [chosen]);
  const [detail, setDetail] = useState<{ message: string; files: DiffFile[] } | null>(null);
  const [asking, setAsking] = useState<"cherry-pick" | "revert" | null>(null);
  const url = (skip: number) => `tasks/${task.id}/log/?${new URLSearchParams({ text: query, ref: path ? "" : ref, path, skip: String(skip) })}`;
  const load = (skip = 0) => run(async () => {
    const found = await api<LogRow[]>(url(skip));
    setMore(found.length === 100);
    setRows((old) => skip ? [...(old ?? []), ...found] : found);
  });
  useEffect(() => { void load(); }, [query, ref, path, task.base_commit, task.commit_sha, task.branch]);
  useEffect(() => {
    setDetail(null);
    let current = true;
    if (sha) void api<{ message: string; files: DiffFile[] }>(`tasks/${task.id}/log/${sha}/`).then((found) => { if (current) setDetail(found); });
    return () => { current = false; };
  }, [sha]);
  const row = useMemo(() => rows?.find((item) => item.sha === sha) ?? (opened?.sha === sha ? opened : undefined), [rows, sha, opened]);
  return (
    <div className="fill history">
      <div className="window-tools">
        <form onSubmit={(e) => { e.preventDefault(); setQuery(text.trim()); }}><input id="log-text" aria-label="Cerca nei messaggi" placeholder="Cerca nei messaggi" value={text} onChange={(e) => setText(e.target.value)} /></form>
        {path ? <button onClick={() => onPath("")} title="Mostra tutti i commit">{path} <Icon name="close" /></button>
          : <select id="log-ref" aria-label="Branch" value={ref} onChange={(e) => setRef(e.target.value)}><option value="">Branch attuale</option><option value="*">Tutti i branch</option></select>}
        <button className="icon" aria-label="Aggiorna" title="Aggiorna" disabled={busy} onClick={() => void load()}><Icon name="refresh" /></button>
      </div>
      <div className="columns">
        <ul className="log-rows">{rows?.map((item) => <li key={item.sha}><button aria-current={item.sha === sha || undefined} onClick={() => setSha(item.sha)}>
          <span className={`subject ${item.merge ? "muted" : ""}`}>{item.refs.map((name) => <em key={name}>{name}</em>)}{item.subject}</span><span className="who">{item.author}</span><time>{moment(item.date)}</time></button></li>)}
          {rows && !rows.length && <li className="empty">Nessun commit</li>}{more && <li><button onClick={() => void load(rows!.length)}>Altri commit</button></li>}</ul>
        <div className="log-detail">{!row ? <p className="empty">Scegli un commit per vedere cosa cambia</p> : <>
          <pre className="message">{detail?.message ?? row.subject}</pre><p className="muted"><code>{row.sha.slice(0, 10)}</code> {row.author}, {moment(row.date)}</p>
          <div className="row"><button onClick={() => void navigator.clipboard.writeText(row.sha)}>Copia hash</button>{task.in_place && !row.merge && <><button onClick={() => setAsking("cherry-pick")}>Cherry-pick</button><button onClick={() => setAsking("revert")}>Revert</button></>}</div>
          {detail?.files.map((file) => <details key={file.path} open={detail.files.length === 1 || file.path === path}><summary><FileIcon path={file.path} /> <span className={`name ${file.status}`}>{file.path}</span> <span className="count">+{file.added} −{file.removed}</span></summary>
            <button className="link" onClick={() => onOpen(file.path)}>Apri il file</button><DiffText file={file} /></details>)}</>}</div>
      </div>
      {asking && row && <Confirm title={asking === "revert" ? "Annullare questo commit?" : "Portare qui questo commit?"} text={`${row.subject}. Si crea un nuovo commit su ${task.branch}.`} action={asking === "revert" ? "Crea il revert" : "Cherry-pick"} onClose={() => setAsking(null)}
        onYes={() => { const action = asking; setAsking(null); void onAct(action, { name: row.sha }, "Commit creato."); }} />}
    </div>
  );
}
