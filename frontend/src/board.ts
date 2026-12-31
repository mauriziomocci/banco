import type { WorkState } from "./api";
import { t } from "./i18n";

export const COLUMNS: [WorkState, string][] = [["backlog", t("Backlog")], ["todo", t("To do")], ["doing", t("In progress")], ["blocked", t("Blocked")], ["review", t("To review|items")], ["done", t("Done|items")]];
export const PRIORITIES: [string, string][] = [["", t("None|priority")], ["P1", t("High|priority")], ["P2", t("Medium|priority")], ["P3", t("Low|priority")]];
