import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { type WorkComment, type WorkState, api, useResource } from "./api";
import { COLUMNS } from "./board";
import { t } from "./i18n";
import { Icon } from "./icons";
import { ContextMenu, type MenuItem } from "./menubar";
import { submitKey } from "./review";
import { Confirm, Dialog, moment, useAction } from "./ui";

/** The place of the work that a card leads to: a conversation, its changes, or one of its files. */
export type Goal = { task: number; at: "talk" | "changes" | { path: string } };

export const PRIORITIES: [string, string][] = [["", t("None|priority")], ["P1", t("High|priority")], ["P2", t("Medium|priority")], ["P3", t("Low|priority")]];

// --- what is written and not yet saved -----------------------------------------------------------
const drafts = new Map<string, unknown>();
/** What somebody writes here is still there when its dialog is closed before saving, as long as the page is open. */
export function useDraft<T>(key: string) {
  const [draft, show] = useState(() => drafts.get(key) as T | undefined);
  const write = (next: T | undefined) => { if (next === undefined) drafts.delete(key); else drafts.set(key, next); show(next); };
  return [draft, write] as const;
}

/** A text that is already being corrected when its card opens, unless somebody had begun. */
export const prepareDraft = (key: string, value: unknown) => { if (!drafts.has(key)) drafts.set(key, value); };

// --- the card itself -----------------------------------------------------------------------------
/** The dialog of a card: what it is, what to do with it, what is known of it at the side. */
export function Sheet({ title, head, menu = [], side, onClose, children }: { title: string; head: ReactNode; menu?: MenuItem[]; side?: ReactNode; onClose: () => void; children: ReactNode }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const main = useRef<HTMLDivElement>(null);
  // The button that had the keyboard may be gone with what it did.
  useEffect(() => { if (document.activeElement === document.body) main.current!.querySelector<HTMLElement>("[data-first]")?.focus({ preventScroll: true }); });
  const more = <button className="icon" title={t("Other actions")} aria-label={t("Other actions")} aria-haspopup="menu" onClick={(event) => { const { right, bottom } = event.currentTarget.getBoundingClientRect(); setAt({ x: right - 180, y: bottom + 4 }); }}><Icon name="dots" /></button>;
  return (
    <Dialog title={title} className="sheet" onClose={onClose} head={<>{head}<span className="grow" />{menu.length > 0 && more}</>}>
      <div className={`sheet-body ${side ? "" : "alone"}`}><div className="sheet-main" ref={main}>{children}</div>{side}</div>
      {at && <ContextMenu at={at} items={menu} onClose={() => setAt(null)} />}
    </Dialog>
  );
}

export function DeleteItem({ title, comments, onYes, onClose }: { title: string; comments: number; onYes: () => void; onClose: () => void }) {
  const text = comments ? t("“{0}” is deleted with its comments. It cannot be undone.", title) : t("“{0}” is deleted. It cannot be undone.", title);
  return <Confirm title={t("Delete this item?")} text={text} action={t("Delete")} onYes={onYes} onClose={onClose} />;
}

export function Headline({ title, onEdit }: { title: string; onEdit?: () => void }) {
  return <div className="headline"><h2 tabIndex={-1} data-first>{title}</h2>{onEdit && <button className="text" onClick={onEdit}>{t("Edit")}</button>}</div>;
}

/** Of which epic a card is, in the row above it, and the way to its page. */
export function EpicLabel({ title, tint, onOpen, children }: { title: string; tint?: CSSProperties; onOpen?: () => void; children: ReactNode }) {
  const name = <><i style={tint} /><span>{title}</span></>;
  return <>{onOpen ? <button className="label" onClick={onOpen}>{name}</button> : <span className="label">{name}</span>}<span className="muted">{children}</span></>;
}

/** The columns, and where the item cannot be put. */
export function ColumnSelect({ value, allowed, disabled, onChange }: { value: WorkState; allowed?: WorkState[]; disabled?: boolean; onChange: (state: WorkState) => void }) {
  return (
    <select aria-label={t("Column")} disabled={disabled} value={value} onChange={(event) => onChange(event.target.value as WorkState)}>
      {COLUMNS.map(([state, name]) => <option key={state} value={state} disabled={allowed && state !== value && !allowed.includes(state)}>{name}</option>)}</select>
  );
}

// --- the comments --------------------------------------------------------------------------------
export function Comments({ base, hint }: { base: string; hint?: string }) {
  const { busy, run } = useAction();
  const { data, error } = useResource<WorkComment[]>(`${base}comments/`, (event) => event.type === "tasks");
  const [draft, write] = useDraft<string>(`${base}comments/`);
  const [removing, setRemoving] = useState<WorkComment | null>(null);
  const body = draft ?? "";
  const send = async () => { if (body.trim() && await run(() => api(`${base}comments/`, "POST", { body }))) write(undefined); };
  return (
    <section>
      <h3>{t("Comments")}</h3>
      {error && <p className="bad" role="alert">{error}</p>}
      {data && data.length > 0 && <ol className="talked">{data.map((comment) => (
        <li key={comment.id}><span className="face" aria-hidden="true">{comment.author.slice(0, 2).toUpperCase()}</span>
          <div className="grow"><b>{comment.author || t("Deleted account")}</b> <span className="muted">{moment(comment.created_at)}</span><p className="plain">{comment.body}</p></div>
          {comment.mine && <button className="text" disabled={busy} onClick={() => setRemoving(comment)}>{t("Delete")}</button>}</li>))}</ol>}
      <form onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <textarea aria-label={t("New comment")} placeholder={t("Write a comment")} rows={2} maxLength={4000} value={body} onChange={(event) => write(event.target.value)} onKeyDown={submitKey(() => void send())} />
        {hint && <small className="muted">{hint}</small>}
        <button disabled={busy || !body.trim()}>{t("Comment")}</button></form>
      {removing && <Confirm title={t("Delete this comment?")} text={removing.body.slice(0, 200)} action={t("Delete")} onClose={() => setRemoving(null)}
        onYes={() => { const { id } = removing; setRemoving(null); void run(() => api(`${base}comments/${id}/`, "DELETE")); }} />}
    </section>
  );
}
