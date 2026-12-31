import { t } from "./i18n";
import { type KeyboardEvent, type RefObject, useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { keys as shown } from "./keys";
import { useNarrow } from "./ui";

export type MenuItem = { label: string; keys?: string; run: () => void; off?: boolean; on?: boolean; /** A line to read, not to choose. */ note?: string; /** The note that tells what this choice does. */ told?: string } | "-";
export type Menu = { title: string; items: MenuItem[] };

function Items({ items, onDone }: { items: MenuItem[]; onDone: () => void }) {
  return items.map((item, row) => item === "-" ? <hr key={row} /> : (
    <button key={row} role="menuitem" id={item.note} aria-describedby={item.told} className={item.note && "note"} disabled={item.off} onClick={() => { onDone(); item.run(); }}><span>{item.on !== undefined && <i>{item.on ? "✓" : ""}</i>}{item.label}</span>{item.keys && <kbd>{shown(item.keys)}</kbd>}</button>));
}

const buttonsOf = (menu: Element) => [...menu.querySelectorAll<HTMLElement>("button:not(:disabled)")];
const step = (items: HTMLElement[], by: number) => items[(items.indexOf(document.activeElement as HTMLElement) + by + items.length) % items.length]?.focus();

/** A menu is shut by a press outside it, and when the window is left or changes size: it was placed for the one it was opened in. */
function useShut(inside: RefObject<HTMLElement | null>, open: boolean, shut: () => void) {
  const last = useRef(shut);
  last.current = shut;
  useEffect(() => {
    if (!open) return;
    const heard = (event: Event) => { if (event.type !== "pointerdown" || !inside.current?.contains(event.target as Node)) last.current(); };
    const events = ["pointerdown", "blur", "resize"];
    events.forEach((name) => window.addEventListener(name, heard));
    return () => events.forEach((name) => window.removeEventListener(name, heard));
  }, [open]);
}

/** The menu of the right button: it stays inside the window, and Esc goes back to where the reader was. */
export function ContextMenu({ at, items, onClose }: { at: { x: number; y: number }; items: MenuItem[]; onClose: () => void }) {
  const menu = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState({ left: at.x, top: at.y });
  useLayoutEffect(() => {
    const { offsetWidth, offsetHeight } = menu.current!;
    setPlace({ left: Math.max(8, Math.min(at.x, innerWidth - offsetWidth - 8)), top: Math.max(8, Math.min(at.y, innerHeight - offsetHeight - 8)) });
  }, [at, items.length]);
  useLayoutEffect(() => buttonsOf(menu.current!)[0]?.focus(), [at]);
  useShut(menu, true, onClose);
  const before = useRef(document.activeElement as HTMLElement | null);
  const leave = () => { onClose(); before.current?.focus(); };
  const press = (event: KeyboardEvent) => {
    // An open menu has the whole keyboard: a key of the window would act on what lies under it.
    event.stopPropagation();
    if (event.key === "Enter" || event.key === " ") return;  // They press the item.
    event.preventDefault();
    if (event.key === "Escape" || event.key === "Tab") leave();
    else if (event.key === "ArrowDown") step(buttonsOf(menu.current!), 1);
    else if (event.key === "ArrowUp") step(buttonsOf(menu.current!), -1);
  };
  return <div className="menu" role="menu" tabIndex={-1} ref={menu} style={place} onKeyDown={press}><Items items={items} onDone={leave} /></div>;
}

/** The menus of a desktop program: click to open, then move with the mouse or the arrows. On a narrow page one button lists them. */
export function MenuBar({ menus }: { menus: Menu[] }) {
  const [open, setOpen] = useState(-1);
  const bar = useRef<HTMLElement>(null);
  useShut(bar, open >= 0, () => setOpen(-1));
  // A menu that would hang past the side of the window comes back inside: with more room between the letters it grows.
  useLayoutEffect(() => {
    const menu = bar.current!.querySelector<HTMLElement>(".menu");
    if (!menu) return;
    menu.style.left = "";
    menu.style.left = `${Math.min(0, innerWidth - 8 - menu.getBoundingClientRect().right)}px`;
  }, [open]);
  // At once: the next key may come before a timer, and would start from the old place.
  const move = (index: number, selector: string) => { flushSync(() => setOpen(index)); bar.current?.querySelector<HTMLElement>(selector)?.focus(); };
  const itemsOf = () => { const menu = bar.current!.querySelector(".menu"); return menu ? buttonsOf(menu) : []; };
  const compact = useNarrow(700), first = ".menu button:not(:disabled)", list = menus.length;
  useEffect(() => setOpen(-1), [compact]);
  const leave = () => move(-1, `[data-menu="${compact ? list : open}"]`);
  const keys = (event: KeyboardEvent) => {
    // As in every other menu: an open one has the whole keyboard, and Enter and the space press the item.
    if (open >= 0) { event.stopPropagation(); if (event.key !== "Enter" && event.key !== " ") event.preventDefault(); }
    const side = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if ((event.key === "Escape" || event.key === "Tab") && open >= 0) leave();
    else if (side && !compact) {
      const now = Number((document.activeElement as HTMLElement).dataset.menu ?? open);
      const next = (now + side + menus.length) % menus.length;
      move(open >= 0 ? next : -1, `[data-menu="${next}"]`);
    } else if (event.key === "ArrowDown" && open < 0) move(Number((document.activeElement as HTMLElement).dataset.menu ?? 0), first);
    else if (event.key === "ArrowDown") step(itemsOf(), 1);
    else if (event.key === "ArrowUp") step(itemsOf(), -1);
    else return;
    event.preventDefault();
    event.stopPropagation();
  };
  return (
    <nav className="menubar" ref={bar} aria-label={t("Main menu")} onKeyDown={keys}>
      {!compact ? menus.map((menu, index) => (
        <div key={menu.title}>
          <button data-menu={index} aria-haspopup="menu" aria-expanded={open === index} onClick={() => setOpen(open === index ? -1 : index)} onPointerEnter={() => { if (open >= 0) setOpen(index); }}>{menu.title}</button>
          {open === index && <div className="menu" role="menu" tabIndex={-1}><Items items={menu.items} onDone={leave} /></div>}
        </div>)) : <div>
        <button data-menu={list} aria-haspopup="menu" aria-expanded={open >= 0} onClick={() => setOpen(open < 0 ? list : -1)}>{t("Menu")}</button>
        {open >= 0 && <div className="menu" role="menu" tabIndex={-1}><Items onDone={leave} items={open === list ? menus.map(({ title }, index) => ({ label: title, run: () => move(index, first) }))
          : [{ label: `‹ ${menus[open].title}`, run: () => move(list, first) }, "-", ...menus[open].items]} /></div>}
      </div>}
    </nav>
  );
}
