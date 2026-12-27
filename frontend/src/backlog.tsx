import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { type Epic, type EpicLine, type Project, type TaskItem, type WorkItem, type WorkState, useResource } from "./api";
import { t } from "./i18n";
import { Icon } from "./icons";

const COLUMNS: [WorkState, string][] = [["backlog", t("Backlog")], ["todo", t("To do")], ["doing", t("In progress")], ["blocked", t("Blocked")], ["review", t("To review|items")], ["done", t("Done|items")]];
const TINTS = ["purple", "teal", "orange", "blue", "yellow"];

/** One card of the board: an item by hand, an item of an epic, or a whole epic that nobody started. */
type Face = {
  key: string; state: WorkState; title: string; path: string;
  /** The epic it belongs to, when it is not the epic itself. */
  epic?: string; number?: string; copy?: string; note?: string; warning?: string; proven?: boolean;
  /** What the search looks in. */
  words: string;
};
type Board = { items: WorkItem[]; epics: Epic[] };

/** What Banco keeps by itself: an item by hand, or one whose line is gone from its epic. */
function ownCard(item: WorkItem, epics: Epic[], tasks: TaskItem[]): Face {
  const epic = epics.find((other) => item.epic && other.path === item.epic)?.title;
  const working = item.state === "doing" && tasks.some((task) => task.id === item.task && task.state === "working");
  const lost = item.attached ? undefined : t("Not in tasks.md any more");
  return { key: `item-${item.id}`, state: item.state!, title: item.title, path: item.epic, epic, number: item.number, note: working ? t("Agent working") : undefined, warning: lost, words: item.description };
}

function wholeEpic(epic: Epic, copy?: string): Face {
  const lines = epic.groups.flatMap((group) => group.items);
  const note = epic.error || !lines.length ? undefined : t("{0} of {1}", lines.filter((line) => line.done).length, lines.length);
  return { key: `epic-${epic.path}-${epic.task}`, state: epic.state!, title: epic.title, path: epic.path, copy, note, warning: epic.error || undefined, words: lines.map((line) => `${line.number} ${line.title}`).join(" ") };
}

function ofEpic(epic: Epic, line: EpicLine, copy?: string): Face {
  const stopped = line.waits.length ? t("Waits for {0}", line.waits.join(", ")) : t("Same text twice");
  return {
    key: `line-${epic.path}-${epic.task}-${line.line}`, state: line.state, title: line.title, path: epic.path, epic: epic.title, number: line.number, copy, proven: line.proven,
    note: line.state === "doing" && epic.busy ? t("Agent working") : undefined, warning: line.state === "blocked" ? stopped : undefined, words: line.details,
  };
}

/** What the board shows: an epic is one card until one of its items is at work. What is still in an epic stays there. */
function facesOf({ items, epics }: Board, tasks: TaskItem[]): Face[] {
  const twice = new Set(epics.map((epic) => epic.path).filter((path, index, all) => all.indexOf(path) !== index));
  return [
    // The column of an item that has its line is in the line: there is one for each copy.
    ...items.filter((item) => item.state).map((item) => ownCard(item, epics, tasks)),
    ...epics.flatMap((epic) => {
      const copy = !twice.has(epic.path) ? undefined : epic.copy ? t("Copy: {0}", epic.copy) : t("Copy: project folder");
      if (epic.state) return [wholeEpic(epic, copy)];
      return epic.groups.flatMap((group) => group.items).filter((line) => line.state !== "backlog").map((line) => ofEpic(epic, line, copy));
    }),
  ];
}

function Card({ face, tint }: { face: Face; tint?: CSSProperties }) {
  const whole = !face.epic && tint;
  const name = whole ? t("Epic") : face.number;
  return (
    <li className="card">
      <span className="card-text">{face.title}</span>
      {face.epic && <span className="label" title={face.epic}><i style={tint} /><span>{face.epic}</span></span>}
      {face.copy && <span className="foot">{face.copy}</span>}
      {(name || face.note || face.warning || face.proven) && <span className="foot">
        {whole && <i style={tint} />}{name && <span>{name}</span>}
        {face.warning ? <span className="warn">{face.warning}</span> : face.note ? <span>{face.note}</span> : face.proven && <span className="ok"><Icon name="check" />{t("Proven")}</span>}</span>}
    </li>
  );
}

