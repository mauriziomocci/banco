import { type FormEvent, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { type Project, type TaskItem, type WorkState, api, titleOf } from "./api";
import type { Face } from "./board";
import { t } from "./i18n";
import { Icon, type IconName } from "./icons";
import { type Job, handOver, requestOf } from "./request";
import { ColumnSelect, Comments, DeleteItem, type Goal, Headline, PRIORITIES, Sheet, useDraft } from "./sheet";
import { Dialog, Field, Rich, moment, useAction } from "./ui";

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

/** The next thing to do with an item by hand, which depends on its column and on whether it has a conversation. */
function ItemActions({ state, talk, busy, onTake, onDone, onGo, onModels }: { state: WorkState; talk?: TaskItem; busy: boolean; onTake: () => void; onDone: () => void; onGo: (goal: Goal) => void; onModels?: () => void }) {
  if (state === "review") return <><button className="primary" disabled={busy} onClick={onDone}>{t("Mark as done")}</button>{talk && <button onClick={() => onGo({ task: talk.id, at: "changes" })}>{t("Look at the changes")}</button>}</>;
  if (state === "blocked" || state === "done") return null;
  if (state === "doing" && talk) return <button className="primary" onClick={() => onGo({ task: talk.id, at: "talk" })}>{t("Open the conversation")}</button>;
  if (onModels) return <><button className="primary" onClick={onModels}>{t("Add a model")}</button><span className="muted">{t("To have the agent do it, add a model first.")}</span></>;
  return <button className="primary" disabled={busy} onClick={onTake}>{t("Have the agent do it")}</button>;
}

type ItemProps = { project: Project; face: Face; tasks: TaskItem[]; gone: boolean; onJob: (job: Job) => void; onGo: (goal: Goal) => void; onModels?: () => void; onClose: () => void };
/** An item written by hand: all of it can be changed here. `gone` when somebody else deleted it. */
export function ItemCard({ project, face, tasks, gone, onJob, onGo, onModels, onClose }: ItemProps) {
  const item = face.item!;
  const talk = tasks.find((task) => task.id === item.task && !task.archived);
  const base = `projects/${project.id}/backlog/${item.id}/`;
  const { busy, run } = useAction();
  // On its own: one does not wait for the other, and what is asked while an action runs is not done.
  const ranking = useAction();
  const [draft, write] = useDraft<Text>(base);
  const [removing, setRemoving] = useState(false);
  const change = (values: Partial<Text> & { state?: WorkState }) => run(() => api(base, "PATCH", values));
  const save = async (event: FormEvent) => { event.preventDefault(); if (await change(draft!)) write(undefined); };
  const begin = (spec: boolean) => void run(async () => onJob({ item, text: await requestOf(project, item, spec), spec }));
  // Sent back, it goes on where its work is: another conversation would start without it.
  const again = (task: number) => void run(async () => { const text = await requestOf(project, item, false); await handOver(item, project, task); await api(`tasks/${task}/messages/`, "POST", { text }); });
  const menu = gone ? [] : [...(talk || onModels ? [] : [{ label: t("Write a specification"), run: () => begin(true) }]), { label: t("Delete…"), run: () => setRemoving(true) }];
  const side = (
    <aside className="sheet-side">
      <dl className="facts"><div><dt>{t("Priority")}</dt><dd><select aria-label={t("Priority")} disabled={gone} value={item.priority} onChange={(event) => { const priority = event.target.value; void ranking.run(() => api(base, "PATCH", { priority })); }}>{PRIORITIES.map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select></dd></div>
        {talk && <div><dt>{t("Conversation")}</dt><dd><button className="link" onClick={() => onGo({ task: talk.id, at: "talk" })}>{titleOf(talk)}</button></dd></div>}</dl>
      <p className="muted">{item.author ? t("Created by {0}, {1}", item.author, moment(item.created_at)) : t("Created {0}", moment(item.created_at))}</p>
    </aside>);
  return (
    <Sheet title={item.title} onClose={onClose} side={side} head={<span className="muted">{t("Item by hand")}</span>} menu={menu}>
      {gone && <div className="notice waits" role="status">{t("This item is not on the board any more: somebody deleted it.")}</div>}
      {draft && !gone
        ? <form onSubmit={(event) => void save(event)}>
          <Field label={t("Title")}><input required maxLength={200} pattern=".*\S.*" data-first value={draft.title} onChange={(event) => write({ ...draft, title: event.target.value })} /></Field>
          <section><h3>{t("Description")}</h3><Writer label={t("Description")} value={draft.description} onChange={(description) => write({ ...draft, description })} /></section>
          <div className="row"><button className="primary" disabled={busy}>{t("Save")}</button><button type="button" onClick={() => write(undefined)}>{t("Cancel")}</button></div></form>
        : <>
          <Headline title={item.title} onEdit={gone ? undefined : () => write({ title: item.title, description: item.description })} />
          {!gone && <div className="do">
            <ColumnSelect value={face.state} onChange={(state) => void change({ state })} />
            <ItemActions state={face.state} talk={talk} busy={busy} onTake={() => talk ? again(talk.id) : begin(false)} onDone={() => void change({ state: "done" })} onGo={onGo} onModels={onModels} /></div>}
          <section><h3>{t("Description")}</h3>{item.description ? <Rich text={item.description} /> : <p className="muted">{t("None yet.")}</p>}</section></>}
      {!gone && <Comments base={base} />}
      {removing && <DeleteItem title={item.title} comments={item.comments} onClose={() => setRemoving(false)} onYes={() => { setRemoving(false); void run(() => api(base, "DELETE"), t("Item deleted.")).then((ok) => { if (ok) { write(undefined); onClose(); } }); }} />}
    </Sheet>
  );
}
