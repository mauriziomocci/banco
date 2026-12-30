import { type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
import { type Project, type Task, type TaskItem, api, titleOf, useResource } from "./api";
import { t } from "./i18n";
import { Icon } from "./icons";
import { ContextMenu } from "./menubar";
import { Request } from "./review";
import { Dialog, Field, moveInTree, useAction, useStored } from "./ui";
import { waitingTasks } from "./waiting";

/** What a state says in the tree, and the colour of its dot. The others have nothing to say. */
const STATES: Record<string, [string, string]> = {
  approval: [t("Waiting for you"), "warn"], plan: [t("Plan to approve"), "warn"],
  queued: [t("Queued"), "info"], working: [t("Working"), "info"], checking: [t("Checks running"), "info"],
  failed: [t("Error"), "bad"], checks_failed: [t("Check failed"), "bad"], missing: [t("Worktree missing"), "bad"],
  review: [t("To review"), "new"], comments: [t("Open comments"), "new"],
};

type Row = { key: string; title: string; depth: number; open?: boolean; task?: TaskItem; word: string; tone: string };

/** The rows in sight. A task put away leaves its place to what came from it. */
function useRows(projects: Project[], tasks: TaskItem[], current: number | null) {
  const [choices, setChoices] = useStored<Record<string, boolean>>("banco-tree", {});
  const byId = new Map(tasks.map((item) => [item.id, item]));
  const above = (item: TaskItem): TaskItem | undefined => { const next = byId.get(item.parent ?? item.lead ?? 0); return next?.archived ? above(next) : next; };
  const active = tasks.filter((item) => !item.archived), away = tasks.filter((item) => item.archived);
  const mine = byId.get(current ?? 0)?.project;
  // The project one works in opens by itself, and stays open when one goes to another.
  useEffect(() => { if (mine) setChoices((old) => ({ [`project-${mine}`]: true, ...old })); }, [mine, setChoices]);
  const rows: Row[] = [];
  const add = (items: TaskItem[], depth: number) => items.forEach((task) => {
    const inner = task.archived ? [] : active.filter((item) => above(item) === task);
    const key = `task-${task.id}`, open = inner.length ? choices[key] ?? true : undefined, [word, tone] = STATES[task.state] ?? ["", ""];
    rows.push({ key, title: titleOf(task), depth, open, task, word, tone });
    if (open) add(inner, depth + 1);
  });
  for (const project of projects) {
    const inner = active.filter((item) => item.project === project.id), key = `project-${project.id}`;
    const open = choices[key] ?? project.id === mine, waits = !open && waitingTasks(inner).length > 0;
    rows.push({ key, title: project.name, depth: 1, open, word: waits ? STATES.approval[0] : "", tone: waits ? "warn" : "" });
    if (open) add(inner.filter((item) => !above(item)), 2);
  }
  if (away.length) {
    const open = choices.archive ?? false;
    rows.push({ key: "archive", title: t("Archived ({0})", away.length), depth: 1, open, word: "", tone: "" });
    if (open) add(away, 2);
  }
  return { rows, toggle: (row: Row) => setChoices((old) => ({ ...old, [row.key]: !row.open })) };
}

/** Answers without leaving the task one is in. */
function Waiting({ projects, tasks, onPick }: { projects: Project[]; tasks: TaskItem[]; onPick: (id: number) => void }) {
  const [open, setOpen] = useState(false);
  const first = tasks[0];
  // A permission is answered from here; a plan is read in its conversation.
  const plan = first?.state === "plan";
  const { data: task } = useResource<Task>(open && first && !plan ? `tasks/${first.id}/` : null, (e) => e.type === "task" && e.task === first?.id);
  if (!first) return null;
  return (
    <section className="waiting" aria-label={t("Waiting for you")}>
      <div className="row"><span className="grow">{tasks.length === 1 ? t("1 task is waiting for you") : t("{0} tasks are waiting for you", tasks.length)}</span>
        {plan ? <button onClick={() => onPick(first.id)}>{t("Open")}</button> : <button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t("Close") : t("Answer")}</button>}</div>
      {open && !plan && task && <><p className="muted">{projects.find((item) => item.id === task.project)?.name} › {titleOf(task)}</p>{task.approvals.slice(0, 1).map((approval) => <Request key={approval.id} approval={approval} task={task} />)}</>}
    </section>
  );
}

function Rename({ task, onClose }: { task: TaskItem; onClose: () => void }) {
  const { busy, run } = useAction();
  const [title, setTitle] = useState(task.title);
  return (
    <Dialog title={t("Rename the task")} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void run(() => api(`tasks/${task.id}/`, "PATCH", { title })).then((done) => { if (done) onClose(); }); }}>
        <Field label={t("Title")}><input id="title" required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        <div className="row"><button className="primary" disabled={busy || !title.trim()}>{t("Rename")}</button></div>
      </form>
    </Dialog>
  );
}

