import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { type Project, type WorkComment, type WorkState, api, useResource } from "./api";
import { COLUMNS, type Face } from "./board";
import { t } from "./i18n";
import { Icon, type IconName } from "./icons";
import { ContextMenu, type MenuItem } from "./menubar";
import { submitKey } from "./review";
import { Confirm, Dialog, Field, Rich, moment, useAction } from "./ui";

const PRIORITIES: [string, string][] = [["", t("None|priority")], ["P1", t("High|priority")], ["P2", t("Medium|priority")], ["P3", t("Low|priority")]];

// --- what is written and not yet saved -----------------------------------------------------------
const drafts = new Map<string, unknown>();
/** What somebody writes here is still there when its dialog is closed before saving, as long as the page is open. */
function useDraft<T>(key: string) {
  const [draft, show] = useState(() => drafts.get(key) as T | undefined);
  const write = (next: T | undefined) => { if (next === undefined) drafts.delete(key); else drafts.set(key, next); show(next); };
  return [draft, write] as const;
}

const MARKS: [IconName, string, string, string][] = [["heading", t("Heading"), "### ", ""], ["bold", t("Bold"), "**", "**"], ["list", t("List"), "- ", ""], ["code", t("Code"), "`", "`"]];
/** A text with its marks: a small bar writes them, and the preview shows what they do. */
function Writer({ label, value, onChange }: { label: string; value: string; onChange: (text: string) => void }) {
  const area = useRef<HTMLTextAreaElement>(null);
  const [preview, setPreview] = useState(false);
  // Around what is selected, or in front of the line.
  const mark = (before: string, after: string) => {
    const { selectionStart: from, selectionEnd: to } = area.current!;
    const start = after ? from : value.lastIndexOf("\n", from - 1) + 1;
    // Written at once: the selection goes back before the next key.
    flushSync(() => onChange(value.slice(0, start) + before + value.slice(start, to) + after + value.slice(to)));
    area.current!.focus(); area.current!.setSelectionRange(from + before.length, to + before.length);
  };
  return (
    <div className="writer">
      <div className="writing" role="group" aria-label={t("Format")}>
        {MARKS.map(([icon, name, before, after]) => <button key={icon} type="button" className="icon" title={name} aria-label={name} disabled={preview} onClick={() => mark(before, after)}><Icon name={icon} /></button>)}
        <span className="grow" /><button type="button" className="text" aria-pressed={preview} onClick={() => setPreview(!preview)}>{t("Preview")}</button></div>
      {preview ? <div className="previewed"><Rich text={value} /></div> : <textarea ref={area} aria-label={label} rows={9} maxLength={20000} value={value} onChange={(event) => onChange(event.target.value)} />}
    </div>
  );
}

// --- a new one -----------------------------------------------------------------------------------
type Text = { title: string; description: string };

/** One line and Enter are enough: the rest can wait. */
export function NewItem({ project, onClose, onDone }: { project: Project; onClose: () => void; onDone: () => void }) {
  const { busy, run } = useAction();
  const [draft, write] = useDraft<Text>(`new-${project.id}`);
  const { title, description } = draft ?? { title: "", description: "" };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (await run(() => api(`projects/${project.id}/backlog/`, "POST", { title, description, state: "todo" }), t("Added in “{0}”.", t("To do")))) { write(undefined); onDone(); }
  };
  return (
    <Dialog title={t("New item")} onClose={onClose}>
      <form onSubmit={(event) => void save(event)}>
        <Field label={t("Title")}><input required maxLength={200} pattern=".*\S.*" value={title} onChange={(event) => write({ title: event.target.value, description })} /></Field>
        <Field label={t("Description")}><textarea rows={5} maxLength={20000} value={description} onChange={(event) => write({ title, description: event.target.value })} /></Field>
        <button className="primary" disabled={busy}>{t("Create")}</button>
      </form>
    </Dialog>
  );
}

