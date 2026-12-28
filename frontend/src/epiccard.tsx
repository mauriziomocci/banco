import { type CSSProperties, type ReactNode, useRef } from "react";
import type { Epic, EpicGroup, EpicLine, Project } from "./api";
import { COLUMNS, type Face, addLine, bring, changeLine, epicKey, lineFace, linesOf, taskOf } from "./board";
import { t } from "./i18n";
import { type Goal, Headline, PRIORITIES, Sheet, prepareDraft, useDraft } from "./sheet";
import { useAction } from "./ui";

/** What the page of an epic does. Every key is the one of a card, and opens it. */
type Acts = { onOpen: (key: string) => void; onBring: (lines: EpicLine[]) => void; onAdd: (group: EpicGroup, text: string) => Promise<boolean> };

/** A new item, at the end of its section. The field stays: often there is another one to write. */
function NewLine({ draft, busy, onWrite, onSave, onCancel }: { draft: string; busy: boolean; onWrite: (text: string) => void; onSave: () => void; onCancel: () => void }) {
  return (
    <form className="do" onSubmit={(event) => { event.preventDefault(); if (draft.trim()) onSave(); }}>
      <input autoFocus className="wide" maxLength={500} aria-label={t("Text of the new item")} placeholder={t("Text of the new item")} value={draft} onChange={(event) => onWrite(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onCancel(); } }} />
      <button className="primary" disabled={busy || !draft.trim()}>{t("Add")}</button><button type="button" onClick={onCancel}>{t("Cancel")}</button>
    </form>
  );
}

function Row({ face, onOpen }: { face: Face; onOpen: (key: string) => void }) {
  const waits = face.line!.waits.length > 0 && t("Waits for {0}", face.line!.waits.join(", "));
  const column = face.state === "done" ? t("Done|item") : COLUMNS.find(([state]) => state === face.state)![1];
  return <li><button onClick={() => onOpen(face.key)}><span className="id">{face.number}</span><span className="grow">{face.title}</span><span className="where">{face.note || waits || face.warning || column}</span></button></li>;
}

function Section({ epic, group, at, still, busy, onOpen, onBring, onAdd }: { epic: Epic; group: EpicGroup; at: number; still: boolean; busy: boolean } & Acts) {
  const [draft, write] = useDraft<string>(`new-${epicKey(epic)}-${at}`);
  const add = useRef<HTMLButtonElement>(null);
  const twins = [...new Set(group.items.map((line) => line.title))].map((title) => linesOf(epic).filter((line) => line.title === title)).filter((same) => same.length > 1);
  const open = group.items.filter((line) => !line.done);
  const priority = PRIORITIES.find(([value]) => value && value === group.priority)?.[1];
  const edit = (line: EpicLine) => { const { key } = lineFace(epic, line); prepareDraft(key, { text: line.title, raw: line.raw }); onOpen(key); };
  return (
    <section className="story">
      <h3><span className="grow">{group.title || t("Without a section")}{priority && ` · ${priority}`}</span>
        {/* Before the first heading there is no section to add to. */}
        {still && group.line > 0 && <button ref={add} onClick={() => write(draft ?? "")}>{t("New item here")}</button>}
        {still && open.length > 0 && group.items.every((line) => !line.card) && <button disabled={busy || twins.length > 0} onClick={() => onBring(open)}>{t("Bring to the board")}</button>}</h3>
      {twins.map((same) => {
        const last = same.filter((line) => group.items.includes(line)).at(-1)!;
        return <div key={last.line} className="notice waits"><span className="grow">{t("{0} have the same text: change one of them.", same.map((line) => line.number || line.title).join(", "))}</span>{still && <button onClick={() => edit(last)}>{t("Edit {0}", last.number || last.title)}</button>}</div>;
      })}
      <ol>{group.items.map((line) => <Row key={line.line} face={lineFace(epic, line)} onOpen={onOpen} />)}</ol>
      {still && draft !== undefined && <NewLine draft={draft} busy={busy} onWrite={write} onCancel={() => { write(undefined); add.current?.focus(); }} onSave={() => void onAdd(group, draft).then((ok) => { if (ok) write(""); })} />}
    </section>
  );
}

