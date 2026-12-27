import { t } from "./i18n";
import { useEffect, useMemo, useState } from "react";
import { type DiffFile, type LogRow, type Repository, type Task, api, useResource } from "./api";
import { type Operation, oursOf } from "./boxes";
import { FileIcon, Icon } from "./icons";
import { Confirm, Dialog, moment, useAction, useStored } from "./ui";

export type GitAction = (action: string, values?: object, done?: string) => Promise<boolean>;
const never = () => false;
const OPERATIONS: Record<string, string> = { merge: t("Merge"), rebase: t("Rebase"), "cherry-pick": t("Cherry-pick"), revert: t("Revert") };

const agentText = (operation: string, files: string[]) => t("Resolve the conflicts of this {0} in {1}.\n\nFor each one, look at what the two branches wanted, in their history too, and keep both intents. Then run the tests.\n\nDo not run git add and do not close the operation: I will, after reading. At the end tell me, file by file, what you chose and why.", operation || "stash", files.join(", "));

type UnfinishedProps = { task: Task; /** Without a model to ask, nothing is offered to ask. */ asking: boolean; onOpen: (path: string) => void; onReview: (path: string) => void; onAct: GitAction; onAsk: (text: string) => void };

/** Shown while a merge or a rebase waits for the user. The files that are done stay in the list, to be read again before closing. */
export function Unfinished({ task, asking, onOpen, onReview, onAct, onAsk }: UnfinishedProps) {
  const { operation, conflicts } = task.repository!;
  const [met, setMet] = useStored<string[]>(`banco-conflicts-${task.id}`, []);
  const [leaving, setLeaving] = useState(false);
  const over = !operation && !conflicts.length;
  useEffect(() => { setMet((old) => over ? [] : [...new Set([...old, ...conflicts])].sort()); }, [over, conflicts.join("\n")]);
  if (over) return null;
  const name = operation ? OPERATIONS[operation] : "", left = conflicts.length;
  return (
    <div className={`notice unfinished ${left ? "waits" : ""}`}><div className="grow"><b>{operation ? t("{0} in progress", name) : t("Changes restored from the stash")}</b><span>{left ? left === 1 ? t("1 file to resolve") : t("{0} files to resolve", left) : t("All resolved.")}</span>
      <ul>{[...new Set([...met, ...conflicts])].map((path) => { const open = conflicts.includes(path); return <li key={path}><button className="link" title={open ? path : t("See the two versions and what came out of them")} onClick={() => open ? onOpen(path) : onReview(path)}>{path}</button><small className={open ? "warn" : "ok"}>{open ? t("to resolve") : t("resolved")}</small></li>; })}</ul></div>
      {left > 0 && asking && <button onClick={() => onAsk(agentText(operation, conflicts))}>{t("Resolve with the agent")}</button>}
      {operation && <><button onClick={() => setLeaving(true)}>{t("Abort {0}", operation)}…</button><button className="primary" disabled={left > 0} title={left ? t("First resolve the files in the list") : undefined} onClick={() => void onAct("continue")}>{t("Continue {0}", operation)}</button></>}
      {leaving && <Confirm title={t("Abort {0}?", operation)} text={t("The branch goes back to how it was before. What you corrected so far stays in the local history of each file.")} action={t("Abort {0}", operation)} onClose={() => setLeaving(false)} onYes={() => { setLeaving(false); void onAct("abort", {}, t("{0} aborted.", name)); }} />}
    </div>
  );
}

/** Where git writes no marks it leaves one version in the folder: a file deleted on one side only, an image. */
export function OneVersion({ doing, path, onAct, onDelete }: { doing: Operation; path: string; onAct: GitAction; onDelete: () => void }) {
  return <div className="notice waits"><span className="grow">{t("git could not put the two versions of this file together: one side deleted it, or it is not text. Here is the one it left.")}</span>
    <button onClick={() => void onAct("rollback", { paths: [path] }, t("Version chosen."))}>{t("Use the version of {0}", oursOf(doing))}</button><button onClick={onDelete}>{t("Delete the file")}</button></div>;
}

