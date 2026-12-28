import { type Epic, type EpicLine, type TaskItem, type WorkItem, type WorkState } from "./api";
import { t } from "./i18n";

export const COLUMNS: [WorkState, string][] = [["backlog", t("Backlog")], ["todo", t("To do")], ["doing", t("In progress")], ["blocked", t("Blocked")], ["review", t("To review|items")], ["done", t("Done|items")]];

/** One card of the board: an item by hand, an item of an epic, or a whole epic that nobody started. */
export type Face = {
  key: string; state: WorkState; title: string; path: string;
  /** The epic it belongs to, when it is not the epic itself. */
  epic?: string; number?: string; copy?: string; note?: string; warning?: string; proven?: boolean;
  /** Where it comes from: an item of the board, or an epic. */
  item?: WorkItem; source?: Epic;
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

function wholeEpic(epic: Epic, copy?: string): Face {
  const lines = epic.groups.flatMap((group) => group.items);
  const note = epic.error || !lines.length ? undefined : t("{0} of {1}", lines.filter((line) => line.done).length, lines.length);
  return { source: epic, key: `epic-${epic.path}-${epic.task}`, state: epic.state!, title: epic.title, path: epic.path, copy, note, warning: epic.error || undefined, words: lines.map((line) => `${line.number} ${line.title}`).join(" ") };
}

function ofEpic(epic: Epic, line: EpicLine, copy?: string): Face {
  const stopped = line.waits.length ? t("Waits for {0}", line.waits.join(", ")) : t("Same text twice");
  return {
    key: `line-${epic.path}-${epic.task}-${line.line}`, state: line.state, title: line.title, path: epic.path, epic: epic.title, number: line.number, copy, proven: line.proven,
    note: line.state === "doing" && epic.busy ? t("Agent working") : undefined, warning: line.state === "blocked" ? stopped : undefined, words: line.details,
  };
}

/** What the board shows: an epic is one card until one of its items is at work. What is still in an epic stays there. */
export function facesOf({ items, epics }: Board, tasks: TaskItem[]): Face[] {
  const twice = new Set(epics.map((epic) => epic.path).filter((path, index, all) => all.indexOf(path) !== index));
  return [
    // The column of an item that has its line is in the line: there is one for each copy.
    ...items.filter((item) => item.state).map((item) => ownCard(item, epics, tasks)),
    ...epics.flatMap((epic) => {
      const copy = !twice.has(epic.path) ? undefined : epic.copy ? t("Copy: {0}", epic.copy) : t("Copy: project folder");
      if (epic.state) return [wholeEpic(epic, copy)];
      return epic.groups.flatMap((group) => group.items).filter((line) => line.state !== "backlog").map((line) => ofEpic(epic, line, copy));
    }),
  ];
}
