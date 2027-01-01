import { Fragment, type KeyboardEvent, useContext, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { type Repository, type Task, api, useResource } from "./api";
import { Stashed } from "./changes";
import { type Gesture, isCopied, whyNot } from "./gestures";
import { t } from "./i18n";
import { Icon } from "./icons";
import { isUnborn, leftBehind, onNoBranch } from "./leave";
import { ContextMenu, type MenuItem } from "./menubar";
import { Confirm, Dialog, Field, Notice, moment, useAction, useStored } from "./ui";

const never = () => false;
type Branch = Repository["local"][number];
type Kind = "local" | "remote";
/** How a command of git ended: refused, with its words, or done, with the task as it is now. */
export type Outcome = { failure: string; found?: Task };
export const OPERATIONS: Record<string, string> = { merge: t("Merge"), rebase: t("Rebase"), "cherry-pick": t("Cherry-pick"), revert: t("Revert") };
export const toResolve = (files: number) => files === 1 ? t("1 file to resolve") : t("{0} files to resolve", files);
/** Git may do well and stop halfway, on a conflict: what to say then in place of the good news, or nothing when it did not stop.
 * What was waiting before is not how this command ended. Only Continue is asked to end it, and may stop on the same thing again.
 * The band above the code shows it, but who does not see it would take silence for success. */
export function halted(action: string, before: Task, found?: Task) {
  const { operation = "", conflicts = [] } = found?.repository ?? {}, name = operation && OPERATIONS[operation];
  const old = action === "continue" ? null : before.repository;
  if (operation === (old?.operation ?? "") && conflicts.every((path) => old?.conflicts.includes(path))) return "";
  if (!conflicts.length) return name && `${t("{0} in progress", name)}.`;
  return name ? t("{0} stopped: {1}.", name, toResolve(conflicts.length)) : `${t("Files in conflict")}: ${toResolve(conflicts.length)}.`;
}
type Work = { task: Task; onAct: (action: string, values?: object) => Promise<Outcome>; onPush: () => Promise<Outcome> };
export type Action = { label: string; run: () => void; primary?: boolean; /** Why it cannot be done now: it stays, off, with the reason next to it. */ why?: string; /** Not next to the others in a menu: it takes something away. */ apart?: boolean };

// What git did here, in any window: the labels of the history and the lists of branches are read again.
let turn = 0;
const waiting = new Set<() => void>();
const turned = () => { turn += 1; waiting.forEach((tell) => tell()); };
export const useTurn = () => useSyncExternalStore((tell) => { waiting.add(tell); return () => waiting.delete(tell); }, () => turn);

/** The arrows in a list of rows: they choose, like a click, unless what is chosen would take the place of the list. Tab goes past the list.
 * A row that opens something else, `data-door`, is only reached: Enter opens it. */
export function arrows(event: KeyboardEvent<HTMLElement>, choose = true) {
  const rows = [...event.currentTarget.querySelectorAll<HTMLElement>("[data-row], [data-door]")], at = rows.indexOf(document.activeElement as HTMLElement);
  const next = ({ ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: rows.length - 1 } as Record<string, number>)[event.key];
  if (at < 0 || next === undefined) return;
  event.preventDefault();
  if (next === at) return;
  rows[next]?.focus();
  if (choose && rows[next]?.matches("[data-row]")) rows[next].click();
}

/** Two clicks in a row belong to the branch of the first one. That one may move the list: the second is then on another branch, on a command or outside.
 * So it does nothing by itself, wherever it falls, and `go` is called with what the first was on: the `data-branch` of its row. */
function useTwoClicks<E extends HTMLElement>(go: (branch: string) => void) {
  const place = useRef<E>(null), last = useRef(go);
  last.current = go;
  useEffect(() => {
    let first: HTMLElement | null = null;
    const click = (event: MouseEvent) => {
      const on = event.target as HTMLElement;
      // A menu is not a command: the second press shuts it, and the click opens it again.
      if (event.detail < 2) first = place.current!.contains(on) && !on.closest("[aria-haspopup]") ? on.closest("button") ?? on : null;
      else if (first) { event.stopPropagation(); event.preventDefault(); }
    };
    const both = (event: MouseEvent) => {
      if (!first) return;
      event.stopPropagation();
      // The second press took the keyboard to what was under it.
      if (first.dataset.branch) { first.focus(); last.current(first.dataset.branch); }
    };
    // On the window, and before anyone else: a dialog that has changed size may leave the pointer outside.
    window.addEventListener("click", click, true);
    window.addEventListener("dblclick", both, true);
    return () => { window.removeEventListener("click", click, true); window.removeEventListener("dblclick", both, true); };
  }, []);
  return place;
}

/** What is said while git works and when it is done, and whether the dialog has then done its job. */
type Told = { label?: string; done: (found: Task) => string; leave?: boolean };

/** Where the keyboard was when git started. Its button is off meanwhile, and the browser forgets the place: it is given back,
 * or `next` has it when the button has nothing left to do. */
export function useFocusBack(busy: string, next: string) {
  const from = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const back = from.current;
    if (busy || !back) return;
    from.current = null;
    if (document.activeElement !== document.body && document.activeElement !== back) return;
    (back.isConnected && !back.matches(":disabled") ? back : document.querySelector<HTMLElement>(next))?.focus();
  }, [busy]);
  return () => { from.current ??= document.activeElement as HTMLElement; };
}

