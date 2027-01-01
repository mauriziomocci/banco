import { createPortal, flushSync } from "react-dom";
import { t } from "./i18n";
import { CannotStart, LOCAL, RunConfigs, RunControls, debuggable } from "./run";
import { type Bottom, type Left, type Right, Strip, TITLES } from "./strip";
import { Talk } from "./talk";
import { type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { type AgentSpec, type BlameLine, type DebugView, type DiffFile, type LogRow, type Project, type RunConfig, type Provider, type SourceFile, type System, type Task, type TaskItem, ApiError, api, useResource } from "./api";
import { type EditAction, Editor, type EditorHandle } from "./editor";
import { HttpClient } from "./http";
import { EMPTY_REQUEST, forRoute } from "./postman";
import { beside, closed, Halves, moved, renamed, shown, useOpenFiles, useRoom } from "./halves";
import { Splitter } from "./splitter";
import { Backlog } from "./backlog";
import { Kubernetes } from "./kubernetes";
import { Preview, previewKind } from "./preview";
import { FileIcon, Icon } from "./icons";
import { MAC, keys } from "./keys";
import { changedText, Checks, Commit, Draft, Note, checkText } from "./review";
import { type DebugAction, Debugger, Docker, Endpoints, type FileAction, Files, ManageDialog, QuickOpen, Search } from "./tools";
import { type ShellCommand, Terminals } from "./terminal";
import { testCommand } from "./testline";
import { type Place, RefactorDialog, type Refactoring, SHORTCUTS, type Usages, UsageList, refactorTitle, refactorings } from "./refactor";
import { DatabaseWindow } from "./database";
import { Deleted, LocalHistory } from "./history";
import { ReadAgain } from "./reread";
import { readConflicts } from "./conflicts";
import { Branches, MergeRequest, NewBranch, type Outcome, StashDialog, halted } from "./branches";
import { onNoBranch } from "./leave";
import { type News, mergeNews } from "./merge";
import { type GitAction, History, OneVersion, Unfinished } from "./git";
import { EvidenceList } from "./method";
import { ContextMenu, type Menu, MenuBar, type MenuItem } from "./menubar";
import { Confirm, Dialog, Field, Notice, explains, useAction, useNarrow, useStored, Window } from "./ui";

// --- open files -------------------------------------------------------------------------
type Buffer = {
  disk: string; text: string; loaded: { text: string }; original: string; /** The commit and the name it was read from. */ from: string; diff: boolean; deleted: boolean; error: string; /** What happened on the disk to a text still to save. */ conflict: "" | "changed" | "unread"; /** Why the disk does not give it. */ why: string; /** The answer that refused the last save. */ refused: ApiError | null;
  uses: string[]; usedBy: string[];
};

const unsavedIn = (buffer?: Buffer) => buffer !== undefined && buffer.text !== buffer.disk;
/** Why a text is not on the disk yet, the gravest first. */
const PENDING = ["refused", "later", "saving"] as const;

/** The open files of each task: what is not saved yet waits here while the user is in another one. */
const byTask = new Map<number, Map<string, Buffer>>();
const buffersOf = (id: number) => { if (!byTask.has(id)) byTask.set(id, new Map()); return byTask.get(id)!; };
/** Of a task that is no more nothing can be saved. Gives the files whose text goes with it, not being saved. */
const forgetBuffers = (id: number) => {
  const lost = [...(byTask.get(id) ?? [])].filter(([, buffer]) => unsavedIn(buffer)).map(([path]) => path);
  byTask.delete(id);
  return lost;
};
/** The same for every task that is not among those still there: another window may have deleted it. */
export const forgetGone = (there: number[]) => [...byTask.keys()].filter((id) => !there.includes(id)).flatMap(forgetBuffers);
window.addEventListener("beforeunload", (event) => { if ([...byTask.values()].some((open) => [...open.values()].some(unsavedIn))) event.preventDefault(); });

/** How each open task saves what it still has to save. */
const savers = new Set<() => Promise<unknown>>();
export type Unsaved = { task: number; path: string };
/** For who is about to leave: without a session the server refuses what comes later. Gives a text that is still not on the disk, if one is. */
export const saveAll = async (): Promise<Unsaved | undefined> => {
  await Promise.all([...savers].map((save) => save()));
  for (const [task, open] of byTask) for (const [path, buffer] of open) if (unsavedIn(buffer)) return { task, path };
};

/** A text still to save meets the disk: the same words are no conflict, whoever wrote them. */
function meet(buffer: Buffer, source: SourceFile | ApiError | null) {
  if (!source || source instanceof ApiError) {
    Object.assign(buffer, { conflict: "unread", why: source?.message ?? t("The file is no longer on the disk.") });
    return;
  }
  if (source.content === buffer.text) buffer.disk = source.content;
  buffer.conflict = source.content === buffer.disk ? "" : "changed";
}

// taste-exempt: one thing, the open files, and the few ways to change them: cut in two, both halves would share the same refs.
function useBuffers(task: Task, changes: DiffFile[]) {
  const buffers = useRef(buffersOf(task.id));
  const timers = useRef(new Map<string, number>());
  const saves = useRef(new Map<string, Promise<void>>());
  // Answers may come out of order: what began before the last news of a file is old. While a text is being saved, the save knows better.
  const count = useRef(0);
  const news = useRef(new Map<string, number>());
  const settle = (path: string) => { news.current.set(path, ++count.current); };
  const landed = (path: string, began: number) => {
    if (saves.current.has(path) || began < (news.current.get(path) ?? 0)) return false;
    news.current.set(path, began);
    return true;
  };
  // With its differences or not: asked for before the file is read, and kept by whichever read lands.
  const asDiff = useRef(new Map<string, boolean>());
  const say = useContext(Notice);
  const [files, setFiles] = useOpenFiles(task.id);
  const { tabs, active } = files;
  const [, redraw] = useState(0);
  const refresh = () => redraw((n) => n + 1);
  const blocked = useRef(false);
  const latestFiles = useRef(changes);
  latestFiles.current = changes;
  blocked.current = task.status === "working" || task.status === "queued" || task.gate.checks.state === "running";
  const url = `tasks/${task.id}/file/`;
  const base = useRef(task.base_commit);
  base.current = task.base_commit;
  const tree = useRef(task.gate.tree);
  tree.current = task.gate.tree;

  /** The file, or why it cannot be shown. Without a server, or with one that breaks, it fails. */
  const read = (path: string) => api<SourceFile>(`${url}?path=${encodeURIComponent(path)}`)
    .catch((error) => { if (error instanceof ApiError && error.status === 409) return error; throw error; });

  const put = (path: string, values: Partial<Buffer>) => {
    const old = buffers.current.get(path), text = values.text ?? "";
    const diff = asDiff.current.get(path) ?? (old !== undefined && old.diff && !old.deleted);
    asDiff.current.delete(path);
    buffers.current.set(path, { text, disk: text, loaded: { text }, original: "", from: "", diff, deleted: false, error: "", conflict: "", why: "", refused: null, uses: [], usedBy: [], ...values });
  };

  const forget = (path: string) => {
    settle(path);
    asDiff.current.delete(path);
    buffers.current.delete(path);
  };

  const load = async (path: string) => {
    const began = ++count.current;
    const old = buffers.current.get(path);
    const change = latestFiles.current.find((item) => item.path === path);
    if (previewKind(path) === "media") {
      put(path, {});
      refresh();
      return;
    }
    try {
      const name = change?.old_path ?? path, from = `${base.current}:${name}`;
      const original = old?.from === from ? old.original : (await api<{ content: string }>(`tasks/${task.id}/original/?path=${encodeURIComponent(name)}`)).content;
      const found = await read(path);  // whatever the list says: the file may be back
      const source = found instanceof ApiError && change?.status === "deleted" ? null : found;
      if (!landed(path, began)) return;
      const now = buffers.current.get(path);
      const links = source && !(source instanceof ApiError) ? { uses: [...new Set(source.uses.map((item) => item.path))], usedBy: source.used_by } : {};
      if (now && unsavedIn(now)) { Object.assign(now, links, { original, from }); meet(now, source); if (!now.conflict) schedule(path); }
      else if (!source) put(path, { original, from, deleted: true, diff: true });
      else if (source instanceof ApiError) put(path, { original, from, error: source.message });
      else if (now && now.disk === source.content && !now.error && !now.deleted) Object.assign(now, links, { original, from, conflict: "" });
      else put(path, { ...links, original, from, text: source.content });
    } catch (error) {
      if (!landed(path, began) || unsavedIn(buffers.current.get(path))) return;
      put(path, { error: (error as Error).message });
    }
    flushSync(refresh);  // a key pressed before the editor has the new text would be taken for a change of it
  };

  const flush = async (path: string): Promise<void> => {
    clearTimeout(timers.current.get(path));
    while (saves.current.has(path)) await saves.current.get(path);
    const buffer = buffers.current.get(path);
    if (!buffer || buffer.conflict || !unsavedIn(buffer) || blocked.current) return;
    const saving = save(path, buffer);
    saves.current.set(path, saving);
    await saving;
    saves.current.delete(path);
    refresh();
    if (unsavedIn(buffer) && !buffer.conflict && !buffer.refused) schedule(path);
  };
  const save = async (path: string, buffer: Buffer): Promise<void> => {
    const { text } = buffer;
    buffer.refused = null;
    try {
      await api(url, "PUT", { path, content: text, expected: buffer.disk });
      buffer.disk = text;
      buffer.conflict = "";  // the server compared it with the disk
      settle(path);
    } catch (error) {
      // Either the file changed on disk, or a turn or check has just started: tell them apart.
      try {
        meet(buffer, await read(path));
      } catch (reason) {
        if (!(reason instanceof ApiError && reason.status)) return;  // no server: it is tried again
      }
      if (!buffer.conflict && unsavedIn(buffer)) buffer.refused = error as ApiError;
    }
  };
  const schedule = (path: string) => {
    clearTimeout(timers.current.get(path));
    timers.current.set(path, window.setTimeout(() => void flush(path), 900));
  };

  const change = (path: string, text: string) => {
    const buffer = buffers.current.get(path);
    if (!buffer) return;
    const before = unsavedIn(buffer);
    buffer.text = text;
    if (!before) buffer.refused = null;  // that was about another text
    schedule(path);
    if (before !== unsavedIn(buffer) || previewKind(path)) refresh();
  };
  /** A file not open yet is read by the effect that follows the tabs. */
  const open = useCallback((path: string, wantDiff?: boolean) => {
    setFiles((old) => shown(old, path));
    const buffer = buffers.current.get(path);
    if (buffer && !buffer.error) { if (wantDiff !== undefined && !buffer.deleted) { buffer.diff = wantDiff; refresh(); } return; }
    if (wantDiff !== undefined) asDiff.current.set(path, wantDiff);
    if (buffer) void load(path);
  }, [task.id]);
  const close = async (path: string, keep = true) => {
    clearTimeout(timers.current.get(path));
    if (keep) await flush(path);
    const buffer = buffers.current.get(path);
    if (keep && buffer && unsavedIn(buffer)) {  // closing would throw away what was written
      setFiles((old) => shown(old, path));
      if (!buffer.conflict) say(t("{0} stays open: it is not saved yet.", path));
      return;
    }
    forget(path);
    setFiles((old) => closed(old, path));
  };
  const resolve = async (path: string, mine: boolean) => {
    const buffer = buffers.current.get(path)!;
    const source = await read(path);
    const gone = source instanceof ApiError;
    if (gone && !mine) { meet(buffer, source); return refresh(); }  // it went away before the answer
    if (gone) await api(`tasks/${task.id}/files/`, "POST", { action: "create", path })
      .catch((error: Error) => { throw blocked.current ? error : new Error(`${error.message} ${t("Rename or move the file on the disk, then keep your version.")}`); });
    settle(path);  // the choice is newer than any reading still on its way
    buffer.conflict = "";
    buffer.disk = gone ? "" : source.content;
    if (mine) await flush(path);
    else { buffer.text = buffer.disk; buffer.loaded = { text: buffer.disk }; }
    flushSync(refresh);
  };
  const rename = (from: string, to: string) => {
    forget(from);
    setFiles((old) => renamed(old, from, to));
  };

  // At every news, what is in sight is read again: a text may be there for a moment and be put back, and the hash of the
  // folder leaves out what git ignores. Every open file is with another hash, base or list. So is a tab without a buffer.
  const last = useRef<unknown[]>([]);
  const [seen, setSeen] = useState<string>();  // the last tree that all the open files were read for
  useEffect(() => {
    const now = [task.gate.tree, task.base_commit, changes], all = now.some((fact, at) => fact !== last.current[at]);
    last.current = now;
    const wanted = tabs.filter((path) => all || path === active || path === files.other || !buffers.current.has(path));
    void Promise.all(wanted.map(load)).then(() => { if (all && tree.current === task.gate.tree) setSeen(tree.current); });
  }, [task, changes, files]);
  useEffect(() => { if (!blocked.current) tabs.forEach((path) => { const b = buffers.current.get(path); if (unsavedIn(b)) schedule(path); }); }, [task.status, task.gate.checks.state]);
  const pendingIn = (path: string) => {
    const buffer = buffers.current.get(path);
    if (!buffer || !unsavedIn(buffer)) return null;
    return buffer.conflict ? "refused" : blocked.current ? "later" : buffer.refused ? "refused" : "saving";
  };
  const inWords = (state?: typeof PENDING[number] | null) => state ? {
    refused: t("Not saved"), later: task.gate.checks.state === "running" ? t("Saves when the checks end") : t("Saves at the end of the turn"), saving: t("Saving…"),
  }[state] : "";
  /** What to tell about a text that is not on the disk yet, or nothing. */
  const unsavedAs = (path: string) => inWords(pendingIn(path));
  const pending = tabs.map(pendingIn);
  const unsaved = inWords(PENDING.find((state) => pending.includes(state)));
  // Going to another task: what can be saved is saved now, the rest waits for the user to come back.
  useEffect(() => {
    const saveOpen = () => Promise.all([...buffers.current.keys()].map(flush));
    savers.add(saveOpen);
    return () => {
      buffers.current.forEach((buffer, path) => {
        if (unsavedIn(buffer) || saves.current.has(path)) buffer.loaded = { text: buffer.text };  // what the next editor starts with
        else buffers.current.delete(path);
      });
      void saveOpen().finally(() => savers.delete(saveOpen));
    };
  }, []);
  return { buffers: buffers.current, behind: seen !== task.gate.tree, files, tabs, active, pick: (path: string) => setFiles((old) => shown(old, path)), move: (path: string) => setFiles((old) => moved(old, path)), aside: (path: string) => setFiles((old) => beside(old, path)), open, close, retry: flush, unsavedAs, change, flush, resolve, rename, unsaved, toggleDiff: (path: string) => { const b = buffers.current.get(path); if (b) { b.diff = !b.diff; refresh(); } } };
}

// --- layout -------------------------------------------------------------------------------
/** Whether Banco runs on the machine one is looking at. */
const HERE = /^(localhost|127\.0\.0\.1|\[::1\]|.+\.localhost)$/.test(location.hostname);
const SIZES = { left: 280, right: 380, bottom: 280 };

export type Commands = Record<"project" | "settings" | "interpreter" | "models" | "theme" | "logout", () => void>;
type Props = {
  general: Commands;
  id: number; project: Project; projects: ReactNode; providers: Provider[]; agents: AgentSpec[]; system: System | null; dark: boolean; online: boolean; tasks: TaskItem[]; tree: ReactNode; waiting: number;
  front: Unsaved | null; /** The branch a task has sent here to be merged, or nothing. */ toMerge: string; onPick: (id: number | null, toMerge?: string) => void; onNew: () => void; onProject: () => void; onProjectChange: () => void; menu: ReactNode; notice: ReactNode;
};

export function Ide(props: Props) {
  const { data: task, error, reload } = useResource<Task>(`tasks/${props.id}/`, (e) => e.type === "task" && e.task === props.id);
  // Branches and files may change outside Banco: look again when the user comes back.
  useEffect(() => { const look = () => void reload(); window.addEventListener("focus", look); return () => window.removeEventListener("focus", look); }, [reload]);
  if (!task) return <div className="loading">{error ? <><pre className="bad">{error}</pre><button onClick={() => props.onPick(null)}>{t("Back to tasks")}</button></> : <p className="empty">{t("Opening the task…")}</p>}</div>;
  return <TaskIde {...props} task={task} onRefresh={reload} />;
}

// taste-exempt: one component holds what the windows, menus and shortcuts of a task share; splitting it is a rework of its own, not part of a fix.
function TaskIde({ task, project, projects, providers, agents, system, dark, online, tasks, tree, waiting, onPick, onNew, onProject, onProjectChange, onRefresh, menu, general, notice, front, toMerge }: Props & { task: Task; onRefresh: () => Promise<void> }) {
  const { busy, run } = useAction();
  const say = useContext(Notice);
  const [left, putLeft] = useStored<Left | null>("banco-left", "files");
  const [right, putRight] = useStored<Right | null>("banco-right", "agent");
  const [bottom, putBottom] = useStored<Bottom | null>("banco-bottom", null);
  // On a narrow screen a window takes the whole room: opening one closes the others.
  const narrow = () => matchMedia("(max-width: 900px)").matches;
  const hideAll = () => { putLeft(null); putRight(null); putBottom(null); };
  const only = <T,>(put: (next: T | null) => void) => (next: T | null) => { if (next && narrow()) hideAll(); put(next); };
  // The board and the window of git take the whole page, unless one came to it from a line or a file: there the code stays in sight.
  const [large, setLarge] = useStored("banco-git-large", false);
  const spacious = (window: Bottom | null) => window === "git" || window === "backlog";
  const tall = large && spacious(bottom);
  const small = <T,>(put: (next: T | null) => void) => (next: T | null) => { setLarge(false); only(put)(next); };
  const setLeft = small(putLeft), setRight = small(putRight), setBottom = small(putBottom);
  const beside = tall ? { left: null, right: null } : { left, right };
  useEffect(() => {
    const query = matchMedia("(max-width: 900px)");
    const fit = () => {
      if (!query.matches || !right) return;
      // What takes the whole page is what one is looking at. And a form is part of its window: closing that one would lose what is written in it.
      if (tall || document.querySelector(".under dialog[open]")) { putLeft(null); putRight(null); }
      else if (leftSide.current?.querySelector("dialog[open]")) { putRight(null); putBottom(null); }
      else { putLeft(null); putBottom(null); }
    };
    fit();
    query.addEventListener("change", fit);
    return () => query.removeEventListener("change", fit);
  }, [right, tall]);
  // How wide the conversation was made by hand; until then the style sheet shares the room with the editor.
  const [talkWidth, setTalkWidth] = useStored<number | null>("banco-talk-width", null);
  const [wide, setWide] = useStored(`banco-wide-${task.id}`, false);
  // Hidden, it comes back on the side: an approval must not cover the file being written.
  useEffect(() => { if (right !== "agent") setWide(false); }, [right, setWide]);
  const [size, setSize] = useStored("banco-size", SIZES);
  const leftTitle = !left ? "" : left !== "files" ? TITLES[left] : task.in_place ? project.name : t("Task copy");
  const diff = useResource<DiffFile[]>(`tasks/${task.id}/diff/`, () => false);
  const listing = useResource<string[]>(`tasks/${task.id}/files/`, () => false);
  const debug = useResource<DebugView>(`tasks/${task.id}/debug/`, (e) => e.type === "debug" && e.task === task.id);
  const changes = useMemo(() => diff.data ?? [], [diff.data]);
  const open = useBuffers(task, changes);
  const [target, setTarget] = useState<{ path: string; line: number } | null>(null);
  const [cursors, setCursors] = useState<Record<string, string>>({});  // of each open file: the bar tells the one in sight
  const [frame, setFrame] = useState(0);
  const [command, setCommand] = useState<ShellCommand | null>(null);
  const [past, setPast] = useState("");
  const openBottom = (next: Bottom | null) => { if (next === "git") setPast(""); setBottom(next); setLarge(spacious(next)); };
  const [commit, setCommit] = useState<LogRow | null>(null);
  const [wrap, setWrap] = useStored("banco-wrap", false);
  const [annotated, setAnnotated] = useState("");
  const [blame, setBlame] = useState<BlameLine[] | null>(null);
  const [wanted, setWanted] = useState("");
  const [views, setViews] = useStored<Record<string, "code" | "split" | "preview">>(`banco-views-${task.id}`, {});
  const [message, setMessage] = useStored(`banco-message-${task.id}`, "");
  const [request, setRequest] = useState(EMPTY_REQUEST);
  const [lacking, setLacking] = useState<{ text: string; /** What was started says where it runs, and wins over the project. */ own: boolean } | null>(null);
  const [dialog, setDialog] = useState<"deleted" | "branches" | "create" | "merge" | "stash" | "request" | "quick" | "manage" | "delete" | "configs" | "place" | "keys" | null>(toMerge ? "merge" : null);
  // What another window proposes to a dialog: the branch a new one starts from, the command to run.
  const [asked, setAsked] = useState<string | null>(toMerge || null);
  const shut = () => { setDialog(null); setAsked(null); };
  const mergeInFolder = async () => {
    const { id: folder } = await api<{ id: number }>(`projects/${project.id}/open/`, "POST");
    onPick(folder, task.branch);
  };
  const [fileDialog, setFileDialog] = useState<{ action: FileAction; path: string; to: string } | null>(null);
  const handles = useRef(new Map<string, EditorHandle>());
  const working = task.status === "working" || task.status === "queued";
  const [discarding, setDiscarding] = useState<string | null>(null);
  const view = debug.data;
  const debugging = view ? ["starting", "running", "stopped"].includes(view.state) : false;
  const status = useMemo(() => new Map(changes.map((item) => [item.path, item.status])), [changes]);
  const files = listing.data ?? [];
  // The conversation in the place of the editor: asked for, or because there is nothing to edit.
  const alone = right === "agent" && (wide || !open.tabs.length);
  // The tree the list of changes was last read for: until it is that of the task, the list is on its way.
  const [listed, setListed] = useState("");
  useEffect(() => { const { tree } = task.gate; void diff.reload().then(() => setListed(tree)); void listing.reload(); }, [task.gate.tree, task.base_commit]);
  const reading = !diff.error && (!diff.data || listed !== task.gate.tree);
  // A refusal to read the changes may be over while the task looks the same: ask again at each reading of it.
  useEffect(() => { if (diff.error) void diff.reload(); }, [task]);
  useEffect(() => { if (task.approvals.length) only(putRight)("agent"); }, [task.approvals.length]);
  useEffect(() => { if (task.plan_state === "draft" && task.plan) only(putRight)("plan"); }, [task.plan_state, task.plan]);
  // It opens by itself, so it is not a choice to carry to a task without one: that starts from its conversation.
  useEffect(() => { if (right === "plan" && !task.plan_state) putRight("agent"); }, []);

  const show = (path: string, line?: number, asDiff?: boolean) => { open.open(path, asDiff); setWide(false); setLarge(false); setTarget(line ? { path, line } : null); };
  const go = (path: string, line?: number, asDiff?: boolean) => { show(path, line, asDiff); if (narrow()) hideAll(); };
  // Who wanted to leave is shown the text that holds them, whatever covers the editor.
  useEffect(() => { if (front?.task === task.id) go(front.path); }, [front]);
  const toggle = <T,>(value: T | null, set: (next: T | null) => void, next: T) => set(value === next ? null : next);
  const shell = (name: string, text: string) => { setCommand({ name, text }); setBottom("terminal"); };

  // --- git
  useEffect(() => {
    let current = true;
    if (annotated) void api<BlameLine[]>(`tasks/${task.id}/blame/?path=${encodeURIComponent(annotated)}`).then((lines) => { if (current) setBlame(lines); }).catch(() => setBlame(null)); else setBlame(null);
    return () => { current = false; };
  }, [annotated, task.gate.tree, task.base_commit]);
  // The branch a merge is bringing, also while it waits on its conflicts, and what to say when it is over.
  const [merging, setMerging] = useStored(`banco-merging-${task.id}`, "");
  const given = useRef(0);
  const news = useRef<(() => void) | null>(null);
  // Said after the command has ended, which takes away the notice of before. The search may be long: nobody waits for it, and once another command is given it is old.
  const tellWhen = (found: Promise<News>, turn: number) => () => void found.then(({ text, stays }) => { if (turn === given.current) say(text, false, stays); });
  const tell = () => { news.current?.(); news.current = null; };
  const gitAction = async (path: string, body: { action?: string; name?: string }): Promise<Outcome> => {
    const before = new Set(files), turn = ++given.current;
    try {
      await Promise.all(open.tabs.map(open.flush));
      const found = await api<Task>(`tasks/${task.id}/${path}/`, "POST", body);
      const from = body.action === "merge" ? body.name! : merging, waits = !!found.repository?.operation;
      setMerging(waits ? from : "");
      if (!waits && (body.action === "merge" || (body.action === "continue" && task.repository?.operation === "merge"))) news.current = tellWhen(mergeNews(task, found, from, tasks), turn);
      return { failure: "", found };
    } catch (reason) { return { failure: (reason as Error).message }; } finally {
      await onRefresh();
      const after = new Set(await api<string[]>(`tasks/${task.id}/files/`).catch(() => files));
      // Files that exist only on the other branch lose their tab, like in any IDE.
      open.tabs.forEach((item) => { if (before.has(item) && !after.has(item)) void open.close(item); });
    }
  };
  const startFrom = (from: string) => { setAsked(from); setDialog("create"); };
  const git: GitAction = async (action, values = {}, done) => {
    let found: Task | undefined;
    const well = await run(async () => { const end = await gitAction("git", { action, ...values }); if (end.failure) throw new Error(end.failure); found = end.found; }, () => halted(action, task, found) || done);
    tell();
    return well;
  };
  // The window that asks shows by itself what goes wrong: here only what was said of the command before goes away.
  const onBranch = async (action: string, values?: object) => { say(""); const end = await gitAction("git", { action, ...values }); tell(); return end; };
  const askFor = (text: string) => {
    setMessage((old) => old ? `${old}\n\n${text}` : text); setRight("agent");
    setTimeout(() => { const box = document.getElementById("message") as HTMLTextAreaElement | null; box?.focus(); box?.setSelectionRange(box.value.length, box.value.length); }, 60);
  };

  // --- debugger
  const [picked, setPicked] = useStored(`banco-run-${project.id}`, "");
  const config = project.run_configs.find((item) => item.name === picked) ?? project.run_configs[0];
  /** What the project lacks to start is for a dialog. Every other refusal goes on to the notice bar. */
  const orExplained = <T,>(answer: Promise<T>, what?: RunConfig) => answer.catch((error: Error) => { if (!explains(error.message)) throw error; setLacking({ text: error.message, own: !!what?.interpreter }); });
  const act = (action: DebugAction, what: RunConfig | undefined = config) => {
    if (action === "launch" && !what) { setDialog("configs"); return; }
    setBottom("debug");
    void run(async () => {
      await marking.current;
      await Promise.all(open.tabs.map(open.flush));
      await orExplained(api(`tasks/${task.id}/debug/`, "POST", { action, ...(action === "launch" && { type: what!.type, command: what!.command, interpreter: what!.interpreter }) }), what);
      await debug.reload();
    });
  };
  // The server knows how to reach the interpreter: here, in a Compose service or in an image.
  const start = (what: RunConfig | undefined = config) => {
    if (!what) { setDialog("configs"); return; }
    void run(async () => {
      await Promise.all(open.tabs.map(open.flush));
      const line = await orExplained(api<{ text: string }>(`tasks/${task.id}/run-line/`, "POST", what), what);
      if (line) shell(what.name, line.text);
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
  // Lines the text has moved, until the server answers with them.
  const moved = useRef(new Map<string, number[]>());
  const pointsOf = (path: string) => moved.current.get(path) ?? task.breakpoints[path] ?? [];
  const keepPoints = (path: string, lines: number[]) => {
    moved.current.set(path, lines);
    // In the order they were made, each as soon as the one before has arrived: not once the task has been read again.
    const sent = marking.current.then(() => api(`tasks/${task.id}/breakpoints/`, "PUT", { path, lines })).catch(() => undefined);
    marking.current = sent;
    void sent.then(onRefresh).finally(() => { if (moved.current.get(path) === lines) moved.current.delete(path); });
  };
  const togglePoint = (path: string, line: number) => {
    const lines = pointsOf(path);
    keepPoints(path, lines.includes(line) ? lines.filter((n) => n !== line) : [...lines, line]);
  };
  const runTest = (path: string, name: string, withDebug: boolean) => {
    const test = python(t("Single test"), testCommand(path, name));
    if (withDebug) act("launch", test); else start(test);
  };
  const ask = (path: string) => {
    const selected = handles.current.get(path)?.selection();
    if (!selected) return;
    const where = selected.from === selected.to ? `${path}:${selected.from}` : `${path}:${selected.from}-${selected.to}`;
    askFor(t("{0}In {1}{2}\n", "", where, selected.text.trim() ? `\n\`\`\`\n${selected.text}\n\`\`\`` : ""));
  };

  // --- shortcuts, the ones PyCharm users have in their fingers
  const shift = useRef(-Infinity);  // When the last Shift was pressed. Zero is the load of the page.
  const pressed = useRef<(event: KeyboardEvent) => void>(() => {});
  pressed.current = (event) => {
    if (event.key === "Shift" && !event.repeat) {
      if (event.timeStamp - shift.current < 350) setDialog("quick");
      shift.current = event.timeStamp;
      return;
    }
    const mod = event.metaKey || event.ctrlKey;
    const name = `${mod ? "Mod-" : ""}${event.altKey ? "Alt-" : ""}${event.shiftKey ? "Shift-" : ""}${event.altKey && /^Key[A-Z]$/.test(event.code) ? event.code.slice(3).toLowerCase() : event.key.length === 1 ? event.key.toLowerCase() : event.key}`;
    const paused = view?.state === "stopped";
    const actions: Record<string, (() => void) | false> = {
      "Mod-1": () => toggle(beside.left, setLeft, "files"), "Mod-2": () => toggle(beside.left, setLeft, "tasks"), "Mod-3": () => toggle(beside.right, setRight, "agent"), "Mod-4": () => toggle(beside.right, setRight, "spec"), "Mod-5": () => toggle(bottom, openBottom, "debug"), "Mod-w": () => { if (open.active && !wide) open.close(open.active); }, "Mod-7": () => toggle(bottom, openBottom, "backlog"), "Mod-9": () => toggle(bottom, openBottom, "git"), "Mod-Shift-k": task.in_place && (() => setDialog("branches")),
      "Mod-k": () => setLeft("commit"), "Mod-Shift-f": () => setLeft("search"), "Mod-Shift-o": () => setDialog("quick"), "Mod-Shift-n": () => setDialog("quick"), "Alt-F12": () => toggle(bottom, setBottom, "terminal"), "Mod-Shift-F12": () => hideAll(), "Mod-Alt-r": () => setDialog("manage"),
      "Shift-F10": () => start(), "Shift-F9": () => { if (debuggable(config)) act("launch"); }, F9: paused && (() => act("continue")), F8: paused && (() => act("next")), F7: paused && (() => act("step_in")), "Shift-F8": paused && (() => act("step_out")), "Mod-F2": debugging && (() => act("stop")),
    };
    const action = actions[name];
    if (action) { event.preventDefault(); action(); }
  };
  useEffect(() => { 
    // The terminal swallows every key. Ctrl with a letter belongs to the shell (Ctrl+K cuts a line there):
    // take before it only what no shell uses, that is function keys, Cmd, and Ctrl with Shift or a digit.
    const inShell = (event: KeyboardEvent) => event.target instanceof Element && !!event.target.closest(".shell");
    const early = (event: KeyboardEvent) => {
      // Any other key parts two Shifts, also one that a menu or a card keeps for itself.
      if (event.key !== "Shift") shift.current = -Infinity;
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
  // Local history opens on the two sides of a conflict, when it is there to check how it was resolved.
  const [reviewed, setReviewed] = useState(false);
  const here = (): Place | null => { const place = handles.current.get(open.active)?.place(); return place ? { path: open.active, ...place } : null; };
  const refactor = (action: Refactoring) => {
    const place = here();
    if (!place || working) return;
    if (!refactorings(place.path).includes(action)) return;
    void Promise.all(open.tabs.map(open.flush)).then(() => setRefactoring({ action, place }));
  };
  const showAuthors = (path: string) => setAnnotated(annotated === path ? "" : path);
  /** The commit that wrote a line, next to the code it explains. */
  const showCommit = (path: string, { sha, author, time, summary }: BlameLine) => {
    setPast(path); setBottom("git");
    setCommit({ sha, author, date: new Date(Number(time) * 1000).toISOString(), subject: summary, merge: false, parents: [], refs: [] });
  };
  const commitOfLine = (path: string, line: number) => run(async () => {
    await open.flush(path);
    const written = (await api<BlameLine[]>(`tasks/${task.id}/blame/?path=${encodeURIComponent(path)}`))[line - 1];
    if (!written?.sha) throw new Error(t("Not committed yet"));
    showCommit(path, written);
  });
  const marginMenu = (path: string, line: number): MenuItem[] => {
    const written = annotated === path ? blame?.[line - 1] : undefined;
    return [
      { label: annotated === path ? t("Hide authors (Git Blame)") : t("Show authors (Git Blame)"), run: () => showAuthors(path) },
      ...(written?.sha ? [{ label: t("Open commit {0}", written.sha.slice(0, 7)), run: () => showCommit(path, written) }] : []),
      { label: t("File history"), run: () => fileAction("history", path) }, "-",
      { label: pointsOf(path).includes(line) ? t("Remove breakpoint") : t("Set breakpoint"), keys: "⌘F8", run: () => togglePoint(path, line) }, "-",
      { label: t("Line wrap"), on: wrap, run: () => setWrap(!wrap) },
    ];
  };
  const codeMenu = (path: string): MenuItem[] => {
    const act = (action: EditAction) => () => void run(async () => { await handles.current.get(path)?.edit(action); });
    const editing: MenuItem[] = working ? [] : [
      ...refactorings(path).map((action) => ({ label: `${refactorTitle(action)}…`, keys: SHORTCUTS[action], run: () => refactor(action) })),
      { label: t("Undo last refactoring"), run: () => void undoRefactoring() }, "-",
      ...(/\.(pyi?|[mc]?jsx?|tsx?|json|css|scss|html|md|ya?ml)$/.test(path) ? [{ label: t("Reformat file"), keys: "⌥⌘L", run: () => void run(async () => { await handles.current.get(path)?.reformat(); }) }] : []),
    ];
    return [
      { label: t("Go to definition"), keys: SHORTCUTS.definition, run: define }, { label: t("Find usages"), keys: SHORTCUTS.usages, run: usages }, "-", ...editing,
      { label: t("Local history"), run: () => fileAction("local", path) },
      { label: t("Toggle breakpoint"), keys: "⌘F8", run: () => { const place = here(); if (place) togglePoint(path, place.line); } }, { label: t("Ask the agent"), keys: "⌥↩", run: () => ask(open.active) }, "-",
      ...(working ? [] : [{ label: t("Cut"), keys: "⌘X", run: act("cut") }]), { label: t("Copy"), keys: "⌘C", run: act("copy") }, ...(working ? [] : [{ label: t("Paste"), keys: "⌘V", run: act("paste") }]),
    ];
  };
  const define = () => { const place = here(); if (place) void run(async () => { await open.flush(place.path); const found = await api<{ path: string; line: number }>(`tasks/${task.id}/definition/?path=${encodeURIComponent(place.path)}&line=${place.line}&column=${place.column}`); go(found.path, found.line); }); };
  const usages = () => {
    const place = here();
    if (!place) return;
    setFound(null); setBottom("usages");
    void run(async () => { await open.flush(place.path); setFound(await api<Usages>(`tasks/${task.id}/usages/?${new URLSearchParams({ path: place.path, line: String(place.line), column: String(place.column) })}`)); }).then((ok) => { if (!ok) setBottom(null); });
  };
  const undoRefactoring = () => run(async () => { await Promise.all(open.tabs.map(open.flush)); await api(`tasks/${task.id}/refactor/`, "POST", { action: "undo" }); await onRefresh(); }, t("Refactoring undone."));

  // --- file operations
  const [fixImports, setFixImports] = useState(true);
  const applyFile = () => {
    const { action, path, to } = fileDialog!;
    if (action === "rollback") { setFileDialog(null); void git("rollback", { paths: [path] }, t("Changes discarded.")); return; }
    void run(async () => {
      await open.flush(path);
      if (action === "rename" && open.unsavedAs(path)) throw new Error(t("{0} stays open: it is not saved yet.", path));
      await api(`tasks/${task.id}/files/`, "POST", action === "create" ? { action, path: to } : { action, path, to, imports: action === "rename" && fixImports });
      setFileDialog(null);
      if (action === "create") go(to);
      if (action === "rename") open.rename(path, to);  // before anything is waited for: what is typed meanwhile would be lost
      if (action === "delete") void open.close(path, false);
      await listing.reload();
    });
  };

  const buffer = open.buffers.get(open.active);
  const kind = previewKind(open.active);
  const lookOf = (path: string) => ({ media: "preview" as const, text: views[path] ?? (/\.(md|markdown|mmd|mermaid)$/i.test(path) ? "split" as const : "code" as const) })[previewKind(path) as string] ?? "code";

  // --- one open file: its tab, what is above the code, its preview
  const nodes = useRef(new Map<string, HTMLElement>());
  const nodeOf = (path: string) => {
    if (!nodes.current.has(path)) nodes.current.set(path, Object.assign(document.createElement("div"), { className: "slot" }));
    return nodes.current.get(path)!;
  };
  const pick = (path: string) => { open.pick(path); setTarget(null); };
  const two = open.files.aside.length > 0;
  const asideEntry = (path: string) => ({ label: two ? t("Move to the other side") : t("Open beside"), off: open.tabs.length < 2, run: () => open.move(path) });
  const tabMenu = (path: string): MenuItem[] => [asideEntry(path), "-", { label: t("Close tab"), run: () => open.close(path) }];
  const tabOf = (path: string) => { const unsaved = open.unsavedAs(path); return <>
    <FileIcon path={path} /><span className={`name ${status.get(path) ?? ""}`}>{path.split("/").pop()}</span>{unsaved && <span className="unsaved" title={unsaved} />}</>; };
  const related = (title: string, paths: string[]) => paths.length > 0 && <><b>{title}</b>{paths.map((path) => <button key={path} onClick={() => go(path)}>{path}</button>)}</>;
  const crumbsOf = (path: string, buffer: Buffer) => {
    const code = !buffer.deleted && previewKind(path) !== "media", look = lookOf(path);
    return <div className="crumbs"><span className="grow">{[...(task.in_place ? [] : [t("Task copy")]), ...path.split("/")].join(" › ")}</span>
      {buffer.uses.length + buffer.usedBy.length > 0 && <details className="related"><summary>{t("Linked modules")}</summary><div className="menu">{related(t("Uses"), buffer.uses)}{related(t("Used by"), buffer.usedBy)}</div></details>}
      {previewKind(path) === "text" && (["code", "split", "preview"] as const).map((item) => <button key={item} className="text" aria-pressed={look === item} onClick={() => setViews({ ...views, [path]: item })}>{{ code: t("Code"), split: t("Split"), preview: t("Preview") }[item]}</button>)}
      <button className="text" onClick={() => ask(path)} title={keys("⌥↩")}>{t("Ask the agent")}</button>
      {code && <button className="text" title={t("Who wrote each line")} aria-pressed={annotated === path} onClick={() => showAuthors(path)}>{t("Authors")}</button>}
      {code && <button className="text" aria-pressed={buffer.diff} onClick={() => open.toggleDiff(path)}>{t("Differences")}</button>}</div>;
  };
  const repository = task.in_place ? task.repository : null;
  const conflictIn = (path: string) => repository?.conflicts.includes(path) ? { operation: repository.operation, branch: task.branch } : null;
  const topOf = (path: string) => {
    const buffer = open.buffers.get(path);
    if (!buffer) return null;
    const version = (text: boolean) => conflictIn(path) && <OneVersion doing={conflictIn(path)!} path={path} text={text} busy={busy} onAct={git} onDelete={() => fileAction("delete", path)} />;
    if (buffer.error) return <>{version(false)}<p className="empty">{buffer.error}</p></>;
    return <>{crumbsOf(path, buffer)}
      {buffer.conflict && <div className="notice bad" role="alert"><span className="grow">{buffer.conflict === "unread" ? `${buffer.why} ${t("What you wrote is still here.")}` : t("The file changed on disk while you were editing it.")}</span><button onClick={() => buffer.conflict === "unread" ? setDiscarding(path) : void run(() => open.resolve(path, false))}>{buffer.conflict === "unread" ? t("Delete my text…") : t("Reload from disk")}</button><button onClick={() => run(() => open.resolve(path, true))}>{t("Keep my version")}</button></div>}
      {buffer.refused && unsavedIn(buffer) && !buffer.conflict && !working && task.gate.checks.state !== "running" && <div className="notice bad" role="alert"><span className="grow">{t("What you wrote is not saved. {0}", buffer.refused.message)}</span>{/* Only what the server decided stays: a passing failure is to be tried again. */}{buffer.refused.status === 409 && <button onClick={() => setDiscarding(path)}>{t("Delete my text…")}</button>}<button onClick={() => void open.retry(path)}>{t("Try again")}</button></div>}
      {/* As it was read from the disk: a choice made here takes the marks away before the server knows. */}
      {!buffer.deleted && !readConflicts(buffer.loaded.text.split("\n")).length && !/^<{7,} /m.test(buffer.loaded.text) && version(previewKind(path) !== "media")}</>;
  };
  const previewOf = (path: string) => {
    const buffer = open.buffers.get(path);
    return buffer && !buffer.error && !buffer.deleted && lookOf(path) !== "code" && <Preview key={path} taskId={task.id} path={path} text={buffer.text} version={task.gate.tree} dark={dark} onOpen={(to) => go(to)} />;
  };
  const editors = useRef<HTMLElement>(null), leftSide = useRef<HTMLDivElement>(null), rightSide = useRef<HTMLDivElement>(null);
  useRoom(task.id, two, narrow, editors, [
    { shown: right, put: (shown) => putRight(shown as Right | null), box: rightSide }, { shown: left, put: (shown) => putLeft(shown as Left | null), box: leftSide },
  ]);

  // --- the menus: everything that the windows and the shortcuts can do, in one place
  const text = !alone && !!buffer && !buffer.error && kind !== "media"; // what works on a file needs to see it
  const writable = text && !working && !buffer?.deleted;
  const edit = (action: EditAction) => () => void run(async () => { await handles.current.get(open.active)?.edit(action); });
  const pane = (key: Bottom, label: string, keys?: string) => ({ label, keys, on: bottom === key, run: () => toggle(bottom, openBottom, key) });
  const flow = (action: "next" | "step_in" | "step_out" | "continue", label: string, keys: string) => ({ label, keys, off: view?.state !== "stopped", run: () => act(action) });
  const possible = writable ? refactorings(open.active) : [];
  const menus: Menu[] = [
    { title: t("File"), items: [
      { label: t("Add project…"), run: general.project }, { label: t("New file…"), off: working, run: () => fileAction("create", open.active.split("/").slice(0, -1).concat("").join("/")) }, { label: t("New task…"), run: onNew }, "-",
      { label: t("Local file history"), off: !text, run: () => fileAction("local", open.active) }, { label: t("Recently deleted files"), run: () => setDialog("deleted") }, { label: t("Close tab"), keys: "⌘W", off: !open.active || alone, run: () => open.close(open.active) }, { label: t("Close all tabs"), off: !open.tabs.length, run: () => open.tabs.forEach((path) => open.close(path)) }, "-",
      { label: t("Project settings…"), run: general.settings }, { label: t("Model connections…"), run: general.models }, ...(system?.ide ? [{ label: t("Open in external IDE"), run: () => void run(() => api(`tasks/${task.id}/open-ide/`, "POST")) }] : []), "-",
      { label: task.in_place ? t("Delete the conversation…") : t("Delete task…"), run: () => setDialog("delete") }, { label: t("Sign out"), run: general.logout }] },
    { title: t("Edit|menu"), items: [
      { label: t("Undo"), keys: "⌘Z", off: !writable, run: edit("undo") }, { label: t("Redo"), keys: "⇧⌘Z", off: !writable, run: edit("redo") }, "-",
      { label: t("Cut"), keys: "⌘X", off: !writable, run: edit("cut") }, { label: t("Copy"), keys: "⌘C", off: !text, run: edit("copy") }, { label: t("Paste"), keys: "⌘V", off: !writable, run: edit("paste") }, { label: t("Select all"), keys: "⌘A", off: !text, run: edit("selectAll") }, "-",
      { label: t("Find and replace in file"), keys: "⌘F", off: !text, run: edit("find") }, { label: t("Find in files"), keys: "⇧⌘F", run: () => setLeft("search") }] },
    { title: t("View"), items: [
      { label: t("Project"), keys: "⌘1", on: beside.left === "files", run: () => toggle(beside.left, setLeft, "files") }, { label: t("Commit"), keys: "⌘K", on: beside.left === "commit", run: () => toggle(beside.left, setLeft, "commit") }, { label: t("Task"), keys: "⌘2", on: beside.left === "tasks", run: () => toggle(beside.left, setLeft, "tasks") }, { label: t("Endpoints"), on: beside.left === "endpoints", run: () => toggle(beside.left, setLeft, "endpoints") }, "-",
      { label: TITLES.agent, keys: "⌘3", on: beside.right === "agent", run: () => toggle(beside.right, setRight, "agent") }, { label: t("Expand the conversation"), on: wide, off: !open.tabs.length, run: () => { setRight("agent"); setWide(!wide); } }, { label: t("Spec Kit"), keys: "⌘4", on: beside.right === "spec", run: () => toggle(beside.right, setRight, "spec") }, { label: t("Plan"), on: beside.right === "plan", run: () => toggle(beside.right, setRight, "plan") }, { label: t("Subagents"), on: beside.right === "team", run: () => toggle(beside.right, setRight, "team") }, "-",
      { ...asideEntry(open.active), off: open.tabs.length < 2 || alone }, "-", pane("backlog", t("Backlog"), "⌘7"), pane("terminal", t("Terminal"), "⌥F12"), pane("git", t("Git"), "⌘9"), pane("debug", t("Debug"), "⌘5"), pane("checks", t("Checks")), pane("evidence", t("Evidence")), pane("database", t("Database")), pane("run", t("Docker")), pane("kubernetes", t("Kubernetes")), "-",
      { label: t("Hide all windows"), keys: "⇧⌘F12", run: hideAll }, { label: dark ? t("Light theme") : t("Dark theme"), run: general.theme }] },
    { title: t("Navigate"), items: [
      { label: t("Go to file…"), keys: "⇧⇧", run: () => setDialog("quick") }, { label: t("Go to line…"), keys: "⌘L", off: !text, run: edit("line") }, { label: t("Go to definition"), keys: SHORTCUTS.definition, off: !text, run: () => define() }, { label: t("Find usages"), keys: SHORTCUTS.usages, off: !text, run: usages }, { label: t("Next problem"), keys: "F2", off: !text, run: edit("problem") }] },
    { title: t("Code"), items: [
      { label: t("Reformat file"), keys: "⌥⌘L", off: !writable, run: () => void run(async () => { await handles.current.get(open.active)?.reformat(); }) }, { label: t("Comment or uncomment"), keys: "⌘/", off: !writable, run: edit("comment") }, "-",
      { label: t("Changes since last commit"), on: !!buffer?.diff, off: !text || !!buffer?.deleted, run: () => open.toggleDiff(open.active) }, { label: t("Line authors"), on: annotated === open.active && !!open.active, off: !text, run: () => showAuthors(open.active) }, { label: t("Commit of this line"), off: !text, run: () => { const place = here(); if (place) void commitOfLine(place.path, place.line); } }, { label: t("Line wrap"), on: wrap, run: () => setWrap(!wrap) }, "-",
      { label: t("Ask the agent"), keys: "⌥↩", off: !text, run: () => ask(open.active) }] },
    { title: t("Refactor"), items: [
      ...(["rename", "extract_variable", "extract_function", "inline", "move", "signature", "imports"] as Refactoring[]).map((action) => ({ label: `${refactorTitle(action)}…`, keys: SHORTCUTS[action], off: !possible.includes(action), run: () => refactor(action) })), "-",
      { label: t("Undo last refactoring"), off: working, run: () => void undoRefactoring() }] },
    { title: t("Run"), items: [
      { label: config ? t("Run “{0}”", config.name) : t("Run…"), keys: "⇧F10", run: () => start() }, { label: config ? t("Debug “{0}”", config.name) : t("Debug…"), keys: "⇧F9", off: debugging || !debuggable(config), run: () => act("launch") }, { label: t("Stop"), keys: "⌘F2", off: !debugging, run: () => act("stop") }, "-",
      flow("continue", t("Resume"), "F9"), flow("next", t("Step over"), "F8"), flow("step_in", t("Step into"), "F7"), flow("step_out", t("Step out"), "⇧F8"), { label: t("Toggle breakpoint"), off: !text, run: () => { const place = here(); if (place) togglePoint(open.active, place.line); } }, "-",
      { label: t("Run checks"), off: working || task.gate.checks.state === "none", run: () => { setBottom("checks"); void run(() => api(`tasks/${task.id}/checks/run/`, "POST")); } }, { label: t("Edit configurations…"), run: () => setDialog("configs") }] },
    { title: t("Git"), items: [
      ...(task.in_place ? [] : [{ label: t("Branches, merges and stashes are made from the project folder"), off: true, note: "git-of-a-copy", run: () => undefined }]),
      { label: t("Commit…"), keys: "⌘K", run: () => setLeft("commit") }, ...(task.in_place ? [{ label: t("Push…"), keys: "⇧⌘K", run: () => setDialog("branches") }] : []), { label: t("Pull"), off: !task.repository?.upstream || working, run: () => void git("pull", {}, t("Branch updated.")) }, "-",
      ...(task.in_place ? [{ label: t("Branch…"), run: () => setDialog("branches") }, { label: t("Merge…"), off: onNoBranch(task), run: () => setDialog("merge") }, { label: t("Stash…"), run: () => setDialog("stash") }] : []), ...(task.gitlab && task.branch !== project.base_branch ? [{ label: t("Open merge request…"), run: () => setDialog("request") }] : []), { label: t("Next conflict"), off: !text || !conflictIn(open.active), run: edit("conflict") }, { label: t("Git window"), run: () => openBottom("git") }, { label: t("File history"), off: !text, run: () => fileAction("history", open.active) }, { label: t("Discard file changes…"), off: !task.in_place || !status.has(open.active) || working || wide, run: () => fileAction("rollback", open.active) }] },
    { title: t("Tools"), items: [
      { label: t("manage.py commands…"), keys: "⌥⌘R", run: () => setDialog("manage") }, pane("http", t("HTTP client")), pane("database", t("Database")), pane("run", t("Docker")), pane("kubernetes", t("Kubernetes"))] },
    { title: t("Help"), items: [{ label: t("Keyboard shortcuts"), run: () => setDialog("keys") }] },
  ];
  const commands = menus.flatMap((menu) => menu.items.flatMap((item) => item === "-" || !item.keys ? [] : [{ menu: menu.title, ...item }]));

  const twoRows = useNarrow(700), onlyIcon = useNarrow(400);
  const hints = <div className="hints"><p>{t("Go to file")} <kbd>{keys("⇧⇧")}</kbd></p><p>{t("Find in files")} <kbd>{keys("⇧⌘F")}</kbd></p><p>{t("Commit")} <kbd>{keys("⌘K")}</kbd></p><p>{TITLES.agent} <kbd>{keys("⌘3")}</kbd></p><p>{t("Terminal")} <kbd>{keys("⌥F12")}</kbd></p><p className="muted">{t("Double-click a file to open it")}</p></div>;
  const olderProps = { path: older, locked: working, onClose: () => { setOlder(""); setReviewed(false); }, onRestored: async () => { await onRefresh(); await listing.reload(); } };
  const agentState = !working || beside.right === "agent" ? "" : task.approvals.length ? t("The agent is waiting for you") : t("Agent working");
  // In two rows the sentence gives its place to a sign on the button: the button says it.
  const said = (...parts: (string | number)[]) => [...parts, twoRows && agentState].filter(Boolean).join(", ");
  // What runs. On a narrow window it is the second row of the bar, here and for who moves with Tab, and the state of the agent goes on the button to press.
  const running = <>
    <span className="grow" />
    {!twoRows && agentState && <span className="pulse">{agentState}</span>}
    <RunControls project={project} config={config} busy={busy} debugging={debugging} onPick={setPicked} onEdit={() => setDialog("configs")} onStart={() => start()} onDebug={() => act("launch")} onStop={() => act("stop")} />
  </>;
  return (
    <div className="ide">
      <div className="top"><MenuBar menus={menus} /><header className="bar">
        {projects}
        <button id="new-task" title={onlyIcon ? t("New task") : undefined} onClick={onNew}><Icon name="plus" /><span className={onlyIcon ? "said" : undefined}>{t("New task")}</span></button>
        {!twoRows && running}
        <button className="icon" title={said(t("Conversation ({0})", keys("⌘3")))} aria-label={said(TITLES.agent, task.approvals.length)} aria-pressed={!!beside.right} onClick={() => setRight(beside.right ? null : "agent")}><Icon name="panel" />{task.approvals.length > 0 ? <span className="badge">{task.approvals.length}</span> : twoRows && agentState && <span className="badge at-work" />}</button>
        {menu}
        {twoRows && running}
      </header></div>
      {notice}
      {task.in_place && <Unfinished key={task.id} task={task} busy={busy} asking={providers.length > 0} onOpen={(path) => go(path)} onReview={(path) => { setReviewed(true); setOlder(path); }} onAct={git} onAsk={askFor} />}
      <div className="work">
        <Strip left={beside.left} bottom={bottom} onLeft={setLeft} onBottom={openBottom} changed={changedText(changes.length, task.in_place)} badges={{ commit: task.gate.changed ? changes.length : 0, tasks: waiting, checks: task.gate.checks.failed }} />
        <div className="center">
          <div hidden={tall} className={`upper ${alone ? "talking" : ""}`}>
            {left && <><div ref={leftSide} className="side" style={{ width: size.left }}>{left === "files" ? <Files title={leftTitle} onHide={() => setLeft(null)} name={project.name} files={files} status={status} active={open.active} locked={working} onOpen={(path) => go(path)} revertible={task.in_place} onAction={fileAction} onAside={(path) => { open.aside(path); setWide(false); setTarget(null); }} /> : <Window title={leftTitle} onHide={() => setLeft(null)}>
              {left === "commit" && <Commit task={task} base={project.base_branch} files={changes} reading={reading} problem={diff.error} onRefresh={async () => { await onRefresh(); await diff.reload(); }} providers={providers} unsaved={open.unsaved} onOpen={(path) => go(path, undefined, true)} onChecks={() => setBottom("checks")} onMerge={mergeInFolder} />}
              {left === "tasks" && tree}
              {left === "search" && <Search taskId={task.id} wanted={wanted} onWanted={setWanted} onOpen={go} />}
              {left === "endpoints" && <Endpoints key={project.interpreter} task={task} onChoose={general.interpreter} onOpen={go} onRequest={(item, method) => { setRequest(forRoute(request, method, item.route)); setBottom("http"); }} />}
            </Window>}</div><Splitter axis="x" label={t("Width of {0}", leftTitle)} min={180} max={700} onSize={(left) => setSize({ ...size, left })} onReset={() => setSize({ ...size, left: SIZES.left })} /></>}
            <main className="editors" ref={editors}>
              {open.tabs.length > 0 && <Halves open={open.files} nodeOf={nodeOf} tab={tabOf} top={topOf} after={previewOf} onPick={pick} onClose={(path) => open.close(path)} onMenu={(x, y, path) => setMenuAt({ x, y, items: tabMenu(path) })} />}
              {open.tabs.map((path) => { const b = open.buffers.get(path); return b && !b.error && previewKind(path) !== "media" ? createPortal(
                <Editor taskId={task.id} path={path} conflict={conflictIn(path)} version={task.gate.tree} loaded={b.loaded} behind={open.behind} original={b.diff ? b.original : null} dark={dark} readOnly={working || b.deleted} working={path === open.active} visible={(path === open.active || path === open.files.other) && lookOf(path) !== "preview"} target={target?.path === path ? target : null}
                  blame={annotated === path ? blame : null} breakpoints={pointsOf(path)} stoppedAt={current?.path === path ? current.line : null} comments={task.comments.filter((c) => c.path === path && c.state !== "resolved")}
                  renderComment={(comment) => <Note comment={comment} task={task} />} renderDraft={(draft, onChange, onClose) => <Draft task={task} path={path} draft={draft} onChange={onChange} onClose={onClose} />}
                  onChange={(text) => open.change(path, text)} onBlur={() => void open.flush(path)} onToggle={(line) => togglePoint(path, line)} onPointsMoved={(lines) => keepPoints(path, lines)} onAuthor={(line) => { const written = blame?.[line - 1]; if (written?.sha) showCommit(path, written); }} onCursor={(line, column) => setCursors((old) => ({ ...old, [path]: `${line}:${column}` }))} onTest={(name, withDebug) => runTest(path, name, withDebug)} onAsk={() => ask(path)} onFormat={() => void run(async () => { await handles.current.get(path)?.reformat(); })} onRefactor={refactor} onUsages={usages} onMenu={(x, y) => setMenuAt({ x, y, items: codeMenu(path) })} onMargin={(x, y, line) => setMenuAt({ x, y, items: marginMenu(path, line) })} wrap={wrap}
                  onDefinition={(line, column) => run(async () => { await open.flush(path); const found = await api<{ path: string; line: number }>(`tasks/${task.id}/definition/?path=${encodeURIComponent(path)}&line=${line}&column=${column}`); go(found.path, found.line); })}
                  handle={(handle) => { if (handle) handles.current.set(path, handle); else handles.current.delete(path); }} />, nodeOf(path), path) : null; })}
              {!open.tabs.length && !alone && hints}
            </main>
            {right && <>{!alone && <Splitter axis="x" label={t("Width of {0}", TITLES[right])} min={260} max={900} before {...(right === "agent" ? { onSize: setTalkWidth, onReset: () => setTalkWidth(null) } : { onSize: (right: number) => setSize({ ...size, right }), onReset: () => setSize({ ...size, right: SIZES.right }) })} />}<div ref={rightSide} className={`side ${right === "agent" && !talkWidth ? "free" : ""}`} style={{ width: right !== "agent" ? size.right : talkWidth ?? undefined }}><Talk task={task} files={files} tasks={tasks} providers={providers} agents={agents} dark={dark} shown={right} onShow={setRight} wide={open.tabs.length ? wide : undefined} onWide={setWide} draft={message} setDraft={setMessage} file={open.active} onAsk={askFor} onOpen={go} onPick={onPick} onNew={onNew} onConnections={general.models} /></div></>}
          </div>
          {bottom && <>{!tall && <Splitter axis="y" label={t("Height of {0}", TITLES[bottom])} min={120} max={innerHeight - 220} before onSize={(bottom) => setSize({ ...size, bottom })} onReset={() => setSize({ ...size, bottom: SIZES.bottom })} />}<div className={`under ${tall ? "tall" : ""}`} style={{ height: tall ? undefined : size.bottom }}><Window title={TITLES[bottom]} onHide={() => openBottom(null)}
            extra={spacious(bottom) && <button className="icon expand" title={tall ? t("Move back below") : t("Expand")} aria-label={bottom === "git" ? t("Expand the window of git") : t("Expand the backlog")} aria-pressed={tall} onClick={() => setLarge(!tall)}><Icon name="expand" /></button>}>
            {bottom === "terminal" && <Terminals task={task} command={command} onSent={() => setCommand(null)} />}
            {bottom === "database" && <DatabaseWindow taskId={task.id} projectId={project.id} onChoose={general.interpreter} interpreter={project.interpreter} dark={dark} onAsk={askFor} onMigrate={() => { setAsked("migrate"); setDialog("manage"); }} />}
            {bottom === "usages" && <UsageList found={found} onOpen={(path, line) => go(path, line)} />}
            {bottom === "backlog" && <Backlog project={project} />}
            {bottom === "git" && <History task={task} path={past} chosen={commit} onTaken={() => setCommit(null)} onPath={setPast} onOpen={(path) => go(path)} onAct={git} tall={tall} onBranch={onBranch} onPush={() => gitAction("push", {})} onNew={startFrom} onStash={() => setDialog("stash")} changed={changes.length} unread={!!diff.error} onCommit={() => setLeft("commit")} />}
            {bottom === "debug" && <Debugger taskId={task.id} project={project} command={config ? `${config.type === "python" ? "python " : ""}${config.command}` : ""} view={view} frame={frame} onAction={act} onFrame={pickFrame} />}
            {bottom === "run" && <div className="window-body"><Docker task={task} onShell={shell} /></div>}
            {bottom === "kubernetes" && <div className="window-body"><Kubernetes task={task} onOpen={(path) => go(path)} /></div>}
            {bottom === "checks" && <div className="window-body"><Checks task={task} onSettings={onProject} /></div>}
            {bottom === "evidence" && <div className="window-body"><EvidenceList task={task} /></div>}
            {bottom === "http" && <div className="window-body"><HttpClient taskId={task.id} request={request} setRequest={setRequest} /></div>}
          </Window></div></>}
        </div>
      </div>
      <footer className="status">
        <button className="branch" title={task.in_place ? t("Folder branch") : t("Task branch")} onClick={() => task.in_place ? setDialog("branches") : openBottom("git")}><Icon name="branch" /><span>{task.branch}</span>{task.repository && task.repository.behind > 0 && <small>↓{task.repository.behind}</small>}{task.repository && task.repository.upstream && task.repository.ahead > 0 && <small>↑{task.repository.ahead}</small>}</button>
        <button className={["passed", "none"].includes(task.gate.checks.state) ? "" : "warn"} onClick={() => setBottom("checks")}>{checkText(task.gate.checks)}</button><span className="grow" />
        {open.unsaved && <span className="save-state">{open.unsaved}</span>}<button className="wide" title={t("Project interpreter")} onClick={onProject}>{project.interpreter === LOCAL ? t("Local Python") : project.interpreter.replace(/^compose:/, t("Compose: ")).replace(/^image:/, t("Docker: "))}</button>{buffer && <span className="cursor">{cursors[open.active]}</span>}{!online ? <span>{t("Connection lost. Retrying…")}</span> : !HERE && <span>{t("Sessions on {0}", system?.host ?? "…")}</span>}
      </footer>
      {refactoring && <RefactorDialog taskId={task.id} {...refactoring} files={files} onClose={() => setRefactoring(null)} onDone={async (text) => { setRefactoring(null); await run(onRefresh, text); }} />}
      {menuAt && <ContextMenu at={menuAt} items={menuAt.items} onClose={closeMenu} />}
      {older && (reviewed ? <ReadAgain task={task} {...olderProps} /> : <LocalHistory taskId={task.id} {...olderProps} />)}
      {dialog === "deleted" && <Deleted taskId={task.id} onClose={() => setDialog(null)} onPick={(path) => { setDialog(null); setOlder(path); }} />}
      {dialog === "stash" && task.in_place && <StashDialog task={task} onClose={() => setDialog(null)} onPush={() => gitAction("push", {})} onAct={onBranch} />}
      {(dialog === "branches" || dialog === "merge") && task.in_place && <Branches about={dialog} task={task} from={asked} onNew={startFrom} onStash={() => { setDialog("stash"); setAsked(null); }} onClose={shut} onPush={() => gitAction("push", {})} onAct={onBranch} />}
      {dialog === "create" && task.in_place && <NewBranch task={task} from={asked ?? ""} onStash={() => { setDialog("stash"); setAsked(null); }} onClose={shut} onPush={() => gitAction("push", {})} onAct={onBranch} />}
      {dialog === "request" && <MergeRequest task={task} onClose={() => setDialog(null)} />}
      {dialog === "quick" && <QuickOpen files={listing.data} problem={listing.error} onOpen={(path) => go(path)} onSearch={(text) => { setWanted(text); setLeft("search"); }} onClose={() => setDialog(null)} />}
      {lacking && <CannotStart projectId={project.id} text={lacking.text} onClose={() => setLacking(null)} onChoose={() => { setLacking(null); if (lacking.own) setDialog("place"); else general.interpreter(); }} />}
      {(dialog === "configs" || dialog === "place") && <RunConfigs project={project} selected={config?.name ?? ""} onPlace={dialog === "place"} onClose={() => setDialog(null)} onSaved={(name) => { setPicked(name); onProjectChange(); setDialog(null); }} />}
      {dialog === "keys" && <Dialog title={t("Keyboard shortcuts")} onClose={() => setDialog(null)}><ul className="keys">{commands.map((item) => <li key={`${item.menu}-${item.label}`}><span>{item.label}</span><kbd>{keys(item.keys!)}</kbd></li>)}</ul><p className="muted">{t("In the editor, Tab indents. To leave it with the keyboard: Esc, then Tab.")}</p>{!MAC && <p className="muted">{t("In the terminal, Ctrl plus a letter goes to the shell: to use these shortcuts, return to the editor first.")}</p>}</Dialog>}
      {dialog === "manage" && <ManageDialog task={task} onChoose={() => { shut(); general.interpreter(); }} asked={asked ?? ""} onRun={(command) => start(python("manage.py", `manage.py ${command}`))} onClose={shut} />}
      {discarding && <Confirm title={t("Delete what you wrote?")} text={t("What you wrote in {0} is only here: it is not on the disk.", discarding)} action={t("Delete my text")} onClose={() => setDiscarding(null)} onYes={() => { void open.close(discarding, false); setDiscarding(null); }} />}
      {dialog === "delete" && <Confirm busy={busy} title={task.in_place ? t("Delete the conversation?") : t("Delete the task?")} action={task.in_place ? t("Delete the conversation") : t("Delete task")} onClose={() => setDialog(null)} text={task.in_place ? t("The conversation with the agent will be lost. Your files and branches stay as they are.") : t("The conversation and the uncommitted changes will be lost.{0}", task.gate.committed || task.commit_sha ? t(" The branch {0} stays in the repository with its commits.", task.branch) : "")}
        onYes={() => run(() => api(`tasks/${task.id}/`, "DELETE"), t("Task deleted.")).then((ok) => { if (!ok) return; forgetBuffers(task.id); setDialog(null); onPick(null); })} />}
      {fileDialog?.action === "delete" && <Confirm busy={busy} title={t("Delete the file?")} text={fileDialog.path} action={t("Delete")} onYes={applyFile} onClose={() => setFileDialog(null)} />}
      {fileDialog?.action === "rollback" && <Confirm title={t("Discard the changes?")} text={t("{0} goes back to how it was in the last commit. If it is a new file, it is deleted.", fileDialog.path)} action={t("Discard changes")} onYes={applyFile} onClose={() => setFileDialog(null)} />}
      {fileDialog && ["create", "rename"].includes(fileDialog.action) && <Dialog title={fileDialog.action === "create" ? t("New file") : t("Rename or move")} onClose={() => setFileDialog(null)}>
        <form onSubmit={(e) => { e.preventDefault(); applyFile(); }}><Field label={t("Path in the project")}><input id="file-path" className="mono" autoFocus required value={fileDialog.to} onChange={(e) => setFileDialog({ ...fileDialog, to: e.target.value })} /></Field>{fileDialog.action === "rename" && refactorings(fileDialog.path).length > 1 && <label className="check"><input type="checkbox" checked={fixImports} onChange={(e) => setFixImports(e.target.checked)} /> {t("Fix imports in other files")}</label>}<button className="primary" disabled={busy}>{fileDialog.action === "create" ? t("Create") : t("Rename")}</button></form></Dialog>}
    </div>
  );
}
