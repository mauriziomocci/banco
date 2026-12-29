import { type Epic, type EpicGroup, type EpicLine, type Project, type TaskItem, type WorkItem, type WorkState, api } from "./api";
import { t } from "./i18n";

export const COLUMNS: [WorkState, string][] = [["backlog", t("Backlog")], ["todo", t("To do")], ["doing", t("In progress")], ["blocked", t("Blocked")], ["review", t("To review|items")], ["done", t("Done|items")]];

/** One card of the board: an item by hand, an item of an epic, or a whole epic that nobody started. */
export type Face = {
  key: string; state: WorkState; title: string; path: string;
  /** The epic it belongs to, when it is not the epic itself. */
  epic?: string; number?: string; copy?: string; note?: string; warning?: string; proven?: boolean;
  /** Where it comes from: an item of the board, or an epic. */
  item?: WorkItem; source?: Epic; line?: EpicLine;
  /** Not among the cards: it is in its epic, and can be opened from there. */
  inside?: boolean;
  /** What the search looks in. */
  words: string;
};
export type Board = { items: WorkItem[]; epics: Epic[] };

/** What Banco keeps by itself: an item by hand, or one whose line is gone from its epic. */
function ownCard(item: WorkItem, epics: Epic[], tasks: TaskItem[]): Face {
  const epic = epics.find((other) => item.epic && other.path === item.epic)?.title;
  const working = item.state === "doing" && tasks.some((task) => task.id === item.task && task.state === "working");
  const lost = item.attached ? undefined : t("Not in tasks.md any more");
  return { item, key: `item-${item.id}`, state: item.state!, title: item.title, path: item.epic, epic, number: item.number, note: working ? t("Agent working") : undefined, warning: lost, words: item.description };
}

/** The project folder is the same copy before and after somebody opens its conversation. */
const placeOf = (epic: Epic) => `${epic.path}-${epic.copy && epic.task}`;
export const epicKey = (epic: Epic) => `epic-${placeOf(epic)}`;
export const linesOf = (epic: Epic) => epic.groups.flatMap((group) => group.items);

function wholeEpic(epic: Epic, copy?: string): Face {
  const lines = linesOf(epic);
  const note = epic.error || !lines.length ? undefined : t("{0} of {1}", lines.filter((line) => line.done).length, lines.length);
  // Once its items are on the board, the epic is reached from them.
  return { source: epic, inside: epic.state === null, key: epicKey(epic), state: epic.state ?? "backlog", title: epic.title, path: epic.path, copy, note, warning: epic.error || undefined, words: lines.map((line) => `${line.number} ${line.title}`).join(" ") };
}

/** By its number, that stays when the text is corrected. Two equal numbers, or two items without one, are told apart by the text. */
function keyOf(epic: Epic, line: EpicLine) {
  const same = linesOf(epic).filter((other) => other.number === line.number).length > 1;
  return `line-${placeOf(epic)}-${line.number}${same ? `-${line.title}-${line.line}` : ""}`;
}

export function lineFace(epic: Epic, line: EpicLine, copy?: string): Face {
  const stopped = line.waits.length ? t("Waits for {0}", line.waits.join(", ")) : t("Same text twice");
  return {
    source: epic, line, inside: epic.state !== null || line.state === "backlog", key: keyOf(epic, line), state: line.state, title: line.title, path: epic.path, epic: epic.title, number: line.number, copy, proven: line.proven,
    note: line.state === "doing" && epic.busy ? t("Agent working") : undefined, warning: line.state === "blocked" ? stopped : undefined, words: line.details,
  };
}

/** The card of the server behind a face. A line has one only once it is on the board. */
export const cardOf = (face: Face) => face.item?.id ?? face.line?.card ?? null;

/** What can be opened, in the order of the board. On the board an epic is one card until one of its items is at work, and what is still in an epic stays there. */
export function facesOf({ items, epics }: Board, tasks: TaskItem[]): Face[] {
  const twice = new Set(epics.map((epic) => epic.path).filter((path, index, all) => all.indexOf(path) !== index));
  const order = new Map(items.map((item, index) => [item.id, index]));
  // What has no card comes after, in the order of its file.
  const place = (face: Face) => order.get(cardOf(face) ?? -1) ?? items.length;
  return [
    // The column of an item that has its line is in the line: there is one for each copy.
    ...items.filter((item) => item.state).map((item) => ownCard(item, epics, tasks)),
    ...epics.flatMap((epic) => {
      const copy = !twice.has(epic.path) ? undefined : epic.copy ? t("Copy: {0}", epic.copy) : t("Copy: project folder");
      return [wholeEpic(epic, copy), ...linesOf(epic).map((line) => lineFace(epic, line, copy))];
    }),
  ].sort((one, other) => place(one) - place(other));
}