/** How the last command ended. It is told as long as git stays where the command left it: another window or the terminal may move it. */
function useEnded(task: Task) {
  const [last, setLast] = useState({ words: "", at: "" });
  const now = useTurn(), place = ({ branch, base_commit }: Task, count: number) => `${count} ${base_commit} ${branch}`;
  return { ended: last.at === place(task, now) ? last.words : "", setEnded: (words: string, found = task) => setLast({ words, at: place(found, turn) }) };
}
/** A merge is told by the page, once it knows where the last commit of the task is: see `mergeNews`. */
const elsewhere = () => "";
type Go = (action: string, values: object, told: Told) => Promise<boolean>;

type Fresh = { found: Task; data: Repository };
/** The folder as it is now: the terminal moves it without telling the page. */
const readNow = async (id: number): Promise<Fresh> => {
  const [found, data] = await Promise.all([api<Task>(`tasks/${id}/`), api<Repository>(`tasks/${id}/git/`)]);
  return { found, data };
};

const Nowhere = ({ task }: { task: Task }) => onNoBranch(task) ? <p className="nowhere">{t("You are on no branch. A new one starts from here.")}</p> : null;

/** The ways to another branch, new or not, and the question before leaving commits that no branch has. */
function useMove(read: () => Promise<Fresh | null>, go: Go, onCreate: (from: string) => void) {
  const [leaving, setLeaving] = useState<{ only: number; start: () => void } | null>(null);
  /** To another branch. What was not committed comes along or git refuses: the first is told here, the second by the refusal. */
  const arrived = (to: string, follows = "") => (found: Task) => [
    follows && t("Created {0}, which follows {1}.", to, follows), found.gate.changed ? t("Now on {0}. The uncommitted changes came along.", to) : t("Now on {0}.", to),
  ].filter(Boolean).join(" ");
  // On no branch, the commits left behind are on none: git says it only in the terminal.
  const asked = (found: Task, start: () => void) => {
    const only = leftBehind(found);
    if (only) setLeaving({ only, start }); else start();
  };
  const switchTo = async (name: string) => {
    const fresh = await read();
    if (!fresh) return;
    const { found, data } = fresh;
    const move = (to: string, follows?: string) => asked(found, () => void go("switch", { name }, { label: t("Switching branch…"), done: arrived(to, follows), leave: true }));
    if (data.local.some((item) => item.name === name)) return move(name);
    // Of a remote branch one goes to the local copy, made now if there is none. git knows whether a branch with that name is the copy.
    const copy = name.slice(name.indexOf("/") + 1);
    move(copy, data.local.some((item) => item.name === copy) ? "" : name);
  };
  const create = async (name: string, base: string) => {
    const start = () => void go("create", { name, base }, { label: t("Creating the branch…"), done: arrived(name), leave: true });
    // From where one is, the new branch takes the commits with it.
    const fresh = base ? await read() : null;
    if (fresh) asked(fresh.found, start); else if (!base) start();
  };
  const answer = (next: () => void) => { setLeaving(null); next(); };
  const question = leaving && <Dialog title={t("Leave the commits made here?")} onClose={() => setLeaving(null)}>
      <p>{leaving.only === 1 ? t("1 commit is on no branch, and disappears from the history if you leave now.") : t("{0} commits are on no branch, and disappear from the history if you leave now.", leaving.only)}</p>
      <div className="row"><button className="primary" onClick={() => answer(() => onCreate(""))}>{t("New branch from here")}</button><button className="danger" onClick={() => answer(leaving.start)}>{t("Switch anyway")}</button></div></Dialog>;
  return { switchTo, create, leaving: question };
}

