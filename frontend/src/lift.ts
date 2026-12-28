import { type PointerEvent as Press, useState } from "react";
import type { WorkState } from "./api";
import type { Face } from "./board";

/** A card in the hand, where it is, and where it would fall: above another card, or at the end of a column. */
export type Held = { face: Face; x: number; y: number; width: number; state: WorkState | null; before: string };
const STILL = 5; // pixels: under these it is a click

function under(x: number, y: number, held: string): Pick<Held, "state" | "before"> {
  const lane = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-state]");
  if (!lane) return { state: null, before: "" };
  const cards = [...lane.querySelectorAll<HTMLElement>("[data-key]")].filter((card) => card.dataset.key !== held);
  const next = cards.find((card) => { const box = card.getBoundingClientRect(); return y < box.top + box.height / 2; });
  return { state: lane.dataset.state as WorkState, before: next?.dataset.key ?? "" };
}

const EDGE = 48; // pixels: this near to the edge, what is beyond it comes in sight
const towards = (at: number, start: number, end: number) => at < start + EDGE ? -12 : at > end - EDGE ? 12 : 0;

/** Move the columns under the card when it is at their edge, and a long column when it is at its own. Says if anything moved. */
function follow(x: number, y: number, lanes: HTMLElement) {
  const box = lanes.getBoundingClientRect();
  const cards = document.elementFromPoint(x, y)?.closest("[data-state]")?.querySelector(".cards");
  const before = lanes.scrollLeft + (cards?.scrollTop ?? 0);
  lanes.scrollLeft += towards(x, box.left, box.right);
  if (cards) { const { top, bottom } = cards.getBoundingClientRect(); cards.scrollTop += towards(y, top, bottom); }
  return lanes.scrollLeft + (cards?.scrollTop ?? 0) !== before;
}

/** Take a card with the mouse and put it down elsewhere; Esc puts it back. Under a finger the page scrolls: there the menu and the card itself do the same. */
export function useLift(onDrop: (face: Face, state: WorkState, before: string) => void) {
  const [held, setHeld] = useState<Held | null>(null);
  const lift = (face: Face, event: Press<HTMLElement>) => {
    if (event.button || event.pointerType === "touch") return;
    const box = event.currentTarget.getBoundingClientRect();
    const from = { x: event.clientX, y: event.clientY };
    let now: Held | null = null;
    let over = false;
    let frame = 0;
    const lanes = event.currentTarget.closest<HTMLElement>(".lanes")!;
    const show = (next: Held | null) => { now = next; setHeld(next); document.body.classList.toggle("dragging", !!next); };
    const move = ({ clientX: x, clientY: y }: PointerEvent) => {
      if (over || (!now && Math.hypot(x - from.x, y - from.y) < STILL)) return;
      show({ face, x: box.left + x - from.x, y: box.top + y - from.y, width: box.width, ...under(x, y, face.key) });
    };
    const scroll = () => {
      if (now) { const x = now.x - box.left + from.x, y = now.y - box.top + from.y; if (follow(x, y, lanes)) show({ ...now, ...under(x, y, face.key) }); }
      frame = requestAnimationFrame(scroll);
    };
    frame = requestAnimationFrame(scroll);
    const key = (press: KeyboardEvent) => { if (press.key === "Escape" && now) { press.preventDefault(); press.stopPropagation(); over = true; show(null); } };
    const swallow = (click: MouseEvent) => { click.preventDefault(); click.stopPropagation(); };
    const end = (up: PointerEvent) => {
      const last = now;
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", end); window.removeEventListener("pointercancel", end); window.removeEventListener("keydown", key, true);
      show(null);
      if (!last && !over) return;
      // The click that follows is the end of the gesture: it does not open the card.
      window.addEventListener("click", swallow, true);
      setTimeout(() => window.removeEventListener("click", swallow, true));
      if (last?.state && up.type === "pointerup") onDrop(face, last.state, last.before);
    };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", end); window.addEventListener("pointercancel", end); window.addEventListener("keydown", key, true);
  };
  return { held, lift };
}