/** Every conversation of every project: which one is open, who works, who waits, and the ones put away. */
export function TaskTree({ projects, tasks, current, held, onPick, onNew }: {
  projects: Project[]; tasks: TaskItem[]; current: number | null; held: RefObject<boolean>; onPick: (id: number) => void; onNew: (origin?: TaskItem) => void;
}) {
  const { run } = useAction();
  // Opening a task builds this window again: whoever moves with the keys goes on from here.
  const place = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (held.current) place.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
    held.current = false;
  }, [held]);
  const { rows, toggle } = useRows(projects, tasks, current);
  const [focused, setFocused] = useState(`task-${current}`);
  const [menu, setMenu] = useState<{ x: number; y: number; task: TaskItem } | null>(null);
  const [renaming, setRenaming] = useState<TaskItem | null>(null);
  const stop = rows.some((row) => row.key === focused) ? focused : rows[0]?.key;
  const activate = (row: Row) => row.task ? onPick(row.task.id) : toggle(row);
  const show = (task: TaskItem, element: Element) => { const { left, bottom } = element.getBoundingClientRect(); setMenu({ x: left, y: bottom, task }); };
  const archive = (task: TaskItem, archived: boolean) => run(() => api(`tasks/${task.id}/`, "PATCH", { archived }), archived ? t("Task archived. Its files and its branch stay.") : t("Task brought back."));
  const busy = (task: TaskItem) => ["approval", "queued", "working", "checking"].includes(task.state);
  const name = (row: Row): ReactNode => <span className="name"><b>{row.title}</b>{row.word && <small className={row.tone}>{row.word}</small>}</span>;
  return (
    <div className="window-body tasks">
      <Waiting projects={projects} tasks={waitingTasks(tasks, current)} onPick={onPick} />
      <div className="forest" role="tree" ref={place} aria-label={t("Task")} onKeyDown={(event) => {
        const row = rows.find((item) => item.key === stop);
        if (event.target !== event.currentTarget.querySelector(`[data-key="${stop}"]`)) return;
        if (event.key === "ContextMenu" && row?.task && !row.task.in_place) { event.preventDefault(); show(row.task, event.target as Element); return; }
        moveInTree(event, rows, row, { toggle, activate: (chosen) => { held.current = !!chosen.task && chosen.task.id !== current; activate(chosen); }, select: (next) => { setFocused(next.key); event.currentTarget.querySelector<HTMLElement>(`[data-key="${next.key}"]`)?.focus(); } });
      }}>
        {rows.map((row) => (
          <div key={row.key} data-key={row.key} role="treeitem" className={row.task ? "" : "group"} title={row.title} tabIndex={row.key === stop ? 0 : -1} aria-level={row.depth} aria-expanded={row.open} aria-selected={!!row.task && row.task.id === current}
            style={{ paddingLeft: 8 + Math.max(0, Math.min(row.depth, 5) - 2) * 20 }} onFocus={() => setFocused(row.key)} onClick={() => activate(row)}
            onContextMenu={(event) => { if (row.task && !row.task.in_place) { event.preventDefault(); setMenu({ x: event.clientX, y: event.clientY, task: row.task }); } }}>
            {name(row)}
            {row.open !== undefined && <span className={`arrow ${row.open ? "open" : ""}`} onClick={(event) => { event.stopPropagation(); toggle(row); }}><Icon name="chevron" /></span>}
            <span className="grow" />
            {row.task && !row.task.in_place && <button className="icon more" tabIndex={row.key === stop ? 0 : -1} aria-haspopup="menu" title={t("Actions")} aria-label={t("Actions on {0}", row.title)} onClick={(event) => { event.stopPropagation(); show(row.task!, event.currentTarget); }}><Icon name="more" /></button>}
            {row.tone && <i className={`light ${row.tone}`} />}
          </div>
        ))}
      </div>
      {menu && <ContextMenu at={menu} onClose={() => setMenu(null)} items={[
        { label: t("Open"), run: () => onPick(menu.task.id) },
        { label: t("New task from here…"), run: () => onNew(menu.task) },
        { label: t("Rename…"), run: () => setRenaming(menu.task) },
        menu.task.archived ? { label: t("Bring back"), run: () => void archive(menu.task, false) }
          : { label: busy(menu.task) ? t("Archive: first it finishes, or you answer") : t("Archive"), off: busy(menu.task), run: () => void archive(menu.task, true) },
      ]} />}
      {renaming && <Rename task={renaming} onClose={() => setRenaming(null)} />}
    </div>
  );
}