/** The question before a rebase: it writes again what is already there. */
const Rebase = ({ task, onto, onYes, onClose }: { task: Task; onto: string; onYes: () => void; onClose: () => void }) =>
  <Confirm title={t("Rebase {0} onto {1}?", task.branch, onto)} action={t("Rebase")} onYes={onYes} onClose={onClose} text={[
    t("The commits of {0} that {1} does not have are written again on top of it, with a new hash. Banco cannot take this back.", task.branch, onto),
    task.repository!.remote && t("If some are already on the remote, a normal push will be refused, and Banco never forces one."),
  ].filter(Boolean).join(" ")} />;

/** What is asked before losing something: a branch or a stash that nothing else has, or the commits as they were before a rebase. */
function useQuestions(task: Task, go: Go) {
  const [force, setForce] = useState("");
  const [onto, setOnto] = useState("");
  const rebase = onto && <Rebase task={task} onto={onto} onClose={() => setOnto("")} onYes={() => { setOnto(""); void go("rebase", { name: onto }, { label: t("Rebase…"), done: () => t("Rebase finished: {0} starts from {1}.", task.branch, onto), leave: true }); }} />;
  return { setForce, setOnto, question: rebase || (force && <Confirm title={force.startsWith("stash@") ? t("Delete the stash?") : t("Delete {0}?", force)} text={force.startsWith("stash@") ? t("The changes set aside will be lost.") : t("Its commits are not in the current one and will be lost, unless they are also on another branch or on the remote.")} action={t("Delete")} onClose={() => setForce("")}
    onYes={() => { const name = force; setForce(""); void (name.startsWith("stash@") ? go("drop", { name }, { done: () => t("Stash deleted.") }) : go("delete", { name, force: true }, { done: () => t("Branch {0} deleted.", name) })); }} />) };
}

/** The branches of the repository and what can be done with them: the dialog and the window of git show them in two ways.
 * Refusals are told apart by the words of git, which Banco always asks for in English: ours change with the language. */
function useBranches({ task, onAct, onPush }: Work, /** Who has the keyboard after a command that takes its button away: a selector. */ next: string, /** Closes the dialog. The window of git stays, and tells how it ended in its own line. */ onDone: (() => void) | null, onCreate: (from: string) => void, merging = false) {
  const { data, error, reload } = useResource<Repository>(task.in_place ? `tasks/${task.id}/git/` : null, never);
  const [busy, setBusy] = useState("");
  const { ended, setEnded } = useEnded(task);
  const [problem, setProblem] = useState("");
  const notify = useContext(Notice);
  const hold = useFocusBack(busy, next);
  const go: Go = async (action, values, { label = t("One moment…"), done, leave }) => {
    hold();
    setBusy(label); setEnded(""); setProblem("");
    const { failure, found } = action === "push" ? await onPush() : await onAct(action, values);
    if (failure) {
      setBusy("");
      // The question says it already: one refusal is told once.
      if (action === "delete" && failure.includes("not fully merged")) setForce((values as { name: string }).name); else setProblem(failure);
      return false;
    }
    turned();
    const words = halted(action, task, found) || done(found!);
    if (leave && onDone) { onDone(); if (words) notify(words); return true; }
    // It ends when the list has been read again: before that, the keyboard would go back to a row that is about to leave.
    await reload();
    setBusy(""); setEnded(words, found);
    return true;
  };
  const read = async () => {
    hold(); setBusy(t("One moment…")); setEnded(""); setProblem("");
    try { return await readNow(task.id); } catch (reason) {
      setProblem(`${t("The state of git could not be read, so nothing has changed.")}\n${(reason as Error).message}`);
      return null;
    } finally { setBusy(""); }
  };
  const { setForce, setOnto, question } = useQuestions(task, go);
  const { switchTo, create, leaving } = useMove(read, go, onCreate);
  const place = { task, local: data?.local ?? [] };
  const why = (gesture: Gesture, name?: string) => whyNot(gesture, place, name);
  // Git does not list a branch before its first commit, but one is there.
  const unborn = !!data && isUnborn(task) && !place.local.some((item) => item.name === task.branch);
  const local = unborn ? [{ name: task.branch, upstream: "", track: "", date: "" }, ...place.local] : place.local;
  const actionsOf = (item: Branch, kind: Kind): Action[] => {
    const { name } = item, create = { label: t("New branch from here"), run: () => onCreate(refOf(item)) };
    if (kind === "local" && name === task.branch) return [create];
    // The reason the window was opened for comes first, and is the filled button and the double click.
    const nowhere = onNoBranch(task), merge = nowhere ? [] : [{ label: t("Merge into {0}", task.branch), primary: merging, run: () => void go("merge", { name }, { label: t("Merge…"), done: elsewhere, leave: true }) }];
    const leave = { label: t("Switch to {0}", name), primary: !merging, why: why("switch", name), run: () => void switchTo(name) };
    return [...merging ? [...merge, leave, create] : [leave, create, ...merge],
      ...nowhere ? [] : [{ label: t("Rebase {0} onto this", task.branch), why: why("rebase"), run: () => setOnto(name) }],
      ...kind === "local" ? [{ label: t("Delete"), apart: true, run: () => void go("delete", { name }, { done: () => t("Branch {0} deleted.", name) }) }] : []];
  };
  const remote = data?.remote ?? [];
  /** What a double click does on a row, named as in `data-branch`. */
  const primaryOf = (key: string) => {
    const kind = key.startsWith("local:") ? "local" : "remote", item = (kind === "local" ? local : remote).find(({ name }) => key === `${kind}:${name}`);
    return item && actionsOf(item, kind).find((action) => action.primary);
  };
  return { data, local, remote, why, primaryOf, isHere: (name: string) => name === task.branch || isCopied(place, name), error: problem || error, busy, ended, go, switchTo, create, reload, actionsOf, setForce, asks: leaving || question };
}
export type Found = ReturnType<typeof useBranches>;

