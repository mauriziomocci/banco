import { useState } from "react";
import { Icon, type IconName } from "./icons";
import { t } from "./i18n";
import { keys } from "./keys";
import { ContextMenu } from "./menubar";

export type Left = "files" | "commit" | "tasks" | "search" | "endpoints";
export type Right = "agent" | "spec" | "plan" | "team";
export type Bottom = "backlog" | "evidence" | "database" | "usages" | "git" | "kubernetes" | "terminal" | "debug" | "run" | "checks" | "http";
export const TITLES: Record<Left | Right | Bottom, string> = { files: t("Project"), commit: t("Commit"), tasks: t("Task"), search: t("Search"), endpoints: t("Endpoints"), agent: t("Conversation"), spec: t("Spec Kit"), plan: t("Plan"), evidence: t("Evidence"), backlog: t("Backlog"), team: t("Subagents"), terminal: t("Terminal"), debug: t("Debug"), run: t("Docker"), database: t("Database"), usages: t("Usages"), git: t("Git"), kubernetes: t("Kubernetes"), checks: t("Checks"), http: t("HTTP client") };

type Entry<T> = [T, IconName, string];
type Put<T> = (next: T | null) => void;
/** The windows of every day have an icon. The others are one click away, and have theirs while they are open. */
const LEFT: Entry<Left>[] = [["files", "files", t("Project ({0})", keys("⌘1"))], ["commit", "commit", t("Commit ({0})", keys("⌘K"))], ["tasks", "tasks", t("Task ({0})", keys("⌘2"))], ["search", "search", t("Find in files ({0})", keys("⇧⌘F"))]];
const MORE_LEFT: Entry<Left>[] = [["endpoints", "endpoints", TITLES.endpoints]];
const BOTTOM: Entry<Bottom>[] = [["git", "branch", t("Git ({0})", keys("⌘9"))], ["checks", "checks", TITLES.checks], ["debug", "bug", t("Debug ({0})", keys("⌘5"))], ["terminal", "terminal", t("Terminal ({0})", keys("⌥F12"))]];
const MORE_BOTTOM: Entry<Bottom>[] = [["backlog", "backlog", t("Backlog ({0})", keys("⌘7"))], ["database", "database", TITLES.database], ["run", "docker", TITLES.run], ["kubernetes", "kubernetes", TITLES.kubernetes], ["evidence", "evidence", TITLES.evidence]];

export function Strip({ left, bottom, onLeft, onBottom, badges, changed }: { left: Left | null; bottom: Bottom | null; onLeft: Put<Left>; onBottom: Put<Bottom>; badges: Partial<Record<Left | Bottom, number>>; changed: string }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const button = <T extends Left | Bottom>([key, icon, label]: Entry<T>, open: T | null, put: Put<T>) => {
    const count = badges[key];
    const told = count ? `${label}, ${key === "commit" ? changed : count}` : label;
    return <button key={key} className="icon" title={key === "commit" ? told : label} aria-label={told} aria-pressed={open === key} onClick={() => put(open === key ? null : key)}><Icon name={icon} />{count ? <span className="badge">{count}</span> : null}</button>;
  };
  const item = <T extends Left | Bottom>([key, , label]: Entry<T>, open: T | null, put: Put<T>) => ({ label, on: open === key, run: () => put(open === key ? null : key) });
  return (
    <nav className="stripe" aria-label={t("Windows")}>
      {[...LEFT, ...MORE_LEFT.filter(([key]) => key === left)].map((entry) => button(entry, left, onLeft))}
      <span className="grow" />
      {[...BOTTOM, ...MORE_BOTTOM.filter(([key]) => key === bottom)].map((entry) => button(entry, bottom, onBottom))}
      <button className="icon" aria-haspopup="menu" aria-expanded={!!at} title={t("Other windows")} aria-label={t("Other windows")} onClick={(event) => { const { right, top } = event.currentTarget.getBoundingClientRect(); setAt({ x: right, y: top }); }}><Icon name="dots" /></button>
      {at && <ContextMenu at={at} onClose={() => setAt(null)} items={[...MORE_LEFT.map((entry) => item(entry, left, onLeft)), ...MORE_BOTTOM.map((entry) => item(entry, bottom, onBottom))]} />}
    </nav>
  );
}
