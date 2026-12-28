import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { type Project, type TaskItem, type WorkState, useResource } from "./api";
import { type Board, COLUMNS, type Face, facesOf } from "./board";
import { ItemCard, NewItem } from "./card";
import { t } from "./i18n";
import { Icon } from "./icons";
import { LineCard, LostCard } from "./linecard";
import type { Goal } from "./sheet";

const TINTS = ["purple", "teal", "orange", "blue", "yellow"];

function Card({ face, tint, onOpen }: { face: Face; tint?: CSSProperties; onOpen?: () => void }) {
  const whole = !face.epic && tint;
  const name = whole ? t("Epic") : face.number;
  const inside = <>
      <span className="card-text">{face.title}</span>
      {face.epic && <span className="label" title={face.epic}><i style={tint} /><span>{face.epic}</span></span>}
      {face.copy && <span className="foot">{face.copy}</span>}
      {(name || face.note || face.warning || face.proven) && <span className="foot">
        {whole && <i style={tint} />}{name && <span>{name}</span>}
        {face.warning ? <span className="warn">{face.warning}</span> : face.note ? <span>{face.note}</span> : face.proven && <span className="ok"><Icon name="check" />{t("Proven")}</span>}</span>}</>;
  return <li>{onOpen ? <button className="card" onClick={onOpen}>{inside}</button> : <div className="card">{inside}</div>}</li>;
}

function Nothing({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return <div className="none"><h3>{title}</h3><p>{text}</p><div className="row">{children}</div></div>;
}

/** The work of a project in six columns: the items written by hand and the epics of Spec Kit. `start` is what to do when there is none, `onGo` leads to the place of the work. */
export function Backlog({ project, tasks, start, onGo }: { project: Project; tasks: TaskItem[]; start: ReactNode; onGo: (goal: Goal) => void }) {
  const { data, error, reload } = useResource<Board>(`projects/${project.id}/backlog/`, (event) => event.type === "tasks");
  const [wanted, setWanted] = useState("");
  const [only, setOnly] = useState("");
  const [column, setColumn] = useState<WorkState>("todo");
  const [writing, setWriting] = useState(false);
  const [open, setOpen] = useState("");
  const last = useRef<Face>(undefined);
  const search = useRef<HTMLInputElement>(null);
  // The files change under the board: read them again when a turn starts or ends, and when the user comes back.
  const turns = tasks.map((task) => `${task.id} ${task.state}`).join();
  const seen = useRef(turns);
  useEffect(() => { if (seen.current !== turns) { seen.current = turns; void reload(); } }, [turns, reload]);
  useEffect(() => { const look = () => void reload(); window.addEventListener("focus", look); return () => window.removeEventListener("focus", look); }, [reload]);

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
    if (face.line) return <LineCard {...props} key={face.key} card={data.items.find((item) => item.id === face.line!.card)} tasks={tasks} onGo={onGo} onStale={() => void reload()} />;
    return face.path ? <LostCard {...props} key={face.key} epics={data.epics} /> : <ItemCard {...props} key={face.key} />;
  };
  const add = <button className="primary" onClick={() => setWriting(true)}>{t("New item")}</button>;
  const dialogs = <>
    {writing && <NewItem project={project} onClose={() => setWriting(false)} onDone={() => { setWriting(false); setWanted(""); setOnly(""); setColumn("todo"); }} />}
    {shown && card(shown)}</>;
  if (!all.length) return <div className="backlog">{failed}<Nothing title={t("The backlog is empty")} text={t("Write an item, even one line. If the work is big, start from a specification: Spec Kit divides it into items, and they come here.")}>{add}{start}</Nothing>{dialogs}</div>;

  const chosen = epics.has(only) ? only : "";
  const text = wanted.trim().toLowerCase();
  const found = all.filter((face) => (!chosen || face.path === chosen) && `${face.number ?? ""} ${face.title} ${face.words}`.toLowerCase().includes(text));
  const lanes = COLUMNS.map(([state, name]) => ({ state, name, faces: found.filter((face) => face.state === state) }));
  return (
    <div className="backlog">
      <div className="window-tools">
        <input ref={search} type="search" aria-label={t("Search the backlog")} placeholder={t("Search the backlog")} value={wanted} onChange={(event) => setWanted(event.target.value)} />
        {paths.length > 0 && <select aria-label={t("Epic")} value={chosen} onChange={(event) => setOnly(event.target.value)}><option value="">{t("All epics")}</option>{paths.map((path) => <option key={path} value={path}>{epics.get(path)}</option>)}</select>}
        <span className="grow" />{add}
        <select className="pick" aria-label={t("Column")} value={column} onChange={(event) => setColumn(event.target.value as WorkState)}>{lanes.map(({ state, name, faces }) => <option key={state} value={state}>{`${name} (${faces.length})`}</option>)}</select>
      </div>
      {failed}
      {text && !found.length ? <Nothing title={t("No item with “{0}”", wanted.trim())} text={t("Titles, numbers and descriptions were searched.")}><button onClick={() => { setWanted(""); search.current?.focus(); }}>{t("Clear the search")}</button></Nothing>
        : <div className="lanes">{lanes.map(({ state, name, faces }) => (
          <section key={state} className={`lane ${state === column ? "shown" : ""}`} aria-label={name}>
            <h3>{name} <span>{faces.length}</span></h3>
            {/* A long column scrolls, also for who has no mouse. */}
            <div className="cards" role="group" aria-label={name} tabIndex={faces.length ? 0 : undefined}><ul>{faces.map((face) => <Card key={face.key} face={face} tint={tint(face.path)} onOpen={face.item || face.line ? () => setOpen(face.key) : undefined} />)}</ul></div>
          </section>))}</div>}
      {dialogs}
    </div>
  );
}