/** The branches next to the history, read again when the folder moves. One that is gone gives its place to the current one. */
export function useShown({ picked, next, onPick, onNew, ...work }: Work & { picked: string; next: string; onPick: (ref: string) => void; onNew: (from: string) => void }) {
  const branches = useBranches(work, next, null, onNew);
  const { data, local, remote, reload } = branches;
  const turn = useTurn();
  useEffect(() => { void reload(); }, [work.task.branch, work.task.base_commit, turn]);
  const gone = !!data && !!picked && picked !== "*" && ![...local, ...remote].some((item) => item.name === picked);
  useEffect(() => { if (gone) onPick(""); }, [gone]);
  // So does a remote one whose copy has just become the current one. Chosen from there, it is looked at like any other.
  const copied = picked !== work.task.branch && branches.isHere(picked), before = useRef({ picked, copied });
  useEffect(() => { if (copied && !before.current.copied && before.current.picked === picked) onPick(""); before.current = { picked, copied }; }, [picked, copied]);
  return branches;
}
type Shown = { task: Task; picked: string; branches: Found; onPick: (ref: string) => void };

/** That a search has found nothing, for who does not see the list: in a line that is always there, because a screen reader tells only what changes in one it knows. */
export const Nothing = ({ words }: { words: string }) => <p className="said" role="status">{words}</p>;

/** The branches with a text in their name, and the field where it is written. */
function useFilter({ data, local, remote }: Found, current: string, id: string) {
  const [filter, setFilter] = useState("");
  const match = (item: Branch) => item.name.toLowerCase().includes(filter.trim().toLowerCase());
  const field = <input id={id} aria-label={t("Filter branches")} placeholder={t("Filter branches")} value={filter} onChange={(e) => setFilter(e.target.value)} />;
  // The one that one is on comes first: with forty branches it is not in sight elsewhere.
  const first = [...local.filter((item) => item.name === current), ...local.filter((item) => item.name !== current)];
  const found = { local: first.filter(match), remote: remote.filter(match) };
  const none = data && filter.trim() && !found.local.length && !found.remote.length ? t("No branches with “{0}”", filter.trim()) : "";
  const clear = () => { setFilter(""); document.getElementById(id)?.focus(); };
  return { ...found, field: <>{field}<Nothing words={none} /></>, filter, empty: none && <li className="empty">{none} <button onClick={clear}>{t("Clear the filter")}</button></li> };
}

/** The command for the branch that is chosen: always in sight, because a double click is not. So is the reason when it cannot be done:
 * its line is always there, even empty, and a screen reader tells what changes in it. The way out is next to it, and starts from the same branch. */
