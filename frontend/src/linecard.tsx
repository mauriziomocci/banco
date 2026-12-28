import { type CSSProperties, useContext, useEffect, useState } from "react";
import { type Epic, type Project, type TaskItem, type WorkItem, type WorkState, api } from "./api";
import { COLUMNS, type Face, bring, changeLine, columnsFor, isLocked, linesOf, moveLine, taskOf } from "./board";
import { t } from "./i18n";
import type { MenuItem } from "./menubar";
import { EvidenceList } from "./method";
import { submitKey } from "./review";
import { ColumnSelect, Comments, DeleteItem, EpicLabel, type Goal, Headline, PRIORITIES, Sheet, useDraft } from "./sheet";
import { Confirm, Field, Notice, Rich, moment, useAction } from "./ui";

// --- an item of a specification ------------------------------------------------------------------
const NO_PROOF = t("None yet. The agent ticks the item only after a check that succeeded.");

type LineProps = { project: Project; face: Face; tint?: CSSProperties; card?: WorkItem; tasks: TaskItem[]; gone: boolean; onEpic: () => void; onGo: (goal: Goal) => void; onStale: () => void; onClose: () => void };

/** Why the item is as it is, and what to do now. */
function LineNotice({ face, number }: { face: Face; number: string }) {
  const { source, line } = face as Required<Face>;
  const twins = linesOf(source).filter((other) => other.title === line.title).map((other) => other.number || other.title);
  const [kind, text] = source.busy ? ["", line.state === "doing" ? t("The agent is working on it now. Until it finishes, the text and the column cannot be changed; the comments can.") : t("The agent is working on this epic. Until it finishes, the text and the column cannot be changed; the comments can.")]
    : source.conflict ? ["waits", t("Git left a conflict in tasks.md. Until it is resolved, the items can only be read.")]
    : line.state === "review" ? ["", t("The line in tasks.md is ticked. Read the work again, then mark it as done; if it is not right, write a comment and put it back in “To do”.")]
    : twins.length > 1 ? ["waits", t("{0} have the same text: change one of them.", twins.join(", "))]
    : line.waits.length ? ["waits", t("{0} waits for {1}. It can start when they are done.", number, line.waits.join(", "))] : ["", ""];
  return text ? <div className={`notice ${kind}`} role="status">{text}</div> : null;
}

/** The text of a line. If somebody changes the line meanwhile, both are in sight before saving again. */
function LineText({ number, now, draft, busy, onWrite, onSave, onCancel }: { number: string; now: { title: string; raw: string }; draft: LineDraft; busy: boolean; onWrite: (text: string) => void; onSave: () => void; onCancel: () => void }) {
  const notify = useContext(Notice);
  const outdated = draft.raw !== now.raw;
  // It says it better than the refusal of the server, that asks to open the file again.
  useEffect(() => { if (outdated) notify(""); }, [outdated]);
  return (
    <form onSubmit={(event) => { event.preventDefault(); onSave(); }}>
      {outdated && <><div className="notice bad" role="alert">{t("This item changed while you were writing. Your text is still here: compare it with the new one, then save again.")}</div>
        <section><h3>{t("Now in tasks.md")}</h3><blockquote>{now.title}</blockquote></section></>}
      <Field label={t("Text of the item")} hint={number ? t("It changes its line in tasks.md. The number is still {0}.", number) : t("It changes its line in tasks.md.")}>
        <textarea required rows={3} maxLength={500} data-first value={draft.text} onChange={(event) => onWrite(event.target.value)} onKeyDown={submitKey(onSave)} /></Field>
      <div className="row"><button className="primary" disabled={busy || !draft.text.trim()}>{t("Save")}</button><button type="button" onClick={onCancel}>{t("Cancel")}</button></div>
    </form>
  );
}

type LineDraft = { text: string; raw: string };

/** What is known of the item, and the way to its conversation. */
function LineSide({ face, card, tasks, onTalk }: { face: Face; card?: WorkItem; tasks: TaskItem[]; onTalk: () => void }) {
  const { source: epic, line } = face as Required<Face>;
  const group = epic.groups.find((other) => other.items.includes(line))!;
  const talk = tasks.find((task) => task.id === epic.task);
  const priority = PRIORITIES.find(([value]) => value && value === group.priority)?.[1];
  return (
    <aside className="sheet-side">
      <dl className="facts">
        <div><dt>{group.story ? t("Story") : t("Section")}</dt><dd>{group.title || t("Without a section")}</dd></div>
        {priority && <div><dt>{t("Priority")}</dt><dd>{priority}</dd></div>}
        <div><dt>{t("Conversation")}</dt><dd><button className="link" onClick={() => onTalk()}>{talk && !talk.in_place ? talk.title : t("Project folder")}</button></dd></div></dl>
      {card && <p className="muted">{t("On the board since {0}", moment(card.created_at))}</p>}
    </aside>
  );
}

