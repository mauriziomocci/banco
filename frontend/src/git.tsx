import { t } from "./i18n";
import { type CSSProperties, memo, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { type DiffFile, type LogRow, type Task, api } from "./api";
import { type Operation, oursOf } from "./boxes";
import { DiffText } from "./changes";
import { FileIcon, Icon } from "./icons";
import { type Action, BranchColumn, BranchPick, type Found, Nothing, OPERATIONS, type Outcome, Refusal, arrows, itemsOf, toResolve, useShown, useTurn } from "./branches";
import { ContextMenu } from "./menubar";
import { type Cell, graphOf } from "./graph";
import { Confirm, Letter, moment, useCopy, useNarrow, useStored } from "./ui";

export type GitAction = (action: string, values?: object, done?: string) => Promise<boolean>;

const agentText = (files: string[]) => t("Resolve the conflicts in {0}.\n\nFor each one, look at what the two branches wanted, in their history too, and keep both intents. Then run the tests.\n\nDo not run git add and do not close the operation: I will, after reading. At the end tell me, file by file, what you chose and why.", files.join(", "));

type UnfinishedProps = { task: Task; /** A command is under way: another one would be dropped. */ busy: boolean; /** Without a model to ask, nothing is offered to ask. */ asking: boolean; onOpen: (path: string) => void; onReview: (path: string) => void; onAct: GitAction; onAsk: (text: string) => void };

/** Shown while a merge or a rebase waits for the user. The files that are done stay in the list, to be read again before closing. */
export function Unfinished({ task, busy, asking, onOpen, onReview, onAct, onAsk }: UnfinishedProps) {
  const { operation, conflicts } = task.repository!;
  const [met, setMet] = useStored<string[]>(`banco-conflicts-${task.id}`, []);
  const [leaving, setLeaving] = useState(false);
  const over = !operation && !conflicts.length;
  useEffect(() => { setMet((old) => over ? [] : [...new Set([...old, ...conflicts])].sort()); }, [over, conflicts.join("\n")]);
  if (over) return null;
  const name = operation ? OPERATIONS[operation] : "", left = conflicts.length, title = operation ? t("{0} in progress", name) : t("Files in conflict");
  return (
    <section aria-label={title} className={`notice unfinished ${left ? "waits" : ""}`}><div className="grow"><b>{title}</b><span>{left ? `${toResolve(left)}.` : t("All resolved.")} {left ? asking ? t("Choose in the code, write it by hand or ask the agent.") : t("Choose in the code or write it by hand.") : operation === "rebase" ? t("Continuing applies the remaining commits. Nothing is sent.") : operation && t("Continuing creates the commit on {0}. Nothing is sent.", task.branch)}</span>
      <ul>{[...new Set([...met, ...conflicts])].map((path) => { const open = conflicts.includes(path); return <li key={path}><button className="link" title={open ? path : t("See the two versions and what came out of them")} onClick={() => open ? onOpen(path) : onReview(path)}>{path}</button><small className={open ? "warn" : "ok"}>{open ? t("to resolve") : t("resolved")}</small></li>; })}</ul></div>
      {left > 0 && asking && <button onClick={() => onAsk(agentText(conflicts))}>{t("Resolve with the agent")}</button>}
      {operation && <><button disabled={busy} onClick={() => setLeaving(true)}>{t("Abort {0}", operation)}…</button><button className="primary" disabled={busy || left > 0} title={left ? t("First resolve the files in the list") : undefined} onClick={() => void onAct("continue")}>{t("Continue {0}", operation)}</button></>}
      {leaving && <Confirm title={t("Abort {0}?", operation)} text={t("The branch goes back to how it was before. What you corrected so far stays in the local history of each file.")} action={t("Abort {0}", operation)} onClose={() => setLeaving(false)} onYes={() => { setLeaving(false); void onAct("abort", {}, t("{0} aborted.", name)); }} />}
    </section>
  );
}

/** Where git writes no marks it leaves one version in the folder: a file deleted on one side only, a file that is not text. */
export function OneVersion({ doing, path, text, busy, onAct, onDelete }: { doing: Operation; path: string; text: boolean; busy: boolean; onAct: GitAction; onDelete: () => void }) {
  const quoted = `'${path.replaceAll("'", "'\\''")}'`;
  return <div className="notice waits"><span className="grow">{text ? t("git left only one of the two versions of this file: choose which one to keep.") : t("The conflict of this file cannot be resolved here: choose one version.")}{" "}
    {t("To take the version of the other branch, if it has one, run in the terminal:")} <code>{`git checkout --theirs -- ${quoted} && git add -- ${quoted}`}</code></span>
    <button disabled={busy} onClick={() => void onAct("rollback", { paths: [path] }, t("Version chosen."))}>{t("Use the version of {0}", oursOf(doing))}</button><button onClick={onDelete}>{t("Delete the file")}</button></div>;
}

type HistoryProps = {
  task: Task; path: string; chosen: LogRow | null; /** As large as the page, with the branches next to it. */ tall: boolean; onTaken: () => void; onPath: (path: string) => void; onOpen: (path: string) => void; onAct: GitAction;
  onBranch: (action: string, values?: object) => Promise<Outcome>; onPush: () => Promise<Outcome>; onNew: (from: string) => void; onStash: () => void;
  /** The files not committed yet, whether they cannot be read, and the window where they are. */ changed: number; unread: boolean; onCommit: () => void;
};

/** The commits that answer a question, a hundred at a time. */
function useLog(task: Task, { query, ref, path }: { query: string; ref: string; path: string }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [rows, setRows] = useState<LogRow[] | null>(null);
  const [more, setMore] = useState(false);
  /** Whose the rows are. With a search, or the commits of one file, the parents are not all there: there is no line to draw. */
  const [whose, setWhose] = useState<string | null>(null);
  const about = JSON.stringify([query, ref, path]), page = (skip: number) => api<LogRow[]>(`tasks/${task.id}/log/?${new URLSearchParams({ text: query, ref: path ? "" : ref, path, skip: String(skip) })}`);
  // How many rows were asked, and of which history: another one starts from its first hundred.
  const asked = useRef({ about, count: 100 });
  // The last question wins: whoever clicks two branches in a row reads the second one.
  const question = useRef(0), turn = useTurn();
  const read = async (ask: () => Promise<[LogRow[], boolean]>) => {
    const mine = ++question.current;
    setBusy(true); setProblem("");
    try {
      const [found, others] = await ask();
      if (mine !== question.current) return;
      setRows(found); setMore(others); setWhose(query || path ? null : ref);
    } catch (reason) { if (mine === question.current) setProblem((reason as Error).message); }
    if (mine === question.current) setBusy(false);
  };
  const whole = async (): Promise<[LogRow[], boolean]> => {
    const found = await Promise.all(Array.from({ length: Math.ceil(asked.current.count / 100) }, (_, n) => page(n * 100)));
    return [found.flat(), found.at(-1)!.length === 100];
  };
  /** A page more starts from the last row shown. If another commit is there now, the terminal has moved the history: it is read again whole. */
  const next = async (shown: LogRow[]): Promise<[LogRow[], boolean]> => {
    const [same, ...older] = await page(shown.length - 1);
    return same?.sha === shown.at(-1)!.sha ? [[...shown, ...older], older.length === 99] : whole();
  };
  const load = () => read(whole);
  const older = () => { asked.current.count += 100; void read(() => busy ? whole() : next(rows!)); };
  useEffect(() => { if (asked.current.about !== about) asked.current = { about, count: 100 }; void load(); }, [about, task.base_commit, task.commit_sha, task.pushed_sha, task.branch, turn]);
  return { rows, whose, more, busy, problem, load, older };
}

/** What can be done with a commit: one menu, from its row or from its detail. */
function useCommit(task: Task, { local, remote, switchTo, why }: Found, onNew: (from: string) => void, onAct: GitAction) {
  const [asking, setAsking] = useState<{ action: "cherry-pick" | "revert"; row: LogRow } | null>(null);
  const copy = useCopy();
  const actionsOf = (row: LogRow): Action[] => {
    const hash = { label: t("Copy hash"), run: () => void copy(row.sha) };
    if (!task.in_place) return [hash];
    // Only where one can go. Why one cannot is in the menu of that branch: five remotes would fill this one with reasons.
    const names = [...local, ...remote].map((item) => item.name).filter((name) => name !== task.branch && row.refs.includes(name) && !why("switch", name));
    return [hash, { label: t("New branch from here"), run: () => onNew(row.sha.slice(0, 10)) },
      ...names.map((name) => ({ label: t("Switch to {0}", name), run: () => void switchTo(name) })),
      ...row.merge ? [] : [{ label: t("Cherry-pick"), run: () => setAsking({ action: "cherry-pick", row }) }, { label: t("Revert"), why: why("revert"), run: () => setAsking({ action: "revert", row }) }]];
  };
  const reverts = asking?.action === "revert";
  const question = asking && <Confirm title={reverts ? t("Revert this commit?") : t("Bring this commit here?")} text={t("{0}. A new commit is created on {1}.", asking.row.subject, task.branch)} action={reverts ? t("Create the revert") : t("Cherry-pick")} look="primary" onClose={() => setAsking(null)}
    onYes={() => { setAsking(null); void onAct(asking.action, { name: asking.row.sha }, t("Commit created.")); }} />;
  return { actionsOf, question };
}

/** One stop of Tab for the list: the commit that is open, or the last one where the keyboard was. Going back to the list goes back there. */
function useStop(rows: LogRow[] | null, row: LogRow | null, /** The row of what is not committed is above them: its place has no hash. */ above: boolean, close: () => void) {
  const [last, setLast] = useState(""), list = useRef<HTMLUListElement>(null);
  const at = row?.sha ?? last, stop = rows?.some((item) => item.sha === at) ? at : above ? "" : rows?.[0]?.sha;
  const back = () => {
    flushSync(() => { setLast(at); close(); });
    list.current?.querySelector<HTMLElement>('[data-row][tabindex="0"]')?.focus();
  };
  return { list, stop, setLast, back };
}

export function History({ task, path, chosen, tall, onTaken, onPath, onOpen, onAct, onBranch, onPush, onNew, onStash, changed, unread, onCommit }: HistoryProps) {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [ref, setRef] = useState(task.in_place ? "*" : "");
  const search = (words: string) => { setText(words); if (!words.trim()) setQuery(""); };
  const { rows, whose, more, busy, problem, load, older } = useLog(task, { query, ref, path });
  // It may be older than the rows read so far, when it comes from a line of code or the history was read again.
  const [row, setRow] = useState<LogRow | null>(null);
  useEffect(() => { if (chosen) { setRow(chosen); onTaken(); } }, [chosen]);
  const unsaved = !!rows && (changed > 0 || unread) && !query && !path && ["", "*", task.branch].includes(ref);
  const { list, stop, setLast, back } = useStop(rows, row, unsaved, () => setRow(null));
  // The branches have a column where there is room for one, and a menu elsewhere.
  const narrow = useNarrow(), columns = !narrow && tall && task.in_place;
  const view = { task, picked: path ? "" : ref, onPick: (name: string) => { onPath(""); setRow(null); setRef(name); } };
  const branches = useShown({ ...view, next: columns ? '.branch-column [data-row][tabindex="0"]' : "#log-ref", onAct: onBranch, onPush, onNew });
  const { actionsOf, question } = useCommit(task, branches, onNew, onAct);
  // It opens when the branches are read, and then it stays as it is: a command that comes later would move the others under the mouse.
  const [menu, setMenu] = useState<{ x: number; y: number; row: LogRow } | null>(null), read = !task.in_place || !!branches.data || !!branches.error;
  const items = useMemo(() => menu && read ? itemsOf(actionsOf(menu.row)) : null, [menu, read]);
  const none = query && rows && !rows.length ? t("No commits with “{0}”", query) : "";
  const { graph, lanes } = useGraph(rows, whose, task.branch);
  const show = (row: LogRow) => (x: number, y: number) => setMenu({ x, y, row });
  return (
    <div className={`fill history ${tall ? "tall" : ""} ${row ? "reading" : ""}`}>
      <div className="window-tools">
        <form onSubmit={(e) => { e.preventDefault(); setQuery(text.trim()); }}><input id="log-text" aria-label={t("Search messages or hash")} placeholder={t("Search messages or hash")} value={text} onChange={(e) => search(e.target.value)} /></form>
        {path ? <button onClick={() => onPath("")} title={t("Show all commits")}>{path} <Icon name="close" /></button>
          : !task.in_place ? <select id="log-ref" aria-label={t("Branch")} value={ref} onChange={(e) => view.onPick(e.target.value)}><option value="">{t("This task")}</option><option value="*">{t("All branches")}</option></select>
          : !columns && <BranchPick {...view} branches={branches} onNew={onNew} />}
        <button className="icon" aria-label={t("Refresh")} title={t("Refresh")} disabled={busy} onClick={() => void load()}><Icon name="refresh" /></button>
      </div>
      {problem && <Failure text={problem} onRetry={() => void load()} />}{branches.error && <Refusal text={branches.error} onStash={onStash} />}
      <Nothing words={none} />
      <div className="columns" onKeyDown={(event) => { if (event.key === "Escape" && row && !(event.target as Element).closest(".branch-column")) back(); }}>
        {columns && <BranchColumn {...view} branches={branches} onNew={onNew} onStash={onStash} />}
        <ul ref={list} className="log-rows" style={{ "--lanes": lanes } as CSSProperties} aria-label={t("Commits")} onKeyDown={(event) => arrows(event, !narrow)}>{unsaved && <li className="mine"><button data-door tabIndex={stop === "" ? 0 : -1} onFocus={() => setLast("")} onClick={onCommit}><Icon name="commit" /><span className="subject"><span>{unread ? t("Uncommitted changes: they cannot be read") : t("Uncommitted changes ({0})", changed)}</span></span></button></li>}
          {rows?.map((item, at) => <li key={item.sha} onContextMenu={(event) => { event.preventDefault(); if (!narrow) setRow(item); if (!branches.busy) show(item)(event.clientX, event.clientY); }}><button data-row tabIndex={item.sha === stop ? 0 : -1} onFocus={() => setLast(item.sha)} aria-current={item.sha === row?.sha || undefined} onClick={() => setRow(item)}>
          {graph && <Lines cell={graph[at]} />}<span className={`subject ${item.merge ? "muted" : ""}`}><Refs names={item.refs} />{item.merge && <span className="said">{t("Merge commit")}</span>}<span>{item.subject}</span></span><span className="who">{item.author}</span><time>{moment(item.date)}</time></button></li>)}
          {!rows && !problem && <li className="empty"><span role="status">{t("Reading the history…")}</span></li>}{rows && !rows.length && <li className="empty">{none ? <>{none} <button onClick={() => { search(""); document.getElementById("log-text")?.focus(); }}>{t("Clear the search")}</button></> : t("No commits")}</li>}{more && <li><button data-door tabIndex={-1} onClick={(event) => { (event.currentTarget.parentElement!.previousElementSibling!.firstElementChild as HTMLElement).focus(); older(); }}>{t("More commits")}</button></li>}</ul>
        {row ? <Commit key={row.sha} task={task} row={row} path={path} busy={!!branches.busy} onActions={show(row)} onBack={narrow || !tall ? back : undefined} onOpen={onOpen} /> : tall && <div className="log-detail">{rows && rows.length > 0 && <p className="empty">{t("Select a commit to see what changes")}</p>}</div>}
      </div>
      {menu && items && <ContextMenu at={menu} items={items} onClose={() => setMenu(null)} />}{question}{branches.asks}
    </div>
  );
}

/** How many lines there is room for. How far one is from the next is said in the style, by the width of the list. The others are not drawn, because in one place they would join commits that have nothing to do with each other: of those a dot is left, after the last line. */
const LANES = 12;

/** The lines of the rows, and how many places they take after the first. `whose` is null where some parents are missing: a line would say what is not true. */
function useGraph(rows: LogRow[] | null, whose: string | null, branch: string) {
  return useMemo(() => {
    const graph = rows && whose !== null ? graphOf(rows, whose === "*" ? branch : "") : null;
    const widest = graph?.reduce((most, { lane, lines }) => Math.max(most, lane, ...lines.map((line) => line.to)), 0) ?? 0;
    return { graph, lanes: Math.min(LANES, widest) };
  }, [rows, whose, branch]);
}

/** The piece of the graph of one row, as high as the row: it is drawn from the middle, and what is longer than the row is cut. A full dot is a commit that is in the branch one is on, or in the one chosen. */
const Lines = memo(function Lines({ cell }: { cell: Cell }) {
  const x = (lane: number) => Math.min(lane, LANES);
  const path = ({ from, to, part }: Cell["lines"][number]) => `M${x(from)} ${part === "bottom" ? 0 : -99}`
    + (part === "top" ? (from === to ? "V0" : `V-13C${x(from)} -6 ${x(to)} -7 ${x(to)} 0`) : from === to ? "V99" : `V0C${x(from)} 7 ${x(to)} 6 ${x(to)} 13V99`);
  // The line of the branch is drawn last, over the others.
  const lines = cell.lines.filter((line) => Math.max(line.from, line.to) < LANES).sort((a, b) => +a.mine - +b.mine);
  return <svg className="lines" aria-hidden="true"><svg y="50%" overflow="visible">{lines.map((line, at) => <path key={at} className={line.mine ? "mine" : ""} d={path(line)} />)}<circle className={cell.mine ? "mine" : ""} style={{ "--at": x(cell.lane) } as CSSProperties} r="3.5" /></svg></svg>;
});

/** One branch for each row, and its tags: the title of the commit is what is read. The rest is counted, for a commit with a dozen of names, and `all` of them are in the commit once it is open. */
function Refs({ names, all }: { names: string[]; all?: boolean }) {
  // Where the remote points is not a branch.
  const real = names.filter((name) => !name.endsWith("/HEAD")), tags = real.filter((name) => name.startsWith("tag: ")).map((name) => name.slice(5));
  const [branch, ...others] = real.filter((name) => !name.startsWith("tag: ")), called = (name: string) => t("tag {0}", name);
  const tag = (name: string) => <em key={name} className="tag"><Icon name="tag" /><span className="said">{called(name)}</span><span aria-hidden="true">{name}</span></em>;
  if (all) return real.length > 0 && <p className="refs">{[branch, ...others].filter(Boolean).map((name) => <em key={name}>{name}</em>)}{tags.map(tag)}</p>;
  const left = [...others, ...tags.slice(2).map(called)];
  return real.length > 0 && <span className="refs" title={[branch, ...tags.map(called), ...others].filter(Boolean).join(", ")}>{branch && <em>{branch}</em>}
    {tags.slice(0, 2).map(tag)}
    {left.length > 0 && <><em aria-hidden="true">+{left.length}</em><span className="said">{left.join(", ")}</span></>}</span>;
}

export const Failure = ({ text, onRetry }: { text: string; onRetry: () => void }) =>
  <div className="notice bad" role="alert"><span className="grow">{text}</span><button onClick={onRetry}>{t("Try again")}</button></div>;

/** One commit: what it says, its files, and the changes of one file at a time. */
function Commit({ task, row, path, busy, onActions, onBack, onOpen }: { task: Task; row: LogRow; path: string; busy: boolean; onActions: (x: number, y: number) => void; /** Where the list has less room with a commit open, or none. */ onBack?: () => void; onOpen: (path: string) => void }) {
  const [detail, setDetail] = useState<{ message: string; files: DiffFile[] } | null>(null);
  const [problem, setProblem] = useState("");
  const [picked, setPicked] = useState(path);
  const place = useRef<HTMLDivElement>(null), narrow = useNarrow();
  const load = async () => {
    setProblem("");
    try { setDetail(await api(`tasks/${task.id}/log/${row.sha}/`)); } catch (reason) { setProblem((reason as Error).message); }
  };
  // On a narrow page it takes the place of the list, and the keyboard comes with it.
  useEffect(() => { void load(); if (narrow) place.current?.focus(); }, []);
  const file = detail?.files.find((item) => item.path === picked) ?? detail?.files[0];
  const [subject, ...body] = (detail?.message ?? row.subject).trim().split("\n");
  return (
    <div ref={place} className="log-detail" tabIndex={-1}><div className="about">
      {onBack && <button className="text back-to" onClick={onBack}>{t("Back to the history")}</button>}
      <h3>{subject}</h3>{body.length > 0 && <p className="plain">{body.join("\n").trim()}</p>}
      <div className="row"><p className="muted"><code>{row.sha.slice(0, 10)}</code> {row.author}, {moment(row.date)}</p>
        <button aria-haspopup="menu" disabled={busy} onClick={(event) => { const { left, bottom } = event.currentTarget.getBoundingClientRect(); onActions(left, bottom); }}>{t("Actions")}</button></div><Refs names={row.refs} all />
      {problem && <Failure text={problem} onRetry={() => void load()} />}
      {!detail && !problem && <p className="muted" role="status">{t("Reading the files…")}</p>}
      <ul className="folders" aria-label={t("Files")}>{detail?.files.map((item) => <li key={item.path}><button className="name" title={item.path} aria-current={item === file || undefined} onClick={() => setPicked(item.path)} onDoubleClick={() => onOpen(item.path)}><FileIcon path={item.path} /><span className={item.status}>{item.path}</span><Letter status={item.status} /><small className="count">+{item.added} −{item.removed}</small></button></li>)}</ul></div>
      {file && <div className="one-file"><p><b>{file.path}</b><button className="text" onClick={() => onOpen(file.path)}>{t("Open the file as it is now")}</button></p><DiffText file={file} /></div>}
    </div>
  );
}
