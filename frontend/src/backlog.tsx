import { type ReactNode, useEffect, useRef, useState } from "react";
import { type Project, type WorkItem, type WorkState, useResource } from "./api";
import { COLUMNS } from "./board";
import { ItemCard, NewItem } from "./card";
import { t } from "./i18n";

function Nothing({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return <div className="nothing"><h3>{title}</h3><p>{text}</p><div className="row">{children}</div></div>;
}

/** The six columns, side by side, or only `column` where they do not fit. */
function Lanes({ items, column, onOpen }: { items: WorkItem[]; column: WorkState; onOpen: (id: number) => void }) {
  return (
    <div className="lanes">
      {COLUMNS.map(([state, name]) => {
        const cards = items.filter((item) => item.state === state);
        return (
          <section key={state} className={`lane ${state === column ? "shown" : ""}`} aria-label={t("Column {0}", name)}>
            <h3>{name} <span>{cards.length}</span></h3>
            {/* A long column scrolls, also for who has no mouse. */}
            <div className="cards" role="group" aria-label={name} tabIndex={cards.length ? 0 : undefined}>
              <ul>{cards.map((item) => <li key={item.id}><button className="card" data-item={item.id} onClick={() => onOpen(item.id)}>{item.title}</button></li>)}</ul></div>
          </section>);
      })}
    </div>
  );
}

/** The work of a project in six columns: the items written by hand. */
export function Backlog({ project }: { project: Project }) {
  const { data, error, reload } = useResource<{ items: WorkItem[] }>(`projects/${project.id}/backlog/`, (event) => event.type === "tasks");
  const [wanted, setWanted] = useState("");
  const [column, setColumn] = useState<WorkState>("todo");
  const [writing, setWriting] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const last = useRef<WorkItem>(undefined);
  const root = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const from = useRef<number | null>(null);
  // The keyboard goes back to the card, or to what comes first when the card is gone with its item.
  useEffect(() => {
    const left = from.current;
    from.current = open;
    if (open === null && left !== null) (root.current?.querySelector<HTMLElement>(`[data-item="${left}"]`) ?? search.current ?? root.current?.querySelector("button"))?.focus();
  }, [open]);

  const failed = error && <div className="notice bad" role="alert"><span className="grow">{error}</span><button onClick={() => void reload()}>{t("Try again")}</button></div>;
  if (!data) return <div className="backlog">{failed || <p className="empty" role="status">{t("Reading the backlog…")}</p>}</div>;
  // What somebody else deleted while it was open stays in sight, to be read.
  const opened = data.items.find((item) => item.id === open);
  if (opened) last.current = opened;
  const shown = open === null ? undefined : opened ?? last.current;
  const add = <button className="primary" onClick={() => setWriting(true)}>{t("New item")}</button>;

  const text = wanted.trim().toLowerCase();
  const found = data.items.filter((item) => `${item.title} ${item.description}`.toLowerCase().includes(text));
  const count = (state: WorkState) => found.filter((item) => item.state === state).length;
  // Where one column at a time fits, a search does not stop at one that has nothing.
  const visible = text && !count(column) ? COLUMNS.find(([state]) => count(state))?.[0] ?? column : column;
  return (
    <div className="backlog" ref={root}>
      {data.items.length > 0 && <div className="window-tools">
        <input ref={search} type="search" aria-label={t("Search the backlog")} placeholder={t("Search the backlog")} value={wanted} onChange={(event) => setWanted(event.target.value)} />
        <span className="grow" />{add}
        <select className="pick" aria-label={t("Column")} value={visible} onChange={(event) => setColumn(event.target.value as WorkState)}>{COLUMNS.map(([state, name]) => <option key={state} value={state} disabled={!!text && !count(state)}>{`${name} (${count(state)})`}</option>)}</select>
      </div>}
      {failed}
      <p className="said" role="status">{text && t("Items found: {0}", found.length)}</p>
      {!data.items.length ? <Nothing title={t("The backlog is empty")} text={t("Write an item, even one line.")}>{add}</Nothing>
        : !found.length ? <Nothing title={t("No item with “{0}”", wanted.trim())} text={t("Titles and descriptions were searched.")}><button onClick={() => { setWanted(""); search.current?.focus(); }}>{t("Clear the search")}</button></Nothing>
          : <Lanes items={found} column={visible} onOpen={setOpen} />}
      {writing && <NewItem project={project} onClose={() => setWriting(false)} onDone={() => { setWriting(false); setWanted(""); setColumn("todo"); }} />}
      {shown && <ItemCard key={shown.id} project={project} item={shown} gone={!opened} onClose={() => setOpen(null)} />}
    </div>
  );
}