type LineActs = { onMove: (state: WorkState) => void; onTake: () => void; onBring: () => void; onVisit: (at: Goal["at"]) => void };
/** The column, and the next thing to do in it. */
function LineActions({ face, busy, onMove, onTake, onBring, onVisit }: { face: Face; busy: boolean } & LineActs) {
  const { source: epic, line } = face as Required<Face>;
  const next = epic.busy ? <button className="primary" onClick={() => onVisit("talk")}>{t("Open the conversation")}</button>
    : epic.conflict ? <button className="primary" onClick={() => onVisit({ path: `${epic.path}/tasks.md` })}>{t("Resolve the conflict")}</button>
    : line.state === "review" ? <><button className="primary" disabled={busy} onClick={() => onMove("done")}>{t("Mark as done")}</button><button onClick={() => onVisit("changes")}>{t("Look at the changes")}</button></>
    : ["backlog", "todo", "doing"].includes(line.state) ? <button className="primary" disabled={busy} onClick={onTake}>{t("Have the agent do it")}</button> : null;
  return (
    <div className="do"><ColumnSelect value={line.state} allowed={columnsFor(line)} disabled={isLocked(epic)} onChange={onMove} />{next}
      {line.state === "backlog" && !isLocked(epic) && <button disabled={busy} onClick={onBring}>{t("Bring to the board")}</button>}</div>
  );
}

