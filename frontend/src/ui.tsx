import { type Language, LANGUAGES, choose, language, t } from "./i18n";
import { Icon } from "./icons";
import { Fragment, useCallback, type KeyboardEvent, type ReactNode, createContext, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

/** What went wrong stays until it is closed, and so does what is said with "stays". With "only", nothing changes unless that is what is said now. An empty text takes away what was said before, but not what went wrong. */
export const Notice = createContext<(text: string, bad?: boolean, stays?: boolean, only?: string) => void>(() => {});

/** Run an action once at a time and report its failure in the notice bar. */
export function useAction() {
  const notify = useContext(Notice);
  const [busy, setBusy] = useState(false);
  const refused = useRef(false);
  const left = useRef(""); // What this left on screen until somebody closes it.
  const leave = (text: string, bad: boolean) => { left.current = text; notify(text, bad, true); };
  const run = async (action: () => Promise<unknown>, done?: string | (() => string | undefined)) => {
    if (busy) { refused.current = true; leave(t("The last command did not start: the one before was still running. If you still need it, give it again."), false); return false; }
    setBusy(true);
    refused.current = false;
    try {
      await action();
      if (!refused.current) { // What was refused meanwhile stays in sight, next to how this one ended.
        if (left.current) notify("", false, false, left.current); // Its own trouble is over. That of another action is not.
        left.current = "";
      }
      const words = done instanceof Function ? done() : done;
      if (words) notify(words);
      return true;
    } catch (error) {
      leave((error as Error).message, true);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

/** Is the page narrower than this? Under 900 pixels, as in the style sheet, one window at a time is open. */
export function useNarrow(width = 900) {
  const query = useMemo(() => matchMedia(`(max-width: ${width}px)`), [width]);
  return useSyncExternalStore((changed) => { query.addEventListener("change", changed); return () => query.removeEventListener("change", changed); }, () => query.matches);
}

const STATES: Record<string, string> = { added: t("New file"), modified: t("Changed"), renamed: t("Renamed"), deleted: t("Deleted") };
/** What happened to a file, for who does not tell its colour. */
export function Letter({ status, since }: { status: string; /** What it is compared with, when it is not the commit in sight. */ since?: Record<string, string> }) {
  const words = since?.[status] ?? STATES[status];
  return words ? <><span className="letter" aria-hidden="true" title={words}>{status[0].toUpperCase()}</span><span className="said">{words}</span></> : null;
}

/** Bare on the page to sign in: who does not read English knows the name of the language, not the word "Language". */
export function LanguageField({ bare = false }: { bare?: boolean }) {
  const select = <select id="language" aria-label={t("Language")} value={language} onChange={(e) => choose(e.target.value as Language)}>
    {Object.entries(LANGUAGES).map(([key, name]) => <option key={key} value={key} lang={key}>{name}</option>)}</select>;
  return bare ? select : <label className="language">{t("Language")}{select}</label>;
}

/** Who had the keyboard before a dialog that another one takes the place of. React takes the old one away and mounts
    the new one in the same turn: what empties this comes after both, so it never reaches a dialog opened later. */
let left: HTMLElement | null = null;

/** The `close` of a dialog inside this one comes up to here too: only its own counts.
    `head` stands for the title in the row above, for a dialog that writes it elsewhere, on what has `data-first`. */
export function Dialog({ title, head, calm, className, onClose, children }: { title: string; head?: ReactNode; /** Starts from its title: one more Enter, or one held down, must not press what is in it. */ calm?: boolean; className?: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const before = left ?? document.activeElement as HTMLElement | null;
    ref.current!.showModal();
    // The browser starts from the first control, which is "Chiudi": start from what the user came for.
    (ref.current!.querySelector<HTMLElement>("[data-first]") ?? ref.current!.querySelector<HTMLElement>("input, textarea, select"))?.focus();
    // Once the dialog is gone, and only if nothing else has taken the keyboard.
    return () => { left = before; queueMicrotask(() => { left = null; if (document.activeElement === document.body) before?.focus(); }); };
  }, []);
  return (
    <dialog ref={ref} className={className} onClose={(event) => { if (event.target === event.currentTarget) onClose(); }} aria-label={title}>
      <header>{head ? <>{head}<button className="icon" title={t("Close")} aria-label={t("Close")} onClick={onClose}><Icon name="close" /></button></> : <><h2 tabIndex={calm ? -1 : undefined} data-first={calm}>{title}</h2><button onClick={onClose}>{t("Close")}</button></>}</header>
      {children}
    </dialog>
  );
}

/** One question before doing something. The button is red, unless a yes loses nothing: a red that is always there warns of nothing. */
export function Confirm({ title, text, action, look = "danger", busy = false, onYes, onClose }: {
  title: string; text: string; action: string; look?: "danger" | "primary"; /** For who stays open while the action runs. */ busy?: boolean; onYes: () => void; onClose: () => void;
}) {
  // Its own action is nothing to wait for: only one that was already running is.
  const [asked, setAsked] = useState(false);
  useEffect(() => { if (!busy) setAsked(false); }, [busy]);
  const why = useId(), waiting = busy && !asked;
  return (
    <Dialog title={title} onClose={onClose}>
      <p>{text}</p>
      <div className="row">
        {/* Not "disabled": that would take the keyboard away from it. */}<button className={look} aria-disabled={busy} aria-describedby={waiting ? why : undefined} onClick={busy ? undefined : () => { setAsked(true); onYes(); }}>{action}</button>
        {/* Always there, to be announced when the words come; beside the button, so that it stays in its place. */}<span className="muted grow" role="status" id={why}>{waiting && t("Waiting for the running action to finish.")}</span>
      </div>
    </Dialog>
  );
}

/** One window: its title or what stands for it, its commands, and how to put it away. */
export function Window({ title, head, extra, className = "", onHide, children }: { title: string; head?: ReactNode; extra?: ReactNode; className?: string; onHide: () => void; children: ReactNode }) {
  return <section className={`window ${className}`} aria-label={title}><header>{head ?? <h2>{title}</h2>}<span className="grow" />{extra}<button className="icon" title={t("Hide")} aria-label={t("Hide {0}", title)} onClick={onHide}><Icon name="hide" /></button></header>{children}</section>;
}

/** A strip of open things: a click shows one, its cross or the middle button closes it. */
export function Tabs({ label, className, items, active, title, closing, onPick, onClose, onMenu, children }: {
  label: string; className: string; items: string[]; active: string; title?: (item: string) => string; closing?: string;
  onPick: (item: string) => void; onClose: (item: string) => void; onMenu?: (x: number, y: number, item: string) => void; children: (item: string) => ReactNode;
}) {
  const strip = useRef<HTMLDivElement>(null);
  // The open one is in sight whole, also when the strip gets narrower.
  useEffect(() => {
    const show = () => strip.current?.querySelector(".tab.on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    show();
    const watch = new ResizeObserver(show);
    watch.observe(strip.current!);
    return () => watch.disconnect();
  }, [active]);
  // Not a tablist: a tab may not hold the button that closes it.
  return (
    <div ref={strip} className={className} role="group" aria-label={label}>
      {items.map((item) => (
        <div key={item} className={`tab ${item === active ? "on" : ""}`} title={title?.(item)} onAuxClick={(e) => { if (e.button === 1) onClose(item); }}
          onContextMenu={onMenu && ((e) => { e.preventDefault(); const at = e.currentTarget.getBoundingClientRect(); onMenu(e.clientX || at.left, e.clientY || at.bottom, item); })}>
          <button className="name" aria-current={item === active || undefined} onClick={() => onPick(item)}>{children(item)}</button>
          <button className="icon" title={closing} aria-label={t("Close {0}", item)} onClick={() => onClose(item)}><Icon name="close" /></button>
        </div>
      ))}
    </div>
  );
}

/** A day and an hour, as the reader writes them. */
export const moment = (value: string | number) => new Date(value).toLocaleString(language, { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" });

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><b>{label}</b>{children}{hint && <small>{hint}</small>}</label>;
}

/** Copies a text, or says that the browser does not let it: without https it gives no clipboard at all. */
export function useCopy() {
  const notify = useContext(Notice);
  return async (text: string) => {
    try { await navigator.clipboard.writeText(text); return true; } catch { notify(t("The browser did not let Banco copy."), true); return false; }
  };
}

/** Copies a text, and says that it did in its own place. */
export function Copy({ text, label }: { text: string; label: string }) {
  const copy = useCopy();
  const [done, setDone] = useState(false);
  useEffect(() => { const timer = done ? window.setTimeout(() => setDone(false), 2000) : undefined; return () => clearTimeout(timer); }, [done]);
  if (!navigator.clipboard) return null; // Without https the browser gives none.
  return <><button className="icon copy" title={label} aria-label={label} onClick={() => void copy(text).then(setDone)}><Icon name={done ? "check" : "copy"} /></button><span className="said" role="status">{done && t("Copied")}</span></>;
}

/** Does the server explain, with something to copy? Its words are then too many for the notice bar. */
export const explains = (text: string) => /\n\n {4}\S/.test(text);

/** Why something did not work: an explanation, in paragraphs, or the words of a program as they are. */
export function Problem({ text }: { text: string }) {
  if (!explains(text)) return <pre className="bad">{text}</pre>;
  return (
    <div className="rich explained">{text.split("\n\n").map((part, index) => {
      if (!part.startsWith("    ")) return <p key={index}>{inline(part)}</p>;
      const lines = part.replace(/^ {4}/gm, "");
      return <div key={index} className="code">{/* A long list scrolls, from the keyboard too. */}<pre tabIndex={0}>{lines}</pre><Copy text={lines} label={lines.startsWith("cd ") ? t("Copy the commands") : t("Copy the list")} /></div>;
    })}</div>
  );
}

/** What opens a file named in a text, or nothing when there is no such file. */
type Opener = (name: string) => (() => void) | undefined;

function inline(text: string, opener?: Opener): ReactNode[] {
  return text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).map((part, index) => {
    if (part.startsWith("`") && part.length > 2) {
      const name = part.slice(1, -1), open = opener?.(name);
      return open ? <a key={index} className="file" href="#" onClick={(event) => { event.preventDefault(); open(); }}>{name}</a> : <code key={index}>{name}</code>;
    }
    if (part.startsWith("**") && part.length > 4) return <strong key={index}>{part.slice(2, -2)}</strong>;
    return part;
  });
}

const ITEM = /^(\s*)([-*]|\d+\.)\s/;
const depthOf = (item: string) => item.match(ITEM)![1].length;
const numbered = (item: string) => /^\s*\d/.test(item);

/** A list: what is written further in is a list of the step above it. */
function listOf(items: string[], opener?: Opener): ReactNode {
  const steps = items.flatMap((item, at) => at === 0 || depthOf(item) <= depthOf(items[0]) ? [at] : []);
  const content = steps.map((at, n) => {
    const under = items.slice(at + 1, steps[n + 1]);
    return <li key={at}>{inline(items[at].replace(ITEM, ""), opener)}{under.length > 0 && listOf(under, opener)}</li>;
  });
  return numbered(items[0]) ? <ol start={parseInt(items[0], 10)}>{content}</ol> : <ul>{content}</ul>;
}

/** The small part of Markdown that answers use. Everything stays text: no HTML is injected. */
export function Rich({ text, opener }: { text: string; opener?: Opener }) {
  const blocks: ReactNode[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const fence = line.match(/^\s*(`{3,})([^`]*)$/);
    if (fence) {
      const start = ++i;
      const isEnd = (item: string) => /^`{3,}$/.test(item.trim()) && item.trim().length >= fence[1].length;
      while (i < lines.length && !isEnd(lines[i])) i++;
      const block = lines.slice(start, i).join("\n");
      blocks.push(fence[2].trim() === "handoff"
        ? <details key={start} className="handoff"><summary><span>{t("Handoff")}</span><Icon name="chevron" /></summary><pre tabIndex={0}>{block}</pre></details>
        : <div key={start} className="code"><pre>{block}</pre><Copy text={block} label={t("Copy the code")} /></div>);
    } else if (ITEM.test(line)) {
      const start = i;
      const goesOn = (next: string) => ITEM.test(next) && (depthOf(next) > depthOf(line) || (depthOf(next) === depthOf(line) && numbered(next) === numbered(line)));
      while (i + 1 < lines.length && goesOn(lines[i + 1])) i++;
      blocks.push(<Fragment key={start}>{listOf(lines.slice(start, i + 1), opener)}</Fragment>);
    } else if (/^#{1,6}\s/.test(line)) {
      blocks.push(<p key={i}><strong>{inline(line.replace(/^#+\s/, ""), opener)}</strong></p>);
    } else if (line.trim()) {
      const start = i;
      while (i + 1 < lines.length && lines[i + 1].trim() && !/^\s*(```|[-*]\s|\d+\.\s|#{1,6}\s)/.test(lines[i + 1])) i++;
      blocks.push(<p key={start}>{inline(lines.slice(start, i + 1).join("\n"), opener)}</p>);
    }
  }
  return <div className="rich">{blocks}</div>;
}

/** What the browser keeps for the next visit: a browser that keeps nothing is not an error. */
export function stored(key: string, tab = false) {
  try { return (tab ? sessionStorage : localStorage).getItem(key) ?? ""; } catch { return ""; }
}

/** Whether it was kept: the storage may be full or off. With "tab" only this tab sees it, also after the page is read again. */
export function store(key: string, value: string, tab = false) {
  try { (tab ? sessionStorage : localStorage).setItem(key, value); return true; } catch { return false; }
}

/** State that comes back at the next visit. */
/** Only what somebody chose is stored, and at once: a choice survives the window it was made in. */
export function useStored<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try { return JSON.parse(stored(key)) as T; } catch { return initial; }
  });
  const latest = useRef(value);
  const change = useCallback((next: T | ((old: T) => T)) => {
    latest.current = next instanceof Function ? next(latest.current) : next;
    store(key, JSON.stringify(latest.current));
    setValue(latest.current);
  }, [key]);
  return [value, change] as const;
}

/** The arrows and Enter in a tree, given the rows in sight. */
export function moveInTree<R extends { depth: number; open?: boolean }>(event: KeyboardEvent, rows: R[], row: R | undefined, act: { select: (row: R) => void; toggle: (row: R) => void; activate: (row: R) => void }) {
  const index = row ? rows.indexOf(row) : -1;
  const above = row && rows.slice(0, index).findLast((item) => item.depth < row.depth);
  const next: Record<string, R | undefined> = { ArrowDown: rows[Math.min(index + 1, rows.length - 1)], ArrowUp: rows[Math.max(index - 1, 0)], Home: rows[0], End: rows[rows.length - 1], ArrowLeft: row?.open ? undefined : above };
  if (event.key === "Enter" || event.key === "F4") { if (row) act.activate(row); }
  else if (row && (event.key === "ArrowRight" ? row.open === false : event.key === "ArrowLeft" && row.open)) act.toggle(row);
  else if (event.key in next) { const target = next[event.key]; if (target) act.select(target); }
  else if (event.key !== "ArrowRight") return;
  event.preventDefault();
}
