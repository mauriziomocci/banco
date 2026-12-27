import { type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, useEffect, useRef, useState } from "react";

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max);

/** The edge of a window: drag it, move it with the arrows, double click for the size it had at first. */
export function Splitter({ axis, label, min, max, before = false, onSize, onReset }: {
  axis: "x" | "y"; label: string; min: number; max: number; before?: boolean; onSize: (size: number) => void; onReset: () => void;
}) {
  const edge = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState(min);
  const side = before ? -1 : 1; // An edge that comes before its window makes it larger by going back.
  // The size on the screen: the one stored may not fit, or not be there.
  const pane = () => edge.current![before ? "nextElementSibling" : "previousElementSibling"] as HTMLElement;
  const measure = () => axis === "x" ? pane().offsetWidth : pane().offsetHeight;
  useEffect(() => {
    // It may be told once more when the window has just closed: only the window itself is there to ask.
    const shown = pane(), watch = new ResizeObserver(() => setSize(axis === "x" ? shown.offsetWidth : shown.offsetHeight));
    watch.observe(shown);
    return () => watch.disconnect();
  }, []);
  const move = (from: number, by: number) => onSize(clamp(from + side * by, min, max));
  const down = (event: ReactPointerEvent) => {
    const from = measure(), start = axis === "x" ? event.clientX : event.clientY;
    const drag = (e: PointerEvent) => move(from, (axis === "x" ? e.clientX : e.clientY) - start);
    const up = () => { window.removeEventListener("pointermove", drag); window.removeEventListener("pointerup", up); document.body.classList.remove("dragging"); };
    document.body.classList.add("dragging");
    window.addEventListener("pointermove", drag);
    window.addEventListener("pointerup", up);
  };
  const press = (event: ReactKeyboardEvent) => {
    const by = { x: { ArrowLeft: -24, ArrowRight: 24 }, y: { ArrowUp: -24, ArrowDown: 24 } }[axis][event.key as never] as number | undefined;
    if (by) { event.preventDefault(); move(measure(), by); }
  };
  return <div ref={edge} className={`splitter ${axis}`} role="separator" tabIndex={0} aria-label={label} title={label} aria-orientation={axis === "x" ? "vertical" : "horizontal"}
    aria-valuenow={size} aria-valuemin={min} aria-valuemax={Math.round(max)} onPointerDown={down} onKeyDown={press} onDoubleClick={onReset} />;
}