function SwitchTo({ task, picked, branches: { busy, switchTo, why, isHere }, onNew }: { task: Task; picked: string; branches: Found; onNew: (from: string) => void }) {
  const none = !picked || picked === "*" || picked === task.branch, reason = none ? "" : why("switch", picked);
  return <><button disabled={!!busy || none || !!reason} title={none ? t("First choose another branch") : undefined} aria-describedby={reason ? "switch-why" : undefined} onClick={() => void switchTo(picked)}>{none ? t("Switch to another branch") : t("Switch to {0}", picked)}</button>
    <p id="switch-why" className="why" role="status">{reason}</p>{reason && !isHere(picked) && <button disabled={!!busy} onClick={() => onNew(picked)}>{t("New branch from here")}</button>}</>;
}

/** What git is doing, and how it ended. Always there, even empty: a screen reader tells what changes in a line it knows. */
const Progress = ({ branches: { busy, ended } }: { branches: Found }) => <p className={busy ? "pulse progress" : "progress"} role="status">{busy || ended}</p>;

/** After a fetch, only what is sure: the other branches may have news that the list does not show. */
const fetched = ({ branch, repository }: Task) => !repository!.upstream ? t("Fetch finished.")
  : repository!.behind ? t("Fetch finished: {0} is behind by {1}.", branch, repository!.behind) : t("Fetch finished: {0} has nothing to take.", branch);

/** What goes to the remote and what comes back. */
function Sync({ task, branches: { go, busy, why } }: { task: Task; branches: Found }) {
  const state = task.repository!, reason = why("push"), told = useId();
  if (!state.remote) return null;
  const pull = (label: string, mode?: string) => <button disabled={!!busy || !state.upstream} onClick={() => void go("pull", mode ? { mode } : {}, { label: t("Pull…"), done: () => t("Branch updated.") })}>{label}</button>;
  return <><button disabled={!!busy} onClick={() => void go("fetch", {}, { label: t("Fetch…"), done: fetched })}>{t("Fetch")}</button>
    {state.ahead > 0 && state.behind > 0 ? <>{pull(t("Pull with merge"), "merge")}{pull(t("Pull with rebase"), "rebase")}</> : pull(`Pull${state.behind > 0 ? ` (${state.behind})` : ""}`)}
    <button title={reason ? undefined : t("Send {0} to the remote", task.branch)} aria-describedby={reason ? told : undefined} disabled={!!busy || !task.gate.can_push} onClick={() => void go("push", {}, { label: t("Push…"), done: () => t("Push finished: {0} is on the remote.", task.branch) })}>Push{state.upstream && state.ahead > 0 && ` (${state.ahead})`}</button>
    {reason && <p id={told} className="why">{reason}</p>}</>;
}

/** How far a branch is from its remote, in words. */
const trackOf = ({ track, date }: Branch) => !date ? t("no commits yet") : track.replace("ahead", t("ahead by")).replace("behind", t("behind by")).replace("gone", t("remote deleted"));

/** The name to ask git with. A branch before its first commit has none yet: it is where one is. */
const refOf = ({ name, date }: Branch) => date ? name : "";

/** The choices of a menu. What cannot be done stays, off, with the reason under it. */
export const itemsOf = (actions: Action[]): MenuItem[] => actions.flatMap(({ label, run, why, apart }, at) => [
  ...apart ? ["-" as const] : [], { label, run, off: !!why, told: why ? `why-${at}` : undefined }, ...why ? [{ label: why, off: true, note: `why-${at}`, run }] : [],
]);

/** A menu, and where it opens. */
export type Menu = { x: number; y: number; items: MenuItem[] };

/** What git refused. The first line says what happened, in our words when we know the case; the rest is for who wants it.
 * When what is not committed is in the way, the stash is one click from there. */
export function Refusal({ text, onStash }: { text: string; onStash?: () => void }) {
  const [said, ...words] = text.split("\n");
  return <div className="notice bad" role="alert"><div className="grow"><p>{said}</p>{words.length > 0 && <details><summary>{t("Details")}</summary><pre>{words.join("\n")}</pre></details>}</div>{onStash && /would be overwritten|commit or stash|unstaged/.test(text) && <button onClick={onStash}>{t("Stash…")}</button>}</div>;
}

