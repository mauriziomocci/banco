import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import { type Project, type WorkItem, type WorkState, api } from "./api";
import { COLUMNS, moved } from "./board";
import { t } from "./i18n";
import { Icon } from "./icons";
import { useLift } from "./lift";
import { ContextMenu, type MenuItem } from "./menubar";
import { useAction } from "./ui";

type Props = { project: Project; items: WorkItem[]; column: WorkState; reload: () => Promise<void>; onOpen: (id: number) => void };
const ORDER = COLUMNS.map(([state]) => state);

/** The cards as they are on screen, and how one changes place. `said` is for who cannot see it. */
function useMoves({ project, items, reload }: Props) {
  const { run } = useAction();
  // While the server writes, the card stays where it was put.
  const [moving, setMoving] = useState<WorkItem[] | null>(null);
  const [said, setSaid] = useState("");
  const board = moving ?? items;
  const lane = (state: WorkState) => board.filter((item) => item.state === state);
  const move = async (id: number, state: WorkState, row: number) => {
    const item = items.find((one) => one.id === id);
    // One at a time: the next one starts from what the server has written.
    if (moving || !item || (item.state === state && lane(state).indexOf(item) === row)) return;
    const next = moved(items, id, state, row);
    setMoving(next.items);
    const sent = { after: next.after, ...(item.state !== state && { state }) };
    const written = await run(() => api(`projects/${project.id}/backlog/${id}/`, "PATCH", sent));
    if (written) setSaid(t("{0}: {1}, {2} of {3}", item.title, COLUMNS[ORDER.indexOf(state)][1], row + 1, next.items.filter((one) => one.state === state).length));
    await reload();
    setMoving(null);
  };
  return { busy: !!moving, said, lane, move };
}

/** The six columns, side by side, or only `column` where they do not fit. A card changes place with the mouse, from its menu and with Alt and the arrows. */
export function Lanes(props: Props) {
  const { column, onOpen } = props;
  const { busy, said, lane, move } = useMoves(props);
  const [menu, setMenu] = useState<{ at: { x: number; y: number }; items: MenuItem[] } | null>(null);
  const board = useRef<HTMLDivElement>(null);
  const kept = useRef<number | null>(null);
  const { held, lift } = useLift((id, state, before) => {
    const rest = lane(state).filter((item) => item.id !== id);
    const row = rest.findIndex((item) => item.id === before);
    void move(id, state, row < 0 ? rest.length : row);
  });
  // In another column a card is another element: the keyboard follows it, or stays in the column when only one is in sight.
  useEffect(() => {
    const lost = () => document.activeElement === document.body;
    if (kept.current && lost()) board.current!.querySelector<HTMLElement>(`[data-item="${kept.current}"]`)?.focus();
    if (kept.current && lost()) board.current!.querySelector<HTMLElement>(".lane.shown .card")?.focus();
    if (!busy) kept.current = null;
  });
  const follow = (item: WorkItem, state: WorkState, row: number) => { kept.current = item.id; void move(item.id, state, row); };
  const choose = (item: WorkItem, x: number, y: number) => {
    const row = lane(item.state).indexOf(item);
    setMenu({ at: { x, y }, items: [
      ...COLUMNS.filter(([state]) => state !== item.state).map(([state, name]) => ({ label: t("Move to “{0}”", name), run: () => follow(item, state, 0) })), "-",
      { label: t("Move up"), keys: "⌥↑", off: row === 0, run: () => follow(item, item.state, row - 1) },
      { label: t("Move down"), keys: "⌥↓", off: row === lane(item.state).length - 1, run: () => follow(item, item.state, row + 1) }] });
  };
  const press = (item: WorkItem, event: KeyboardEvent<HTMLElement>) => {
    const row = lane(item.state).indexOf(item);
    const beside = ORDER[ORDER.indexOf(item.state) + (event.key === "ArrowLeft" ? -1 : 1)];
    if (event.shiftKey && event.key === "F10") { const { left, top } = event.currentTarget.getBoundingClientRect(); choose(item, left + 12, top + 12); }
    else if (!event.altKey || !event.key.startsWith("Arrow")) return;
    else if (event.key === "ArrowUp") { if (row > 0) follow(item, item.state, row - 1); }
    else if (event.key === "ArrowDown") { if (row < lane(item.state).length - 1) follow(item, item.state, row + 1); }
    else if (beside) follow(item, beside, 0);
    // Shift + F10 is also a key of the window: there it starts the program of the project.
    event.preventDefault();
    event.stopPropagation();
  };
  const mark = (item: WorkItem) => held?.item.id === item.id ? "left" : held?.before === item.id ? "next" : "";
  return (
    <div className="lanes" ref={board} aria-busy={busy}>
      {COLUMNS.map(([state, name]) => {
        const cards = lane(state);
        return (
          <section key={state} data-state={state} className={`lane ${state === column ? "shown" : ""}`} aria-label={t("Column {0}", name)}>
            <h3>{name} <span>{cards.length}</span></h3>
            {/* A long column scrolls, also for who has no mouse. An empty one takes the keyboard when its last card is deleted. */}
            <div className="cards" role="group" aria-label={name} tabIndex={cards.length ? 0 : -1}>
              <ul className={held?.state === state && !held.before ? "last" : ""}>{cards.map((item) => (
                <li key={item.id} className={mark(item)}>
                  <button className="card" data-item={item.id} aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown Alt+ArrowLeft Alt+ArrowRight Shift+F10" onClick={() => onOpen(item.id)} onKeyDown={(event) => press(item, event)}
                    onPointerDown={(event) => { if (!busy) lift(item, event); }} onContextMenu={(event) => { event.preventDefault(); choose(item, event.clientX, event.clientY); }}>{item.title}</button>
                  {/* For a finger, that has neither the right button nor the keys. */}
                  <button className="icon to" tabIndex={-1} title={t("Move “{0}” to…", item.title)} aria-label={t("Move “{0}” to…", item.title)} aria-haspopup="menu"
                    onClick={(event) => { const { left, bottom } = event.currentTarget.getBoundingClientRect(); choose(item, left, bottom + 4); }}><Icon name="dots" /></button></li>))}</ul></div>
          </section>);
      })}
      {held && <div className="card held" aria-hidden="true" style={{ left: held.x, top: held.y, width: held.width }}>{held.item.title}</div>}
      {menu && <ContextMenu at={menu.at} items={menu.items} onClose={() => setMenu(null)} />}
      <p className="said" role="status">{said}</p>
    </div>
  );
}
