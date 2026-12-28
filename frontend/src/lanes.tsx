import { type ButtonHTMLAttributes, type CSSProperties, type KeyboardEvent, useContext, useEffect, useRef, useState } from "react";
import type { Project, WorkState } from "./api";
import { COLUMNS, type Face, cardOf, moveFace, refusal, targetsOf } from "./board";
import { t } from "./i18n";
import { Icon } from "./icons";
import { useLift } from "./lift";
import { ContextMenu, type MenuItem } from "./menubar";
import { Notice, useAction } from "./ui";

const nameOf = (state: WorkState) => COLUMNS.find(([other]) => other === state)![1];

/** What a card says. */
function CardFace({ face, tint }: { face: Face; tint?: CSSProperties }) {
  const whole = !face.epic && tint;
  const name = whole ? t("Epic") : face.number;
  return <>
    <span className="card-text">{face.title}</span>
    {face.epic && <span className="label" title={face.epic}><i style={tint} /><span>{face.epic}</span></span>}
    {face.copy && <span className="foot">{face.copy}</span>}
    {(name || face.note || face.warning || face.proven) && <span className="foot">
      {whole && <i style={tint} />}{name && <span>{name}</span>}
      {face.warning ? <span className="warn">{face.warning}</span> : face.note ? <span>{face.note}</span> : face.proven && <span className="ok"><Icon name="check" />{t("Proven")}</span>}</span>}</>;
}

type Props = { project: Project; faces: Face[]; column: WorkState; tint: (path: string) => CSSProperties | undefined; reload: () => Promise<void>; onOpen: (key: string) => void };
type Move = { face: Face; state: WorkState; row: number };

/** Who is in each column, and how a card changes place. `said` is for who cannot see it. */
function useMoves(project: Project, faces: Face[], reload: () => Promise<void>) {
  const notify = useContext(Notice);
  const { run } = useAction();
  const [moving, setMoving] = useState<Move | null>(null);
  const [said, setSaid] = useState("");
  const lane = (state: WorkState, without = "") => faces.filter((face) => face.state === state && face.key !== without);
  // While the server writes, the card stays where it was put.
  const shown = (state: WorkState) => {
    if (!moving) return lane(state);
    const rest = lane(state, moving.face.key);
    return moving.state === state ? [...rest.slice(0, moving.row), moving.face, ...rest.slice(moving.row)] : rest;
  };
  const refuse = (face: Face) => notify(refusal(face), true);
  const move = async (face: Face, state: WorkState, row: number) => {
    // One at a time: the next one starts from what the server has written.
    if (moving) return;
    if (state !== face.state && !targetsOf(face).includes(state)) return refuse(face);
    const rest = lane(state, face.key);
    if (state === face.state && (row === lane(state).indexOf(face) || !cardOf(face))) return;
    // Under the nearest card above that has one: what has none is always at the end.
    const above = rest.slice(0, row).map(cardOf).filter((id) => id !== null).at(-1) ?? null;
    setMoving({ face, state, row });
    if (await run(() => moveFace(project, face, state, { after: above }))) setSaid(t("{0}: {1}, {2} of {3}", face.number || face.title, nameOf(state), row + 1, rest.length + 1));
    // Refused, too: the file may not be the one on screen.
    await reload();
    setMoving(null);
  };
  return { moving, said, lane, shown, move, refuse };
}