// --- the comments --------------------------------------------------------------------------------
function Comments({ base, hint }: { base: string; hint?: string }) {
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

// --- the card itself -----------------------------------------------------------------------------
/** The dialog of a card: what it is, what to do with it, what is known of it at the side. */
function Sheet({ title, head, menu, side, onClose, children }: { title: string; head: ReactNode; menu: MenuItem[]; side: ReactNode; onClose: () => void; children: ReactNode }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const main = useRef<HTMLDivElement>(null);
  // The button that had the keyboard may be gone with what it did.
  useEffect(() => { if (document.activeElement === document.body) main.current!.querySelector<HTMLElement>("[data-first]")?.focus({ preventScroll: true }); });
  const more = <button className="icon" title={t("Other actions")} aria-label={t("Other actions")} aria-haspopup="menu" onClick={(event) => { const { right, bottom } = event.currentTarget.getBoundingClientRect(); setAt({ x: right - 180, y: bottom + 4 }); }}><Icon name="dots" /></button>;
  return (
    <Dialog title={title} className="sheet" onClose={onClose} head={<>{head}<span className="grow" />{menu.length > 0 && more}</>}>
      <div className="sheet-body"><div className="sheet-main" ref={main}>{children}</div>{side}</div>
      {at && <ContextMenu at={at} items={menu} onClose={() => setAt(null)} />}
    </Dialog>
  );
}

/** An item written by hand: all of it can be changed here. `gone` when somebody else deleted it. */
export function ItemCard({ project, face, gone, onClose }: { project: Project; face: Face; gone: boolean; onClose: () => void }) {
  const item = face.item!;
  const base = `projects/${project.id}/backlog/${item.id}/`;
  const { busy, run } = useAction();
  // On its own: one does not wait for the other, and what is asked while an action runs is not done.
  const ranking = useAction();
  const [draft, write] = useDraft<Text>(base);
  const [removing, setRemoving] = useState(false);
  const change = (values: Partial<Text> & { state?: WorkState }) => run(() => api(base, "PATCH", values));
  const save = async (event: FormEvent) => { event.preventDefault(); if (await change(draft!)) write(undefined); };
  const side = (
    <aside className="sheet-side">
      <dl className="facts"><div><dt>{t("Priority")}</dt><dd><select aria-label={t("Priority")} disabled={gone} value={item.priority} onChange={(event) => { const priority = event.target.value; void ranking.run(() => api(base, "PATCH", { priority })); }}>{PRIORITIES.map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select></dd></div></dl>
      <p className="muted">{item.author ? t("Created by {0}, {1}", item.author, moment(item.created_at)) : t("Created {0}", moment(item.created_at))}</p>
    </aside>);
  return (
    <Sheet title={item.title} onClose={onClose} side={side} head={<span className="muted">{t("Item by hand")}</span>} menu={gone ? [] : [{ label: t("Delete…"), run: () => setRemoving(true) }]}>
      {gone && <div className="notice waits" role="status">{t("This item is not on the board any more: somebody deleted it.")}</div>}
      {draft && !gone
        ? <form onSubmit={(event) => void save(event)}>
          <Field label={t("Title")}><input required maxLength={200} pattern=".*\S.*" data-first value={draft.title} onChange={(event) => write({ ...draft, title: event.target.value })} /></Field>
          <section><h3>{t("Description")}</h3><Writer label={t("Description")} value={draft.description} onChange={(description) => write({ ...draft, description })} /></section>
          <div className="row"><button className="primary" disabled={busy}>{t("Save")}</button><button type="button" onClick={() => write(undefined)}>{t("Cancel")}</button></div></form>
        : <>
          <div className="headline"><h2 tabIndex={-1} data-first>{item.title}</h2>{!gone && <button className="text" onClick={() => write({ title: item.title, description: item.description })}>{t("Edit")}</button>}</div>
          {!gone && <div className="do">
            <select aria-label={t("Column")} value={face.state} onChange={(event) => void change({ state: event.target.value as WorkState })}>{COLUMNS.map(([state, name]) => <option key={state} value={state}>{name}</option>)}</select>
            {face.state === "review" && <button className="primary" disabled={busy} onClick={() => void change({ state: "done" })}>{t("Mark as done")}</button>}</div>}
          <section><h3>{t("Description")}</h3>{item.description ? <Rich text={item.description} /> : <p className="muted">{t("None yet.")}</p>}</section></>}
      {!gone && <Comments base={base} />}
      {removing && <Confirm title={t("Delete this item?")} text={item.comments ? t("“{0}” is deleted with its comments. It cannot be undone.", item.title) : t("“{0}” is deleted. It cannot be undone.", item.title)} action={t("Delete")} onClose={() => setRemoving(false)}
        onYes={() => { setRemoving(false); void run(() => api(base, "DELETE"), t("Item deleted.")).then((ok) => { if (ok) { write(undefined); onClose(); } }); }} />}
    </Sheet>
  );
}
