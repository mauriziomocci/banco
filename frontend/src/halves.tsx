import { t } from "./i18n";
import { type CSSProperties, type ReactNode, type RefObject, useEffect, useLayoutEffect, useRef } from "react";
import { Splitter } from "./splitter";
import { Tabs, useStored } from "./ui";

/** The open files. Some may be aside, in the second half: each file is in one place only, so its text and its history are one. */
export type OpenFiles = { tabs: string[]; aside: string[]; active: string; /** In sight in the half where nobody is working. */ other: string };

const isAside = (open: OpenFiles, path: string) => open.aside.includes(path);
const areTogether = (open: OpenFiles, a: string, b: string) => isAside(open, a) === isAside(open, b);
/** With a half left empty, there are no halves. */
const settle = (open: OpenFiles): OpenFiles =>
  open.aside.length && open.aside.length < open.tabs.length ? open : { ...open, aside: [], active: open.active || open.other, other: "" };
/** The file that takes the place of one that leaves its half. */
const neighbour = (open: OpenFiles, path: string) => {
  const mates = open.tabs.filter((item) => areTogether(open, item, path)), at = mates.indexOf(path);
  return mates[at + 1] ?? mates[at - 1] ?? "";
};

/** Where it is already, or in the half at work. */
export function shown(open: OpenFiles, path: string): OpenFiles {
  if (open.active === path) return open;
  const known = open.tabs.includes(path), aside = !known && isAside(open, open.active);
  const next = { ...open, tabs: known ? open.tabs : [...open.tabs, path], aside: aside ? [...open.aside, path] : open.aside };
  return { ...next, active: path, other: areTogether(next, path, open.active) ? open.other : open.active };
}

export function closed(open: OpenFiles, path: string): OpenFiles {
  const swap = (item: string) => item === path ? neighbour(open, path) : item, stays = (item: string) => item !== path;
  return settle({ tabs: open.tabs.filter(stays), aside: open.aside.filter(stays), active: swap(open.active), other: swap(open.other) });
}

export function moved(open: OpenFiles, path: string): OpenFiles {
  const left = areTogether(open, open.active, path) ? open.active : open.other;
  const aside = isAside(open, path) ? open.aside.filter((item) => item !== path) : [...open.aside, path];
  return settle({ ...open, aside, active: path, other: left === path ? neighbour(open, path) : left });
}

/** Opened next to the file at work. */
export function beside(open: OpenFiles, path: string): OpenFiles {
  if (!open.active || open.active === path) return moved(open, path);
  const next = shown(open, path);
  return areTogether(next, path, open.active) ? { ...moved(next, path), other: open.active } : next;
}

export function renamed(open: OpenFiles, from: string, to: string): OpenFiles {
  const swap = (item: string) => item === from ? to : item;
  return { tabs: open.tabs.map(swap), aside: open.aside.map(swap), active: swap(open.active), other: swap(open.other) };
}

export function useOpenFiles(taskId: number) {
  // An earlier Banco had one half and two keys: its tabs are not lost.
  const [tabs] = useStored<string[]>(`banco-tabs-${taskId}`, []);
  const [active] = useStored(`banco-active-${taskId}`, "");
  return useStored<OpenFiles>(`banco-open-${taskId}`, { tabs, aside: [], active, other: "" });
}

/** Holds a piece of the page that can go to another half without starting again: an editor keeps its history and its place. */
function Slot({ node }: { node: HTMLElement }) {
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    host.current!.append(node);
    const box = node.querySelector(".cm-scroller");
    if (box && node.dataset.top) box.scrollTop = Number(node.dataset.top);
    return () => { node.dataset.top = String(node.querySelector(".cm-scroller")?.scrollTop ?? ""); };
  }, [node]);
  return <div className="slot" ref={host} />;
}

/** Room for the code in each half. The windows beside the editor lend theirs, and get it back if nobody opened another meanwhile. */
const ROOM = 460;
type Beside = { shown: string | null; put: (shown: string | null) => void; box: RefObject<HTMLElement | null> };
export function useRoom(taskId: number, two: boolean, narrow: () => boolean, editors: RefObject<HTMLElement | null>, windows: Beside[]) {
  const [lent, setLent] = useStored<(string | null)[]>(`banco-lent-${taskId}`, []);
  const was = useRef(two);
  useLayoutEffect(() => {
    if (two === was.current) return;
    was.current = two;
    if (narrow()) return; // There the windows are over the code, not beside it.
    if (!two) { windows.forEach((item, at) => { if (lent[at] && !item.shown) item.put(lent[at]); }); setLent([]); return; }
    let room = editors.current!.offsetWidth;
    setLent(windows.map(({ shown, put, box }) => {
      if (!shown || room >= 2 * ROOM) return null;
      room += box.current!.offsetWidth;
      put(null);
      return shown;
    }));
  });
}

/** The files side by side. On a narrow screen only the half at work is in sight, under the tabs of both. */
export function Halves({ open, nodeOf, tab, top, after, onPick, onClose, onMenu }: {
  open: OpenFiles; nodeOf: (path: string) => HTMLElement; tab: (path: string) => ReactNode; top: (path: string) => ReactNode; after: (path: string) => ReactNode;
  onPick: (path: string) => void; onClose: (path: string) => void; onMenu: (x: number, y: number, path: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [share, setShare] = useStored("banco-share", 0.5);
  const two = open.aside.length > 0;
  // The editors are drawn elsewhere and put here, so the page has to say in which half one clicks or writes.
  const work = useRef(onPick);
  work.current = onPick;
  useEffect(() => {
    const here = box.current!;
    const enter = (event: Event) => {
      const at = event.target as Element, half = at.closest<HTMLElement>(".half");
      if (half && !half.classList.contains("focused") && !at.closest(".file-tabs") && (event.type === "pointerdown" || at.closest(".cm-editor"))) work.current(half.dataset.path!);
    };
    here.addEventListener("pointerdown", enter);
    here.addEventListener("focusin", enter);
    return () => { here.removeEventListener("pointerdown", enter); here.removeEventListener("focusin", enter); };
  }, []);
  const half = (aside: boolean) => {
    const files = open.tabs.filter((path) => isAside(open, path) === aside);
    const path = files.includes(open.active) ? open.active : open.other;
    return <section className={`half ${path === open.active ? "focused" : ""}`} aria-label={!two ? undefined : aside ? t("Files on the right") : t("Files on the left")} data-path={path}>
      <Tabs label={t("Open files")} className="file-tabs" items={files} active={path} title={(item) => item} onPick={onPick} onClose={onClose} onMenu={onMenu}>{tab}</Tabs>
      <div className="half-body">{top(path)}<div className="panes">{files.map((item) => <Slot key={item} node={nodeOf(item)} />)}{after(path)}</div></div>
    </section>;
  };
  return <div className={`halves ${two ? "two" : ""}`} ref={box} style={{ "--share": share, "--rest": 1 - share } as CSSProperties}>
    {half(false)}
    {two && <><Splitter axis="x" label={t("Width of the files side by side")} min={240} max={(box.current?.offsetWidth ?? 1000) - 240} onSize={(size) => setShare(size / (box.current!.offsetWidth - 4))} onReset={() => setShare(0.5)} />{half(true)}</>}
  </div>;
}
