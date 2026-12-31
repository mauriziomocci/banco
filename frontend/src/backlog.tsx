import { type ReactNode, useEffect, useRef, useState } from "react";
import { type Project, type WorkItem, type WorkState, useResource } from "./api";
import { COLUMNS } from "./board";
import { ItemCard, NewItem } from "./card";
import { t } from "./i18n";
import { Lanes } from "./lanes";

function Nothing({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return <div className="nothing"><h3>{title}</h3><p>{text}</p><div className="row">{children}</div></div>;
}

/** The work of a project in six columns: the items written by hand. */
export function Backlog({ project }: { project: Project }) {
  const { data, error, reload } = useResource<{ items: WorkItem[] }>(`projects/${project.id}/backlog/`, (event) => event.type === "tasks");
  const [wanted, setWanted] = useState("");
  const [column, setColumn] = useState<WorkState>("todo");
  const [writing, setWriting] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const last = useRef<{ item: WorkItem; beside?: number }>(undefined);
  const root = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const from = useRef<number | null>(null);
  // The keyboard goes back to the card. One that is deleted leaves the board only when the list is read again, before
  // or after its sheet closes: then it goes to the card beside, to the column, or to what comes first.
  useEffect(() => {
    const closed = from.current !== null && open === null;
    from.current = open;
    if (open !== null || !data || !last.current) return;
    const { item, beside } = last.current, gone = !data.items.some((one) => one.id === item.id);
    if (gone) last.current = undefined;
    if (!closed && !gone) return;
    for (const spot of [`[data-item="${item.id}"]`, `[data-item="${beside}"]`, `[data-state="${item.state}"] .cards`, "[type=search]", "button"]) {
      if (document.activeElement === document.body) root.current!.querySelector<HTMLElement>(spot)?.focus();
    }
  }, [open, data]);

  const failed = error && <div className="notice bad" role="alert"><span className="grow">{error}</span><button onClick={() => void reload()}>{t("Try again")}</button></div>;
  if (!data) return <div className="backlog">{failed || <p className="empty" role="status">{t("Reading the backlog…")}</p>}</div>;
  // What somebody else deleted while it was open stays in sight, to be read.
  const opened = data.items.find((item) => item.id === open);
  const shown = open === null ? undefined : opened ?? last.current?.item;
  const add = <button className="primary" onClick={() => setWriting(true)}>{t("New item")}</button>;

  const text = wanted.trim().toLowerCase();
  const found = data.items.filter((item) => `${item.title} ${item.description}`.toLowerCase().includes(text));
  if (opened) {
    const lane = found.filter((item) => item.state === opened.state), row = lane.indexOf(opened);
    last.current = { item: opened, beside: (lane[row + 1] ?? lane[row - 1])?.id };
  }
  const count = (state: WorkState) => found.filter((item) => item.state === state).length;
  // Where one column at a time fits, a search does not stop at one that has nothing.
  const visible = text && !count(column) ? COLUMNS.find(([state]) => count(state))?.[0] ?? column : column;
  return (
    <div className="backlog" ref={root}>
      {data.items.length > 0 && <div className="window-tools">
        <input ref={search} type="search" aria-label={t("Search the backlog")} placeholder={t("Search")} value={wanted} onChange={(event) => setWanted(event.target.value)} />
        <span className="grow" />{add}
        <select className="pick" aria-label={t("Column")} value={visible} onChange={(event) => setColumn(event.target.value as WorkState)}>{COLUMNS.map(([state, name]) => <option key={state} value={state} disabled={!!text && !count(state)}>{`${name} (${count(state)})`}</option>)}</select>
      </div>}
      {failed}
      <p className="said" role="status">{text && t("Items found: {0}", found.length)}</p>
      {!data.items.length ? <Nothing title={t("The backlog is empty")} text={t("Write an item, even one line.")}>{add}</Nothing>
        : !found.length ? <Nothing title={t("No item with “{0}”", wanted.trim())} text={t("Titles and descriptions were searched.")}><button onClick={() => { setWanted(""); search.current?.focus(); }}>{t("Clear the search")}</button></Nothing>
          : <Lanes project={project} items={found} column={visible} reload={reload} onOpen={setOpen} />}
      {writing && <NewItem project={project} onClose={() => setWriting(false)} onDone={() => { setWriting(false); setWanted(""); setColumn("todo"); }} />}
      {shown && <ItemCard key={shown.id} project={project} item={shown} gone={!opened} onClose={() => setOpen(null)} />}
    </div>
  );
}
