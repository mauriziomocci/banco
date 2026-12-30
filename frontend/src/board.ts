import type { WorkItem, WorkState } from "./api";
import { t } from "./i18n";

export const COLUMNS: [WorkState, string][] = [["backlog", t("Backlog")], ["todo", t("To do")], ["doing", t("In progress")], ["blocked", t("Blocked")], ["review", t("To review|items")], ["done", t("Done|items")]];
export const PRIORITIES: [string, string][] = [["", t("None|priority")], ["P1", t("High|priority")], ["P2", t("Medium|priority")], ["P3", t("Low|priority")]];

/** The board with an item in a column, under the first `row` cards of it. `after` is the card it goes under: none, before all. */
export function moved(items: WorkItem[], id: number, state: WorkState, row: number) {
  const item = items.find((one) => one.id === id)!;
  const rest = items.filter((one) => one !== item);
  const above = rest.filter((one) => one.state === state)[row - 1];
  const at = above ? rest.indexOf(above) + 1 : 0;
  return { after: above?.id ?? null, items: [...rest.slice(0, at), { ...item, state }, ...rest.slice(at)] };
}