/** An item of a specification: its text and its tick are in tasks.md, its column and its comments in Banco. */
export function LineCard({ project, face, tint, card, tasks, gone, onEpic, onGo, onStale, onClose }: LineProps) {
  const { source: epic, line } = face as Required<Face>;
  const { busy, run } = useAction();
  const [draft, write] = useDraft<LineDraft>(face.key);
  const [dropping, setDropping] = useState<"card" | "line" | null>(null);
  const still = !gone && !isLocked(epic);
  // A refusal may mean that the file is not the one on screen: it is read again.
  const act = async (action: () => Promise<unknown>, done?: string) => { const ok = await run(action, done); if (!ok) onStale(); return ok; };
  const change = (values: Parameters<typeof changeLine>[3], done?: string) => act(() => changeLine(project, epic, line, values), done);
  const move = (state: WorkState) => void act(() => moveLine(project, epic, line, state));
  const save = async () => { if (await change({ action: "edit", text: draft!.text })) write(undefined); };
  const visit = (at: Goal["at"]) => void run(async () => onGo({ task: await taskOf(project, epic), at }));
  const settled = line.state !== "doing" && line.state !== "review";
  const menu: MenuItem[] = !still ? [] : [
    { label: t("Move up in tasks.md"), run: () => void change({ action: "move", step: -1 }) }, { label: t("Move down in tasks.md"), run: () => void change({ action: "move", step: 1 }) },
    ...(line.card && settled ? [{ label: t("Take off the board…"), run: () => setDropping("card") }] : []), { label: t("Remove from tasks.md…"), run: () => setDropping("line") }];
  return (
    <Sheet title={line.title} onClose={onClose} side={<LineSide face={face} card={card} tasks={tasks} onTalk={() => visit("talk")} />} menu={menu} head={<EpicLabel title={epic.title} tint={tint} onOpen={onEpic}>{line.number}</EpicLabel>}>
      {gone && <div className="notice waits" role="status">{t("This item is not in tasks.md any more: somebody removed it, or wrote it again.")}</div>}
      {draft && still
        ? <LineText number={line.number} now={line} draft={draft} busy={busy} onWrite={(text) => write({ ...draft, text })} onSave={() => void save()} onCancel={() => write(undefined)} />
        : <>
          <Headline title={line.title} onEdit={still ? () => write({ text: line.title, raw: line.raw }) : undefined} />
          {!gone && <LineActions face={face} busy={busy} onMove={move} onTake={() => void change({ action: "take" })} onBring={() => void act(() => bring(project, epic, [line]))} onVisit={visit} />}
          {!gone && <LineNotice face={face} number={line.number} />}</>}
      <section><h3>{t("Details")}<button className="text" onClick={() => visit({ path: `${epic.path}/tasks.md` })}>{t("Open tasks.md")}</button></h3>{line.details ? <Rich text={line.details} /> : <p className="muted">{t("None in tasks.md.")}</p>}</section>
      <section><h3>{t("Evidence")}</h3>{epic.task && line.evidence.length ? <EvidenceList task={{ id: epic.task }} only={line.evidence} none={NO_PROOF} /> : <p className="muted">{NO_PROOF}</p>}</section>
      {line.card ? <Comments base={`projects/${project.id}/backlog/${line.card}/`} hint={epic.busy ? t("The agent will read it the next time it takes this item. To talk to it now, open the conversation.") : undefined} />
        : <section><h3>{t("Comments")}</h3><p className="muted">{t("Bring the item to the board to comment on it.")}</p></section>}
      {dropping === "card" && <Confirm title={t("Take this item off the board?")} text={t("“{0}” stays in tasks.md. Its comments are deleted.", line.title)} action={t("Take off")} onClose={() => setDropping(null)}
        onYes={() => { setDropping(null); void act(() => api(`projects/${project.id}/backlog/${line.card}/`, "DELETE"), t("Taken off the board.")).then((ok) => { if (ok) onClose(); }); }} />}
      {dropping === "line" && <Confirm title={t("Remove this item from tasks.md?")} text={t("“{0}” and its details are removed from the file. If it is on the board, its card stays with its comments.", line.title)} action={t("Remove")} onClose={() => setDropping(null)}
        onYes={() => { setDropping(null); void change({ action: "remove" }, t("Removed from tasks.md.")).then((ok) => { if (ok) onClose(); }); }} />}
    </Sheet>
  );
}
// --- a card without its line ---------------------------------------------------------------------
/** The text of this card is in no copy of tasks.md: the user says which line it was, or deletes it. */
export function LostCard({ project, face, tint, epics, gone, onClose }: { project: Project; face: Face; tint?: CSSProperties; epics: Epic[]; gone: boolean; onClose: () => void }) {
  const item = face.item!;
  const base = `projects/${project.id}/backlog/${item.id}/`;
  const { busy, run } = useAction();
  const free = [...new Map(epics.filter((epic) => epic.path === item.epic).flatMap(linesOf).filter((line) => !line.card).map((line) => [line.title, line])).values()];
  const [chosen, choose] = useState("");
  const [asking, setAsking] = useState<"tie" | "delete" | null>(null);
  const line = free.find((other) => other.title === chosen) ?? free.find((other) => other.number === item.number) ?? free[0];
  const name = line && (line.number || line.title);
  const side = (
    <aside className="sheet-side"><dl className="facts"><div><dt>{t("It was")}</dt><dd>{item.number || "–"}</dd></div><div><dt>{t("Column")}</dt><dd>{COLUMNS.find(([state]) => state === face.state)![1]}</dd></div></dl>
      <p className="muted">{t("On the board since {0}", moment(item.created_at))}</p></aside>);
  return (
    <Sheet title={face.title} onClose={onClose} side={side} menu={[]} head={<EpicLabel title={face.epic ?? face.path} tint={tint}>{t("Without its line")}</EpicLabel>}>
      <Headline title={face.title} />
      {gone ? <div className="notice" role="status">{t("This card has its line again, or somebody deleted it.")}</div> : <>
        <div className="notice waits" role="status">{t("This text is not in tasks.md any more. It was {0}. Say which item it is now: its comments and its evidence go with it. Or delete it.", item.number || "–")}</div>
        <div className="do">
          {line && <><select className="wide" aria-label={t("Items of “{0}”", face.epic)} value={line.title} onChange={(event) => choose(event.target.value)}>{free.map((other) => <option key={other.title} value={other.title}>{`${other.number} ${other.title}`}</option>)}</select>
            <button className="primary" disabled={busy} onClick={() => setAsking("tie")}>{t("Tie it to {0}", name)}</button></>}
          <button disabled={busy} onClick={() => setAsking("delete")}>{t("Delete")}</button></div>
        <Comments base={base} /></>}
      {asking === "tie" && <Confirm title={t("Tie the card again?")} text={t("“{0}” becomes the card of {1} “{2}”.", face.title, line.number, line.title)} action={t("Tie")} onClose={() => setAsking(null)}
        onYes={() => { setAsking(null); void run(() => api(base, "PATCH", { key: line.title })).then((ok) => { if (ok) onClose(); }); }} />}
      {asking === "delete" && <DeleteItem title={face.title} comments={item.comments} onClose={() => setAsking(null)} onYes={() => { setAsking(null); void run(() => api(base, "DELETE"), t("Item deleted.")).then((ok) => { if (ok) onClose(); }); }} />}
    </Sheet>
  );
}
