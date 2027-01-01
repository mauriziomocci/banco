import { type ReactNode, useEffect, useRef, useState } from "react";
import { type Project, type WorkItem, type WorkState, useResource } from "./api";
import { COLUMNS } from "./board";
import { ItemCard, NewItem } from "./card";
import { t } from "./i18n";
import { Lanes } from "./lanes";

function Nothing({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return <div className="nothing"><h3>{title}</h3><p>{text}</p><div className="row">{children}</div></div>;
}

/** The keyboard goes back to the card whose sheet is closed. When the card that has it leaves the board, or changes column,
    it follows the card, or goes to the one beside, to the column, or to what comes first. Nobody else is given it. */
function useKeyboard(open: number | null, items: WorkItem[]) {
  const root = useRef<HTMLDivElement>(null);
  const from = useRef<number | null>(null);
  const last = useRef<{ item: WorkItem; beside?: number }>(undefined);
  const seen = useRef(items);
  // Read before the page changes: the card that has the keyboard is still there.
  const held = document.activeElement?.closest<HTMLElement>("[data-item]")?.dataset.item;
  const id = open ?? from.current ?? (held ? Number(held) : null);
  const item = seen.current.find((one) => one.id === id);
  if (item) {
    const lane = seen.current.filter((one) => one.state === item.state), row = lane.indexOf(item);
    last.current = { item, beside: (lane[row + 1] ?? lane[row - 1])?.id };
  }
  useEffect(() => {
    from.current = open;
    seen.current = items;
    if (id === null || !last.current) return;
    const { item, beside } = last.current; // Under an open sheet none of these takes the keyboard.
    for (const spot of [`[data-item="${id}"]`, `[data-item="${beside}"]`, `[data-state="${item.state}"] .cards`, "[type=search]", "button"]) {
      if (document.activeElement === document.body) root.current!.querySelector<HTMLElement>(spot)?.focus();
    }
  });
  return root;
}

/** The work of a project in six columns: the items written by hand. */
export function Backlog({ project }: { project: Project }) {
  const { data, error, reload } = useResource<{ items: WorkItem[] }>(`projects/${project.id}/backlog/`, (event) => event.type === "tasks");
  const [wanted, setWanted] = useState("");
  const [column, setColumn] = useState<WorkState>("todo");
  const [writing, setWriting] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const last = useRef<WorkItem>(undefined);
  const search = useRef<HTMLInputElement>(null);
  const text = wanted.trim().toLowerCase();
  const found = (data?.items ?? []).filter((item) => `${item.title} ${item.description}`.toLowerCase().includes(text));
  const root = useKeyboard(open, found);

  const failed = error && <div className="notice bad" role="alert"><span className="grow">{error}</span><button onClick={() => void reload()}>{t("Try again")}</button></div>;
  if (!data) return <div className="backlog">{failed || <p className="empty" role="status">{t("Reading the backlog…")}</p>}</div>;
  // What somebody else deleted while it was open stays in sight, to be read.
  const opened = data.items.find((item) => item.id === open);
  if (opened) last.current = opened;
  const shown = open === null ? undefined : opened ?? last.current;
  const add = <button className="primary" onClick={() => setWriting(true)}>{t("New item")}</button>;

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
