import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { keys as shown } from "./keys";

export type MenuItem = { label: string; keys?: string; run: () => void; off?: boolean; on?: boolean } | "-";
export type Menu = { title: string; items: MenuItem[] };

/** The menus of a desktop program: click to open, then move with the mouse or the arrows. */
export function MenuBar({ menus }: { menus: Menu[] }) {
  const [open, setOpen] = useState(-1);
  const bar = useRef<HTMLElement>(null);
  useEffect(() => {
    if (open < 0) return;
    const shut = (event: Event) => { if (event.type === "blur" || !bar.current?.contains(event.target as Node)) setOpen(-1); };
    window.addEventListener("pointerdown", shut);
    window.addEventListener("blur", shut);
    return () => { window.removeEventListener("pointerdown", shut); window.removeEventListener("blur", shut); };
  }, [open]);
  // At once: the next key may come before a timer, and would start from the old place.
  const move = (index: number, selector: string) => { flushSync(() => setOpen(index)); bar.current?.querySelector<HTMLElement>(selector)?.focus(); };
  const keys = (event: KeyboardEvent) => {
    const items = [...bar.current!.querySelectorAll<HTMLElement>(".menu button:not(:disabled)")];
    const at = items.indexOf(document.activeElement as HTMLElement);
    const side = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (event.key === "Escape" && open >= 0) move(-1, `[data-menu="${open}"]`);
    else if (side) {
      const now = Number((document.activeElement as HTMLElement).dataset.menu ?? open);
      const next = (now + side + menus.length) % menus.length;
      move(open >= 0 ? next : -1, `[data-menu="${next}"]`);
    } else if (event.key === "ArrowDown" && open < 0) move(Number((document.activeElement as HTMLElement).dataset.menu ?? 0), ".menu button:not(:disabled)");
    else if (event.key === "ArrowDown") items[(at + 1) % items.length]?.focus();
    else if (event.key === "ArrowUp") items[(at - 1 + items.length) % items.length]?.focus();
    else return;
    event.preventDefault();
    event.stopPropagation();
  };
  return (
    <nav className="menubar" ref={bar} aria-label="Menu principale" onKeyDown={keys}>
      {menus.map((menu, index) => (
        <div key={menu.title}>
          <button data-menu={index} aria-haspopup="menu" aria-expanded={open === index} onClick={() => setOpen(open === index ? -1 : index)} onPointerEnter={() => { if (open >= 0) setOpen(index); }}>{menu.title}</button>
          {open === index && <div className="menu" role="menu">{menu.items.map((item, row) => item === "-" ? <hr key={row} /> : (
            <button key={row} role="menuitem" disabled={item.off} onClick={() => { setOpen(-1); item.run(); }}><span>{item.on !== undefined && <i>{item.on ? "✓" : ""}</i>}{item.label}</span>{item.keys && <kbd>{shown(item.keys)}</kbd>}</button>))}</div>}
        </div>))}
    </nav>
  );
}