/** Refusals are told apart by the words of git, which Banco always asks for in English: ours change with the language. */
export function Branches({ task, merging, onAct, onPush, onClose }: { task: Task; merging: boolean; onAct: (action: string, values?: object) => Promise<string>; onPush: () => Promise<string>; onClose: () => void }) {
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
  const go = async (action: string, values: object = {}, label = t("One moment…"), leave = false) => {
    setBusy(label); setProblem("");
    const failure = action === "push" ? await onPush() : await onAct(action, values);
    setBusy("");
    if (failure) { setProblem(failure); if (action === "delete" && failure.includes("not fully merged")) setForce((values as { name: string }).name); return; }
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
    const leave = () => void go("switch", { name: item.name }, t("Switching branch…"), true);
    const join = () => void go("merge", { name: item.name }, t("Merge…"), true);
    // The reason the window was opened for comes first, and is the filled button and the double click.
    const merge = !current && <button className={merging ? "primary" : ""} disabled={!!busy} onClick={join}>{t("Merge into {0}", task.branch)}</button>;
    return (
      <li key={item.name} className={open ? "open" : ""}><button className="name" aria-expanded={open} onClick={() => setPicked(open ? "" : `${kind}:${item.name}`)} onDoubleClick={() => { if (!current) (merging ? join : leave)(); }}>
        <Icon name="branch" /><span>{item.name}</span>{current && <em>{t("current")}</em>}<small>{item.track.replace("ahead", t("ahead by")).replace("behind", t("behind by")).replace("gone", t("remote deleted"))}</small></button>
        {open && <div className="row">
          {merging && merge}
          {!current && <button className={merging ? "" : "primary"} disabled={!!busy} onClick={leave}>{t("Switch to this one")}</button>}
          <button disabled={!!busy} onClick={() => { setCreating(item.name); setName(""); }}>{t("New branch from here")}</button>
          {!merging && merge}
          {!current && <button disabled={!!busy} onClick={() => void go("rebase", { name: item.name }, t("Rebase…"), true)}>{t("Rebase {0} onto this", task.branch)}</button>}
          {!current && kind === "local" && <button disabled={!!busy} onClick={() => void go("delete", { name: item.name })}>{t("Delete")}</button>}</div>}</li>);
  };
  return (
    <Dialog title={merging ? t("Merge into {0}", task.branch) : t("Branch: {0}", task.branch)} onClose={onClose}>
      <div className="row">
        {state.remote && <><button disabled={!!busy} onClick={() => void go("fetch", {}, t("Fetch…"))}>{t("Fetch")}</button>
          {diverged ? <><button disabled={!!busy} onClick={() => void go("pull", { mode: "merge" }, t("Pull…"))}>{t("Pull with merge")}</button><button disabled={!!busy} onClick={() => void go("pull", { mode: "rebase" }, t("Pull…"))}>{t("Pull with rebase")}</button></>
            : <button disabled={!!busy || !state.upstream} onClick={() => void go("pull", {}, t("Pull…"))}>Pull{state.behind > 0 && ` (${state.behind})`}</button>}
          <button disabled={!!busy || !task.gate.can_push} onClick={() => void go("push", {}, t("Push…"))}>Push{state.ahead > 0 && ` (${state.ahead})`}</button></>}
        <button className={state.remote || merging ? "" : "primary"} disabled={!!busy} onClick={() => { setCreating(""); setName(""); }}>{t("New branch")}</button>
        {busy && <span className="pulse">{busy}</span>}
      </div>
      {creating !== null && <form className="row" onSubmit={(e) => { e.preventDefault(); void go("create", { name: name.trim(), base: creating }, t("Creating the branch…"), true); }}>
        <input id="new-branch" className="mono grow" autoFocus required aria-label={t("Name of the new branch")} placeholder={t("feature/name")} value={name} onChange={(e) => setName(e.target.value)} /><button className="primary" disabled={!!busy}>{creating ? t("Create from {0}", creating) : t("Create")}</button></form>}
      {(problem || error) && <pre className="bad" role="alert">{problem || error}</pre>}
      <input id="branch-filter" aria-label={t("Filter branches")} placeholder={t("Filter branches")} value={filter} onChange={(e) => setFilter(e.target.value)} />
      <ul className="folders branches">{local.map((item) => row(item, "local"))}{remote.length > 0 && <li className="head">{t("Remotes")}</li>}{remote.map((item) => row(item, "remote"))}{data && !local.length && !remote.length && <li className="empty">{t("No branches")}</li>}</ul>
      <details open={!!data?.stashes.length || /would be overwritten|commit or stash|unstaged/.test(problem)}><summary>{t("Stash: changes put aside{0}", data?.stashes.length ? ` (${data.stashes.length})` : "")}</summary>
        <form className="row" onSubmit={(e) => { e.preventDefault(); void go("stash", { name: note.trim() }).then(() => setNote("")); }}><input id="stash-note" className="grow" aria-label={t("Description")} placeholder={t("Description")} value={note} onChange={(e) => setNote(e.target.value)} /><button disabled={!!busy || !task.gate.changed}>{t("Stash the changes")}</button></form>
        <ul className="rows">{data?.stashes.map((item) => <li key={item.ref}><span className="grow">{item.text}<small className="muted"> {moment(item.date)}</small></span><button disabled={!!busy} onClick={() => void go("unstash", { name: item.ref })}>{t("Pop")}</button><button disabled={!!busy} onClick={() => setForce(item.ref)}>{t("Delete")}</button></li>)}</ul></details>
      {force && <Confirm title={force.startsWith("stash@") ? t("Delete the stash?") : t("Delete {0}?", force)} text={force.startsWith("stash@") ? t("The changes set aside will be lost.") : t("Its commits are not in the current one and will be lost, unless they are also on another branch or on the remote.")} action={t("Delete")} onClose={() => setForce("")}
        onYes={() => { const name = force; setForce(""); void go(name.startsWith("stash@") ? "drop" : "delete", { name, force: true }); }} />}
    </Dialog>
  );
}