/** The copy that is on screen, when the epic changed in more than one. */
function Copies({ epic, copies, onOpen }: { epic: Epic; copies: Epic[]; onOpen: (key: string) => void }) {
  return (
    <div className="do"><label htmlFor="copy">{t("Copy|of an epic")}</label><select id="copy" className="wide" value={epicKey(epic)} onChange={(event) => onOpen(event.target.value)}>
      {copies.map((copy) => <option key={epicKey(copy)} value={epicKey(copy)}>{copy.copy ? t("Conversation “{0}”", copy.copy) : t("Project folder")}</option>)}</select></div>
  );
}

type EpicProps = { project: Project; face: Face; copies: Epic[]; tint?: CSSProperties; gone: boolean; onModels?: () => void; onOpen: (key: string) => void; onGo: (goal: Goal) => void; onStale: () => void; onClose: () => void };

/** An epic: how far it is, what comes next, and its items in the order of the file. `onModels` is there when no model is connected yet. */
export function EpicCard({ project, face, copies, tint, gone, onModels, onOpen, onGo, onStale, onClose }: EpicProps) {
  const epic = face.source!;
  const { busy, run } = useAction();
  const lines = linesOf(epic);
  const next = lines.find((line) => !line.done && ["backlog", "todo"].includes(line.state));
  const act = async (action: () => Promise<unknown>) => { const ok = await run(action); if (!ok) onStale(); return ok; };
  const visit = (at: Goal["at"]) => void run(async () => onGo({ task: await taskOf(project, epic), at }));
  const several = copies.length > 1 && !gone;
  const file = `${epic.path}/tasks.md`;
  // What stops the work comes first, with the button that leads out of it.
  const [stop, way]: [string, ReactNode] = gone ? [t("This epic is not here any more: somebody removed it, or put away its conversation."), null]
    : epic.error ? [epic.error, <button className="primary" onClick={() => visit({ path: file })}>{t("Open tasks.md")}</button>]
    : epic.busy ? [t("The agent is working on this epic. Wait until it finishes, or stop it from the conversation. Meanwhile you can read and comment."), <button className="primary" onClick={() => visit("talk")}>{t("Open the conversation")}</button>]
    : epic.conflict ? [t("Git left a conflict in tasks.md. Until it is resolved, the items can only be read."), <button className="primary" onClick={() => visit({ path: file })}>{t("Resolve the conflict")}</button>]
    : onModels ? [t("Add a model first: it is needed to write in this epic and to have the agent do it. Meanwhile you can read it, and use the items by hand."), <button className="primary" onClick={onModels}>{t("Add a model")}</button>]
    : ["", next && <button className="primary" disabled={busy} onClick={() => void act(() => changeLine(project, epic, next, { action: "take" }))}>{t("Do the next one: {0}", next.number || next.title)}</button>];
  return (
    <Sheet title={epic.title} onClose={onClose} head={<span className="label plain"><i style={tint} /><span>{lines.length ? t("Epic, {0} of {1} done", lines.filter((line) => line.done).length, lines.length) : t("Epic")}</span></span>}>
      <Headline title={epic.title} />
      {several && <Copies epic={epic} copies={copies} onOpen={onOpen} />}
      {!gone && <div className="do">{way}<button onClick={() => visit({ path: `${epic.path}/spec.md` })}>{t("Open the specification")}</button></div>}
      {several && <div className="notice" role="status">{t("This epic changed in more than one place. The copies come together when you merge the branch.")}</div>}
      {stop && <div className={`notice ${epic.error || epic.conflict ? "waits" : ""}`} role="status">{stop}</div>}
      {!lines.length && !epic.error && <p className="muted">{t("It has no items yet: Spec Kit writes them in tasks.md.")}</p>}
      {epic.groups.map((group, at) => <Section key={at} epic={epic} group={group} at={at} still={!stop} busy={busy} onOpen={onOpen} onBring={(open) => void act(() => bring(project, epic, open))} onAdd={(section, text) => act(() => addLine(project, epic, section, text))} />)}
    </Sheet>
  );
}