/** What was put aside, and what can be. */
function Stashes({ task, branches: { data, busy, go, why, setForce } }: { task: Task; branches: Found }) {
  const [note, setNote] = useState("");
  const [open, setOpen] = useState("");
  const reason = why("stash");
  return <>
    <form className="row" onSubmit={(e) => { e.preventDefault(); void go("stash", { name: note.trim() }, { done: () => t("Changes put aside.") }).then(() => setNote("")); }}><input id="stash-note" className="grow" aria-label={t("Description")} placeholder={t("Description")} value={note} onChange={(e) => setNote(e.target.value)} /><button disabled={!!busy || !task.gate.changed || !!reason} aria-describedby={reason ? "stash-why" : undefined}>{t("Stash the changes")}</button>{reason && <p id="stash-why" className="why">{reason}</p>}</form>
    <ul className="rows">{data?.stashes.map((item) => { const key = `${item.ref} ${item.date}`; return <li key={key}><button className="link grow" aria-expanded={open === key} onClick={() => setOpen(open === key ? "" : key)}>{item.text}<small className="muted"> {moment(item.date)}</small></button><button disabled={!!busy} onClick={() => void go("unstash", { name: item.ref }, { done: () => t("Changes restored from the stash") + "." })}>{t("Pop")}</button><button disabled={!!busy} onClick={() => setForce(item.ref)}>{t("Delete")}</button>{open === key && <Stashed task={task} name={item.ref} />}</li>; })}</ul></>;
}

/** The stash alone, for whoever asks for it by name. */
export function StashDialog({ onClose, ...work }: Work & { onClose: () => void }) {
  const branches = useBranches(work, "dialog>header>h2", onClose, () => undefined);
  return (
    <Dialog calm title={t("Stash: changes put aside")} onClose={onClose}>
      <Progress branches={branches} />{branches.error && <Refusal text={branches.error} />}
      <Stashes task={work.task} branches={branches} />
      {branches.asks}
    </Dialog>
  );
}

/** A new branch: a name, and where it starts. `from` is the branch or the commit it was asked on, or nothing for where one is. */
export function NewBranch({ from, onStash, onClose, ...work }: Work & { from: string; onStash: () => void; onClose: () => void }) {
  const [base, setBase] = useState(from);
  const [name, setName] = useState("");
  const branches = useBranches(work, "#new-branch", onClose, setBase);
  const { create, busy, error, asks } = branches;
  return (
    <Dialog title={t("New branch")} onClose={onClose}>
      <p>{t("It starts from")} <code>{base || work.task.branch}</code></p>
      <form className="row" onSubmit={(e) => { e.preventDefault(); void create(name.trim(), base); }}>
        <input id="new-branch" className="mono grow" required aria-label={t("Name of the new branch")} placeholder={t("feature/name")} value={name} onChange={(e) => setName(e.target.value)} /><button className="primary" disabled={!!busy}>{t("Create")}</button></form>
      <Progress branches={branches} />{error && <Refusal text={error} onStash={onStash} />}
      {asks}
    </Dialog>
  );
}

