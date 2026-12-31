import { type PointerEvent as Press, useRef, useState } from "react";
import type { WorkItem, WorkState } from "./api";

type Fall = { state: WorkState | null; before: number | null };
/** A card in the hand, where it is, and where it would fall: above another card, or at the end of a column. */
export type Held = Fall & { item: WorkItem; x: number; y: number; width: number };

const STILL = 5; // pixels: under these it is a click
const EDGE = 48; // pixels: this near to the edge, what is beyond it comes in sight

const laneAt = (x: number, y: number) => document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-state]");

function under(x: number, y: number, held: number): Fall {
  const lane = laneAt(x, y);
  if (!lane) return { state: null, before: null };
  const next = [...lane.querySelectorAll<HTMLElement>("[data-item]")].find((card) => {
    const box = card.getBoundingClientRect();
    return Number(card.dataset.item) !== held && y < box.top + box.height / 2;
  });
  return { state: lane.dataset.state as WorkState, before: next ? Number(next.dataset.item) : null };
}

const towards = (at: number, start: number, end: number) => at < start + EDGE ? -12 : at > end - EDGE ? 12 : 0;

/** Move the columns under the card when it is at their edge, and a long column when it is at its own. Says if anything moved. */
function follow(x: number, y: number, lanes: HTMLElement) {
  const box = lanes.getBoundingClientRect();
  const cards = laneAt(x, y)?.querySelector(".cards");
  const before = [lanes.scrollLeft, cards?.scrollTop];
  lanes.scrollLeft += towards(x, box.left, box.right);
  if (cards) { const { top, bottom } = cards.getBoundingClientRect(); cards.scrollTop += towards(y, top, bottom); }
  return lanes.scrollLeft !== before[0] || cards?.scrollTop !== before[1];
}

/** Take a card with the mouse and put it down elsewhere; Esc puts it back. Under a finger the page scrolls: there the menu does the same. */
export function useLift(onDrop: (id: number, state: WorkState, before: number | null) => void) {
  const [held, setHeld] = useState<Held | null>(null);
  // The board may be read again while a card is in the hand: it falls on the one of now.
  const drop = useRef(onDrop);
  drop.current = onDrop;
  const lift = (item: WorkItem, event: Press<HTMLElement>) => {
    if (event.button || event.pointerType === "touch") return;
    const box = event.currentTarget.getBoundingClientRect();
    const lanes = event.currentTarget.closest<HTMLElement>(".lanes")!;
    const from = { x: event.clientX, y: event.clientY };
    const over = new AbortController();
    const listen = { signal: over.signal, capture: true };
    let now: Held | null = null;
    let left = false; // put back with Esc
    let frame = 0;
    const show = (next: Held | null) => { now = next; setHeld(next); document.body.classList.toggle("dragging", !!next); };
    const place = (x: number, y: number) => show({ item, x: box.left + x - from.x, y: box.top + y - from.y, width: box.width, ...under(x, y, item.id) });
    const scroll = (x: number, y: number) => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { if (now && follow(x, y, lanes)) { place(x, y); scroll(x, y); } }); };
    const end = (up: PointerEvent) => {
      const last = now;
      over.abort();
      show(null);
      if (!last && !left) return;
      // The click that follows is the end of the gesture: it does not open the card.
      const swallow = (click: MouseEvent) => { click.preventDefault(); click.stopPropagation(); };
      window.addEventListener("click", swallow, true);
      setTimeout(() => window.removeEventListener("click", swallow, true));
      if (last?.state && up.type === "pointerup") drop.current(item.id, last.state, last.before);
    };
    window.addEventListener("pointermove", ({ clientX: x, clientY: y }) => {
      if (left || (!now && Math.hypot(x - from.x, y - from.y) < STILL)) return;
      place(x, y);
      scroll(x, y);
    }, listen);
    window.addEventListener("keydown", (press) => { if (press.key === "Escape" && now) { press.preventDefault(); press.stopPropagation(); left = true; show(null); } }, listen);
    window.addEventListener("pointerup", end, listen);
    window.addEventListener("pointercancel", end, listen);
  };
  return { held, lift };
}