export function DiffText({ file }: { file: DiffFile }) {
  if (file.binary) return <p className="muted">{t("Binary file")}</p>;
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
        <form onSubmit={(e) => { e.preventDefault(); setQuery(text.trim()); }}><input id="log-text" aria-label={t("Search messages")} placeholder={t("Search messages")} value={text} onChange={(e) => setText(e.target.value)} /></form>
        {path ? <button onClick={() => onPath("")} title={t("Show all commits")}>{path} <Icon name="close" /></button>
          : <select id="log-ref" aria-label={t("Branch")} value={ref} onChange={(e) => setRef(e.target.value)}><option value="">{t("Current branch")}</option><option value="*">{t("All branches")}</option></select>}
        <button className="icon" aria-label={t("Refresh")} title={t("Refresh")} disabled={busy} onClick={() => void load()}><Icon name="refresh" /></button>
      </div>
      <div className="columns">
        <ul className="log-rows">{rows?.map((item) => <li key={item.sha}><button aria-current={item.sha === sha || undefined} onClick={() => setSha(item.sha)}>
          <span className={`subject ${item.merge ? "muted" : ""}`}>{item.refs.map((name) => <em key={name}>{name}</em>)}{item.subject}</span><span className="who">{item.author}</span><time>{moment(item.date)}</time></button></li>)}
          {rows && !rows.length && <li className="empty">{t("No commits")}</li>}{more && <li><button onClick={() => void load(rows!.length)}>{t("More commits")}</button></li>}</ul>
        <div className="log-detail">{!row ? <p className="empty">{t("Select a commit to see what changes")}</p> : <>
          <pre className="message">{detail?.message ?? row.subject}</pre><p className="muted"><code>{row.sha.slice(0, 10)}</code> {row.author}, {moment(row.date)}</p>
          <div className="row"><button onClick={() => void navigator.clipboard.writeText(row.sha)}>{t("Copy hash")}</button>{task.in_place && !row.merge && <><button onClick={() => setAsking("cherry-pick")}>{t("Cherry-pick")}</button><button onClick={() => setAsking("revert")}>{t("Revert")}</button></>}</div>
          {detail?.files.map((file) => <details key={file.path} open={detail.files.length === 1 || file.path === path}><summary><FileIcon path={file.path} /> <span className={`name ${file.status}`}>{file.path}</span> <span className="count">+{file.added} −{file.removed}</span></summary>
            <button className="link" onClick={() => onOpen(file.path)}>{t("Open the file")}</button><DiffText file={file} /></details>)}</>}</div>
      </div>
      {asking && row && <Confirm title={asking === "revert" ? t("Revert this commit?") : t("Bring this commit here?")} text={t("{0}. A new commit is created on {1}.", row.subject, task.branch)} action={asking === "revert" ? t("Create the revert") : t("Cherry-pick")} onClose={() => setAsking(null)}
        onYes={() => { const action = asking; setAsking(null); void onAct(action, { name: row.sha }, t("Commit created.")); }} />}
    </div>
  );
}