/** `from` is the branch another window asks to merge: it is already chosen. */
export function Branches({ about, from, onNew, onStash, onClose, ...work }: Work & { about: "branches" | "merge"; from: string | null; onNew: (from: string) => void; onStash: () => void; onClose: () => void }) {
  const { task } = work;
  const merging = about === "merge";
  const [picked, setPicked] = useState(merging && from ? `local:${from}` : "");
  const branches = useBranches(work, "#branch-filter", onClose, onNew, merging);
  const { data, error, busy, actionsOf, asks } = branches;
  const { local, remote, field, empty } = useFilter(branches, task.branch, "branch-filter");
  const place = useTwoClicks<HTMLUListElement>((key) => {
    const first = branches.primaryOf(key);
    if (!first?.why) return busy ? undefined : first?.run();
    // The reason is under the row: for the last one in sight, out of the list.
    flushSync(() => setPicked(key)); place.current!.querySelector("li.open")?.scrollIntoView({ block: "nearest" });
  });
  const row = (item: Branch, kind: Kind) => {
    const key = `${kind}:${item.name}`, open = picked === key, actions = actionsOf(item, kind);
    return (
      <li key={item.name} className={open ? "open" : ""}><button className="name" data-branch={key} aria-expanded={open} onClick={() => setPicked(open ? "" : key)}>
        <Icon name="branch" /><span>{item.name}</span>{kind === "local" && item.name === task.branch && <em>{t("current")}</em>}<small>{trackOf(item)}</small></button>
        {open && <div className="row">{actions.map((action, at) => <Fragment key={action.label}><button className={action.primary ? "primary" : ""} disabled={!!busy || !!action.why} aria-describedby={action.why ? `why-${at}` : undefined} onClick={action.run}>{action.label}</button>
          {action.why && <p id={`why-${at}`} className="why">{action.why}</p>}</Fragment>)}</div>}</li>);
  };
  return (
    <Dialog title={merging ? t("Merge into {0}", task.branch) : t("Branch: {0}", task.branch)} onClose={onClose}>
      <div className="row"><Sync task={task} branches={branches} />
        <button className={task.repository!.remote || merging ? "" : "primary"} disabled={!!busy} onClick={() => onNew("")}>{t("New branch")}</button></div>
      <Progress branches={branches} /><Nowhere task={task} />
      {error && <Refusal text={error} onStash={onStash} />}
      {field}
      <ul className="folders branches" ref={place}>{local.length > 0 && <li className="head">{t("Local")}</li>}{local.map((item) => row(item, "local"))}{remote.length > 0 && <li className="head">{t("Remotes")}</li>}{remote.map((item) => row(item, "remote"))}{empty || data && !local.length && !remote.length && <li className="empty">{t("No branches")}</li>}</ul>
      {asks}
    </Dialog>
  );
}

/** Where the column has no room: the same branches in a menu, and what goes to the remote and comes back. */
export function BranchPick({ task, picked, branches, onPick, onNew }: Shown & { onNew: (from: string) => void }) {
  const { local, remote } = branches;
  const group = (label: string, items: Branch[]) => items.length > 0 && <optgroup label={label}>{items.map((item) => <option key={item.name}>{item.name}</option>)}</optgroup>;
  return <><select id="log-ref" aria-label={t("Branch")} value={picked === task.branch ? "" : picked} onChange={(e) => onPick(e.target.value)}><option value="*">{t("All branches")}</option><option value="">{t("Current branch")}</option>{group(t("Local"), local.filter((item) => item.name !== task.branch))}{group(t("Remotes"), remote)}</select><SwitchTo task={task} picked={picked} branches={branches} onNew={onNew} />
    <Sync task={task} branches={branches} /><Progress branches={branches} /><Nowhere task={task} /></>;
}

