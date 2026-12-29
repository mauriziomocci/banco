import { type ReactNode, useEffect, useRef, useState } from "react";
import { type Project, type TaskItem, type WorkState, useResource } from "./api";
import { type Board, COLUMNS, type Face, epicKey, facesOf } from "./board";
import { ItemCard, NewItem } from "./card";
import { EpicCard } from "./epiccard";
import { t } from "./i18n";
import { Lanes } from "./lanes";
import { LineCard, LostCard } from "./linecard";
import type { Job } from "./request";
import type { Goal } from "./sheet";

const TINTS = ["purple", "teal", "orange", "blue", "yellow"];

function Nothing({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return <div className="none"><h3>{title}</h3><p>{text}</p><div className="row">{children}</div></div>;
}

function useBoard(project: Project, tasks: TaskItem[]) {
  const board = useResource<Board>(`projects/${project.id}/backlog/`, (event) => event.type === "tasks");
  const { reload } = board;
  // The files change under the board: read them again when a turn starts or ends, and when the user comes back.
  const turns = tasks.map((task) => `${task.id} ${task.state}`).join();
  const seen = useRef(turns);
  useEffect(() => { if (seen.current !== turns) { seen.current = turns; void reload(); } }, [turns, reload]);
  useEffect(() => { const look = () => void reload(); window.addEventListener("focus", look); return () => window.removeEventListener("focus", look); }, [reload]);
  return board;
}

/** The work of a project in six columns: the items written by hand and the epics of Spec Kit. `start` is what to do when there is none, `onJob` begins an item by hand, `onGo` leads to the place of the work, `onModels` to the first model when there is none. */
export function Backlog({ project, tasks, start, onJob, onGo, onModels }: { project: Project; tasks: TaskItem[]; start: ReactNode; onJob: (job: Job) => void; onGo: (goal: Goal) => void; onModels?: () => void }) {
  const { data, error, reload } = useBoard(project, tasks);
  const [wanted, setWanted] = useState("");
  const [only, setOnly] = useState("");
  const [column, setColumn] = useState<WorkState>("todo");
  const [writing, setWriting] = useState(false);
  const [open, setOpen] = useState("");
  const last = useRef<Face>(undefined);
  const from = useRef("");
  const root = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  // From a card one goes to its epic and to others: the keyboard comes back to the first, or to the search if it is not on the board any more.
  useEffect(() => {
    if (open) { from.current ||= open; return; }
    if (from.current && document.activeElement === document.body) (root.current?.querySelector<HTMLElement>(`[data-key="${CSS.escape(from.current)}"] > button`) ?? search.current)?.focus();
    from.current = "";
  }, [open]);

  const failed = error && <div className="notice bad" role="alert"><span className="grow">{error}</span><button onClick={() => void reload()}>{t("Try again")}</button></div>;
  if (!data) return <div className="backlog">{failed || <p className="empty" role="status">{t("Reading the backlog…")}</p>}</div>;
  const faces = facesOf(data, tasks);
  const all = faces.filter((face) => !face.inside);
  // What somebody else deleted while it was open stays in sight, to be read.
  const opened = faces.find((face) => face.key === open);
  if (opened) last.current = opened;
  const shown = open ? opened ?? last.current : undefined;
  const epics = new Map(data.epics.map((epic) => [epic.path, epic.title]));
  const paths = [...epics.keys()];
  const tint = (path: string) => epics.has(path) ? { background: `var(--f-${TINTS[paths.indexOf(path) % TINTS.length]})` } : undefined;
  const card = (face: Face) => {
    const props = { project, face, gone: !opened, tint: tint(face.path), onClose: () => setOpen("") };
    if (face.line) return <LineCard {...props} key={face.key} card={data.items.find((item) => item.id === face.line!.card)} tasks={tasks} onEpic={() => setOpen(epicKey(face.source!))} onGo={onGo} onStale={() => void reload()} />;
    // The same page for all its copies: one passes from one to the other.
    if (face.source) return <EpicCard {...props} key={`epic-${face.path}`} copies={data.epics.filter((epic) => epic.path === face.path)} onModels={onModels} onOpen={setOpen} onGo={onGo} onStale={() => void reload()} />;
    return face.path ? <LostCard {...props} key={face.key} epics={data.epics} /> : <ItemCard {...props} key={face.key} tasks={tasks} onJob={onJob} onGo={onGo} onModels={onModels} />;
  };
  const add = <button className="primary" onClick={() => setWriting(true)}>{t("New item")}</button>;
  const dialogs = <>
    {writing && <NewItem project={project} onClose={() => setWriting(false)} onDone={() => { setWriting(false); setWanted(""); setOnly(""); setColumn("todo"); }} />}
    {shown && card(shown)}</>;
  if (!all.length) return <div className="backlog">{failed}<Nothing title={t("The backlog is empty")} text={t("Write an item, even one line. If the work is big, start from a specification: Spec Kit divides it into items, and they come here.")}>{add}{start}</Nothing>{dialogs}</div>;

  const chosen = epics.has(only) ? only : "";
  const text = wanted.trim().toLowerCase();
  const found = all.filter((face) => (!chosen || face.path === chosen) && `${face.number ?? ""} ${face.title} ${face.words}`.toLowerCase().includes(text));
  return (
    <div className="backlog" ref={root}>
      <div className="window-tools">
        <input ref={search} type="search" aria-label={t("Search the backlog")} placeholder={t("Search the backlog")} value={wanted} onChange={(event) => setWanted(event.target.value)} />
        {paths.length > 0 && <select aria-label={t("Epic")} value={chosen} onChange={(event) => setOnly(event.target.value)}><option value="">{t("All epics")}</option>{paths.map((path) => <option key={path} value={path}>{epics.get(path)}</option>)}</select>}
        <span className="grow" />{add}
        <select className="pick" aria-label={t("Column")} value={column} onChange={(event) => setColumn(event.target.value as WorkState)}>{COLUMNS.map(([state, name]) => <option key={state} value={state}>{`${name} (${found.filter((face) => face.state === state).length})`}</option>)}</select>
      </div>
      {failed}
      {text && !found.length ? <Nothing title={t("No item with “{0}”", wanted.trim())} text={t("Titles, numbers and descriptions were searched.")}><button onClick={() => { setWanted(""); search.current?.focus(); }}>{t("Clear the search")}</button></Nothing>
        : <Lanes project={project} faces={found} column={column} tint={tint} reload={reload} onOpen={setOpen} />}
      {dialogs}
    </div>
  );
}