function Nothing({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return <div className="none"><h3>{title}</h3><p>{text}</p><div className="row">{children}</div></div>;
}

/** The work of a project in six columns: the items written by hand and the epics of Spec Kit. `start` is what to do when there is none. */
export function Backlog({ project, tasks, start }: { project: Project; tasks: TaskItem[]; start: ReactNode }) {
  const { data, error, reload } = useResource<Board>(`projects/${project.id}/backlog/`, (event) => event.type === "tasks");
  const [wanted, setWanted] = useState("");
  const [only, setOnly] = useState("");
  const [column, setColumn] = useState<WorkState>("todo");
  const search = useRef<HTMLInputElement>(null);
  // The files change under the board: read them again when a turn starts or ends, and when the user comes back.
  const turns = tasks.map((task) => `${task.id} ${task.state}`).join();
  const seen = useRef(turns);
  useEffect(() => { if (seen.current !== turns) { seen.current = turns; void reload(); } }, [turns, reload]);
  useEffect(() => { const look = () => void reload(); window.addEventListener("focus", look); return () => window.removeEventListener("focus", look); }, [reload]);

  const failed = error && <div className="notice bad" role="alert"><span className="grow">{error}</span><button onClick={() => void reload()}>{t("Try again")}</button></div>;
  if (!data) return <div className="backlog">{failed || <p className="empty" role="status">{t("Reading the backlog…")}</p>}</div>;
  const all = facesOf(data, tasks);
  if (!all.length) return <div className="backlog">{failed}<Nothing title={t("The backlog is empty")} text={t("The work of the project will be here, in order. Start from a specification: Spec Kit divides it into items.")}>{start}</Nothing></div>;

  const epics = new Map(data.epics.map((epic) => [epic.path, epic.title]));
  const paths = [...epics.keys()];
  const tint = (path: string) => epics.has(path) ? { background: `var(--f-${TINTS[paths.indexOf(path) % TINTS.length]})` } : undefined;
  const chosen = epics.has(only) ? only : "";
  const text = wanted.trim().toLowerCase();
  const found = all.filter((face) => (!chosen || face.path === chosen) && `${face.number ?? ""} ${face.title} ${face.words}`.toLowerCase().includes(text));
  const lanes = COLUMNS.map(([state, name]) => ({ state, name, faces: found.filter((face) => face.state === state) }));
  return (
    <div className="backlog">
      <div className="window-tools">
        <input ref={search} type="search" aria-label={t("Search the backlog")} placeholder={t("Search the backlog")} value={wanted} onChange={(event) => setWanted(event.target.value)} />
        {paths.length > 0 && <select aria-label={t("Epic")} value={chosen} onChange={(event) => setOnly(event.target.value)}><option value="">{t("All epics")}</option>{paths.map((path) => <option key={path} value={path}>{epics.get(path)}</option>)}</select>}
        <select className="pick" aria-label={t("Column")} value={column} onChange={(event) => setColumn(event.target.value as WorkState)}>{lanes.map(({ state, name, faces }) => <option key={state} value={state}>{`${name} (${faces.length})`}</option>)}</select>
      </div>
      {failed}
      {text && !found.length ? <Nothing title={t("No item with “{0}”", wanted.trim())} text={t("Titles, numbers and descriptions were searched.")}><button onClick={() => { setWanted(""); search.current?.focus(); }}>{t("Clear the search")}</button></Nothing>
        : <div className="lanes">{lanes.map(({ state, name, faces }) => (
          <section key={state} className={`lane ${state === column ? "shown" : ""}`} aria-label={name}>
            <h3>{name} <span>{faces.length}</span></h3>
            {/* A long column scrolls, also for who has no mouse. */}
            <div className="cards" role="group" aria-label={name} tabIndex={faces.length ? 0 : undefined}><ul>{faces.map((face) => <Card key={face.key} face={face} tint={tint(face.path)} />)}</ul></div>
          </section>))}</div>}
    </div>
  );
}