/** The branches next to the history: a click shows the commits of one, a double click moves there, the three dots say the rest. */
export function BranchColumn({ task, picked, branches, onPick, onNew, onStash }: Shown & { onNew: (from: string) => void; onStash: () => void }) {
  const { data, busy, actionsOf } = branches;
  const { local, remote, field, filter, empty } = useFilter(branches, task.branch, "column-filter");
  // A dozen is read at a glance.
  const many = branches.local.length + branches.remote.length > 12;
  const [menu, setMenu] = useState<Menu | null>(null);
  const [folded, setFolded] = useStored<Kind[]>("git-folded", []);
  // Whoever looks for a branch finds it, also under a title that is folded. What is chosen and where one is stay in sight there too.
  const unfolded = (kind: Kind) => !!filter || !folded.includes(kind);
  const shown = (items: Branch[], kind: Kind) => unfolded(kind) ? items : items.filter((item) => item.name === picked || (kind === "local" && item.name === task.branch));
  // One stop of Tab for the list, on what is chosen. On no branch, or with it left out by the filter, on the first row.
  const at = picked || task.branch, stop = [...shown(local, "local"), ...shown(remote, "remote")].some((item) => item.name === at) ? at : "*";
  const place = useTwoClicks<HTMLDivElement>((key) => { const first = branches.primaryOf(key); if (!busy && !first?.why) first?.run(); });
  // Its reason comes under the list, and what git refused above it: the list has then less room.
  useLayoutEffect(() => { place.current!.querySelector(".name[aria-current]")?.scrollIntoView({ block: "nearest" }); }, [picked, branches.error]);
  const row = (item: Branch, kind: Kind) => {
    const current = kind === "local" && item.name === task.branch, open = (from: HTMLElement, x: number, y: number) => setMenu({ x, y, items: itemsOf(actionsOf(item, kind).map((action) => ({ ...action, run: () => { from.focus(); action.run(); } }))) });
    return (
      <li key={item.name} onContextMenu={(event) => { event.preventDefault(); if (!busy) open(event.currentTarget.querySelector<HTMLElement>("[data-row]")!, event.clientX, event.clientY); }}><button className="name" data-row tabIndex={stop === item.name ? 0 : -1} title={item.name} aria-current={(picked ? picked === item.name : current) || undefined} data-branch={`${kind}:${item.name}`} onClick={() => onPick(refOf(item))}>
        <Icon name="branch" /><span>{current ? <b>{item.name}</b> : item.name}</span>{current && <em>{t("current")}</em>}{(!current || !item.date) && <small>{trackOf(item)}</small>}</button>
        <button className="icon" tabIndex={stop === item.name ? 0 : -1} aria-haspopup="menu" title={t("Actions on {0}", item.name)} aria-label={t("Actions on {0}", item.name)} disabled={!!busy} onClick={(event) => { const { left, bottom } = event.currentTarget.getBoundingClientRect(); open(event.currentTarget, left, bottom); }}><Icon name="dots" /></button></li>);
  };
  const section = (title: string, items: Branch[], kind: Kind) => {
    if (!items.length) return null;
    const open = unfolded(kind);
    return <><li className="head"><button data-door={filter ? undefined : true} tabIndex={-1} aria-expanded={open} disabled={!!filter} onClick={() => setFolded(open ? [...folded, kind] : folded.filter((one) => one !== kind))}><span className={`arrow ${open ? "open" : ""}`}><Icon name="chevron" /></span>{title}</button></li>{shown(items, kind).map((item) => row(item, kind))}</>;
  };
  return (
    <div className="branch-column" ref={place}><div className="row"><Sync task={task} branches={branches} /></div>
      <Progress branches={branches} /><Nowhere task={task} />{(many || filter) && field}
      <ul className="folders" aria-label={t("Branches")} onKeyDown={arrows}><li><button className="name" data-row tabIndex={stop === "*" ? 0 : -1} aria-current={picked === "*" || undefined} onClick={() => onPick("*")}><span>{t("All branches")}</span></button></li>{section(t("Local"), local, "local")}{section(t("Remotes"), remote, "remote")}{empty || data && !local.length && !remote.length && <li className="empty">{t("No branches")}</li>}</ul>
      <div className="row"><SwitchTo task={task} picked={picked} branches={branches} onNew={onNew} /><button onClick={() => onNew("")}>{t("New branch…")}</button><button onClick={onStash}>{t("Stash…")}</button></div>
      {menu && <ContextMenu at={menu} items={menu.items} onClose={() => setMenu(null)} />}</div>
  );
}

type Proposal = { title: string; description: string; target: string };

/** The merge request of the branch: title and description come from its commits, and are read before they leave. */
export function MergeRequest({ task, onClose }: { task: Task; onClose: () => void }) {
  const url = `tasks/${task.id}/merge-request/`;
  const { busy, run } = useAction();
  const { data, error } = useResource<Proposal>(url, never);
  const [written, setWritten] = useState<Partial<Proposal>>({});
  const [problem, setProblem] = useState("");
  const request = data && { ...data, ...written };
  const send = async () => {
    setProblem("");
    try { await api(url, "POST", request!); } catch (reason) { setProblem((reason as Error).message); return; }
    onClose();
  };
  return (
    <Dialog title={t("Merge request of {0}", task.branch)} onClose={onClose}>
      {(error || problem) && <pre className="bad" role="alert">{problem || error}</pre>}
      {!request && !error && <p className="pulse">{t("One moment…")}</p>}
      {request && <form onSubmit={(event) => { event.preventDefault(); void run(send); }}>
        <Field label={t("Title")}><input id="request-title" required value={request.title} onChange={(event) => setWritten({ ...written, title: event.target.value })} /></Field>
        <Field label={t("Branch it goes into")}><input id="request-target" className="mono" required value={request.target} onChange={(event) => setWritten({ ...written, target: event.target.value })} /></Field>
        <Field label={t("Description")}><textarea id="request-text" rows={10} value={request.description} onChange={(event) => setWritten({ ...written, description: event.target.value })} /></Field>
        <p className="muted">{t("Whoever sees the project on GitLab will see it. When it is merged, GitLab deletes the remote branch.")}</p>
        <div className="row"><button className="primary" disabled={busy}>{t("Open on GitLab")}</button></div></form>}
    </Dialog>
  );
}