// --- what changes a line -------------------------------------------------------------------------
/** The conversation of the copy where the epic was read. The project folder may not have been opened yet. */
export async function taskOf(project: Project, epic: Epic): Promise<number> {
  return epic.task ?? (await api<{ id: number }>(`projects/${project.id}/open/`, "POST")).id;
}

export type LineChange = { action: "edit"; text: string } | { action: "move"; step: -1 | 1 } | { action: "tick"; state: WorkState } | { action: "remove" | "take" } | { action: "add"; text: string };
/** Change a line as it was read: if the file has another one now, the server refuses. */
export async function changeLine(project: Project, epic: Epic, line: Pick<EpicLine, "line" | "raw">, change: LineChange) {
  await api(`tasks/${await taskOf(project, epic)}/backlog/`, "POST", { path: epic.path, line: line.line, expected: line.raw, ...change });
}

/** A new item at the end of a section. The server wants the heading as it is in the file: when it is not the one on screen any more, it refuses. */
export async function addLine(project: Project, epic: Epic, group: EpicGroup, text: string) {
  const task = await taskOf(project, epic);
  const { content } = await api<{ content: string }>(`tasks/${task}/file/?path=${encodeURIComponent(`${epic.path}/tasks.md`)}`);
  const heading = content.split("\n")[group.line - 1] ?? "";
  await changeLine(project, { ...epic, task }, { line: group.line, raw: heading.includes(group.title) ? heading : group.title }, { action: "add", text });
}

/** Give these lines a card: they come to the board, in "To do". */
export const bring = (project: Project, epic: Epic, lines: EpicLine[]) =>
  api<{ items: WorkItem[] }>(`projects/${project.id}/backlog/`, "POST", { epic: epic.path, keys: lines.map((line) => line.title), task: epic.task });

/** While the agent works, and while git has a conflict in it, the file is only read. */
export const isLocked = (epic: Epic) => epic.busy || epic.conflict;

/** Where a person can put a line. The other columns come from the file and from the agent. */
export function columnsFor(line: EpicLine): WorkState[] {
  return line.state === "blocked" ? (line.waits.length ? ["done"] : []) : ["todo", "doing", "done"];
}

/** The card to go under, null for the first place. */
export type Place = { after?: number | null };
export async function moveLine(project: Project, epic: Epic, line: EpicLine, state: WorkState, place: Place = {}) {
  const ticked = state === "done";
  // Only the card says that a done line was reviewed, or that one to do is in progress.
  const card = line.card ?? (line.done || !ticked ? (await bring(project, epic, [line])).items[0].id : null);
  const change = (values: object) => api(`projects/${project.id}/backlog/${card}/`, "PATCH", values);
  if (line.done === ticked) return change({ state, task: epic.task, ...place });
  await changeLine(project, epic, line, { action: "tick", state });
  if (card && place.after !== undefined) await change(place);
}

/** The columns where this card can be put. */
export function targetsOf(face: Face): WorkState[] {
  if (face.line) return isLocked(face.source!) ? [] : columnsFor(face.line).filter((state) => state !== face.state);
  return face.item && !face.path ? COLUMNS.map(([state]) => state).filter((state) => state !== face.state) : [];
}

/** The items with this same text, by name: the card of a line is found by its text. */
export const twinsOf = (epic: Epic, line: EpicLine) => linesOf(epic).filter((other) => other.title === line.title).map((other) => other.number || other.title);

/** Why it cannot go there, and what to do. */
export function refusal({ line, source, number, title }: Face): string {
  if (source?.busy) return t("The agent is working on this epic. Wait until it finishes, or stop it from the conversation.");
  if (source?.conflict) return t("Git left a conflict in tasks.md. Until it is resolved, the items can only be read.");
  if (line?.waits.length) return t("{0} waits for {1}. It can start when they are done.", number || title, line.waits.join(", "));
  if (line?.state === "blocked") return t("{0} have the same text: change one of them.", twinsOf(source!, line).join(", "));
  if (source && !line) return t("An epic comes to the board one section at a time: open it and press “Bring to the board”.");
  return line ? t("An item of a specification goes to this column by itself, when its work does.") : t("Tie this card to an item first, or delete it.");
}

export function moveFace(project: Project, face: Face, state: WorkState, place: Place): Promise<unknown> {
  if (face.line && state !== face.state) return moveLine(project, face.source!, face.line, state, place);
  return api(`projects/${project.id}/backlog/${cardOf(face)}/`, "PATCH", state === face.state ? place : { state, ...place });
}