/** The six columns. A card goes from one to another, and up and down, with the mouse, from its menu and with Alt and the arrows. */
export function Lanes({ project, faces, column, tint, reload, onOpen }: Props) {
  const { moving, said, lane, shown, move, refuse } = useMoves(project, faces, reload);
  const [menu, setMenu] = useState<{ at: { x: number; y: number }; items: MenuItem[] } | null>(null);
  const board = useRef<HTMLDivElement>(null);
  const kept = useRef("");
  const { held, lift } = useLift((face, state, before) => {
    const rest = lane(state, face.key);
    void move(face, state, before ? rest.findIndex((other) => other.key === before) : rest.length);
  });
  // In another column it is another element: the keyboard follows the card.
  useEffect(() => {
    if (kept.current && document.activeElement === document.body) board.current!.querySelector<HTMLElement>(`[data-key="${CSS.escape(kept.current)}"] > button`)?.focus();
    if (!moving) kept.current = "";
  });
  const byHand = (face: Face, state: WorkState, row: number) => { kept.current = face.key; void move(face, state, row); };
  const open = (face: Face, x: number, y: number) => {
    if (!targetsOf(face).length && !cardOf(face)) return refuse(face);
    const row = lane(face.state).indexOf(face);
    const items: MenuItem[] = [
      ...targetsOf(face).map((state) => ({ label: t("Move to “{0}”", nameOf(state)), run: () => byHand(face, state, 0) })), "-",
      { label: t("Move up"), keys: "⌥↑", off: row === 0 || !cardOf(face), run: () => byHand(face, face.state, row - 1) },
      { label: t("Move down"), keys: "⌥↓", off: row === lane(face.state).length - 1 || !cardOf(face), run: () => byHand(face, face.state, row + 1) }];
    setMenu({ at: { x, y }, items: items[0] === "-" ? items.slice(1) : items });
  };
  const press = (face: Face, event: KeyboardEvent<HTMLElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const order = COLUMNS.map(([state]) => state);
    const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
    if (event.key === "F10" && event.shiftKey) open(face, box.left + 12, box.top + 12);
    else if (!event.altKey || !step) return;
    else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      const row = lane(face.state).indexOf(face) + step;
      if (row >= 0 && row < lane(face.state).length) byHand(face, face.state, row);
    } else {
      const to = targetsOf(face).filter((state) => Math.sign(order.indexOf(state) - order.indexOf(face.state)) === step).at(step < 0 ? -1 : 0);
      if (to) byHand(face, to, 0);
      else if (!targetsOf(face).length) refuse(face);
    }
    event.preventDefault();
  };
  const moves = (face: Face): ButtonHTMLAttributes<HTMLButtonElement> => ({
    "aria-keyshortcuts": "Alt+ArrowUp Alt+ArrowDown Alt+ArrowLeft Alt+ArrowRight Shift+F10", onKeyDown: (event) => press(face, event),
    onPointerDown: (event) => { if (!moving) lift(face, event); }, onContextMenu: (event) => { event.preventDefault(); open(face, event.clientX, event.clientY); },
  });
  const takes = held ? targetsOf(held.face) : [];
  return (
    <div className="lanes" ref={board} aria-busy={!!moving}>
      {COLUMNS.map(([state, name]) => (
        <section key={state} data-state={state} className={`lane ${state === column ? "shown" : ""} ${takes.includes(state) ? "takes" : ""}`} aria-label={name}>
          <h3>{name} <span>{shown(state).length}</span></h3>
          {/* A long column scrolls, also for who has no mouse. */}
          <div className="cards" role="group" aria-label={name} tabIndex={shown(state).length ? 0 : undefined}>
            <ul className={held?.state === state && !held.before ? "last" : ""}>{shown(state).map((face) => (
              <li key={face.key} data-key={face.key} className={held?.face.key === face.key ? "left" : held?.state === state && held.before === face.key ? "next" : ""}>
                <button className="card" onClick={() => onOpen(face.key)} {...moves(face)}><CardFace face={face} tint={tint(face.path)} /></button>
                {/* For a finger, that has neither the right button nor the keys. */}
                {(face.item || face.line) && <button className="icon to" tabIndex={-1} title={t("Move “{0}” to…", face.number || face.title)} aria-label={t("Move “{0}” to…", face.number || face.title)} aria-haspopup="menu"
                  onClick={(event) => { const { left, bottom } = event.currentTarget.getBoundingClientRect(); open(face, left, bottom + 4); }}><Icon name="dots" /></button>}</li>))}</ul></div>
        </section>))}
      {held && <div className="card held" aria-hidden="true" style={{ left: held.x, top: held.y, width: held.width }}><CardFace face={held.face} tint={tint(held.face.path)} /></div>}
      {menu && <ContextMenu at={menu.at} items={menu.items} onClose={() => setMenu(null)} />}
      <p className="said" role="status">{said}</p>
    </div>
  );
}
