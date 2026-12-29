import { EditorSelection, type EditorState, type Extension, type Range, StateField } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, WidgetType } from "@codemirror/view";
import { type Choice, type Conflict, chosen, readConflicts } from "./conflicts";
import { t } from "./i18n";

/** What git is doing in the folder, and on which branch: it says whose the two versions are. */
export type Operation = { operation: string; branch: string };

/** The version that was in the folder. In a rebase, for git, it is not the one of who is reading. */
export function oursOf({ operation, branch }: Operation): string {
  const names: Record<string, string> = { merge: branch, revert: t("As it is now"), "": t("In the folder") };
  return names[operation] ?? t("Already in the branch");
}

/** The marks speak the language of git: a code, or the subject of a commit. */
export function theirsOf({ operation, branch }: Operation, name: string): string {
  const subject = /^(?:parent of )?[0-9a-f]{7,40} \((.*)\)$/.exec(name)?.[1] ?? name;
  switch (operation) {
    case "merge": return /^[0-9a-f]{40}$/.test(name) ? t("{0} on the remote", branch) : name;
    case "revert": return t("Before “{0}”", subject);
    case "": return name === "Stashed changes" ? t("From the stash") : subject;
    default: return subject;
  }
}

type Found = { conflicts: Conflict[]; bars: DecorationSet };
const linesOf = (state: EditorState) => state.doc.toString().split("\n");

/** Puts the lines of the choice in the place of the whole conflict: one step, that undo takes back. */
function resolve(view: EditorView, conflict: Conflict, choice: Choice) {
  const { doc } = view.state;
  const kept = chosen(linesOf(view.state), conflict, choice);
  const from = doc.line(conflict.from).from, last = conflict.to === doc.lines;
  // Without lines to keep, the line break goes away with the conflict.
  const start = !kept.length && last ? Math.max(0, from - 1) : from;
  const to = kept.length || last ? doc.line(conflict.to).to : doc.line(conflict.to + 1).from;
  view.dispatch({ changes: { from: start, to, insert: kept.join("\n") }, selection: EditorSelection.cursor(start), scrollIntoView: true, userEvent: "input.resolve" });
  view.focus();
}

/** Goes to the conflict after this place, or to the first one, on its first command. */
export function toConflict(view: EditorView, after = view.state.selection.main.head): boolean {
  const { doc } = view.state, all = readConflicts(linesOf(view.state));
  const next = all.find(({ from }) => doc.line(from).from > after) ?? all[0];
  if (!next) return false;
  const { from } = doc.line(next.from);
  view.dispatch({ selection: EditorSelection.cursor(from), effects: EditorView.scrollIntoView(from, { y: "start", yMargin: 60 }) });
  requestAnimationFrame(() => view.dom.querySelector<HTMLElement>(`.conflict-bar[data-line="${next.from}"] button`)?.focus());
  return true;
}

type Look = { conflict: Conflict; part: "ours" | "base" | "theirs" | "end"; title: string; name: string; locked: boolean; many: boolean };

/** Takes the place of a line of marks: whose version comes after it, and the commands. The code stays code. */
class Bar extends WidgetType {
  constructor(readonly look: Look) { super(); }
  eq(other: Bar) { return JSON.stringify(other.look) === JSON.stringify(this.look); }
  ignoreEvent() { return true; }
  toDOM(view: EditorView) {
    const { conflict, part, title, name, locked, many } = this.look;
    const bar = document.createElement("div");
    bar.className = `conflict-bar ${part}`;
    if (part === "end") return bar;
    if (part === "ours") bar.dataset.line = String(conflict.from);
    const label = document.createElement("span");
    label.append(...title ? [Object.assign(document.createElement("small"), { textContent: title })] : [], Object.assign(document.createElement("b"), { textContent: name }));
    bar.append(label);
    const add = (text: string, spoken: string, run: () => void, off = locked) => {
      const button = Object.assign(document.createElement("button"), { textContent: text, disabled: off, onclick: run });
      button.setAttribute("aria-label", spoken);
      bar.append(button);
    };
    if (part !== "base") add(t("Use this"), t("Use the version of {0}", name), () => resolve(view, conflict, part));
    if (part === "ours") {
      add(t("Use both, one after the other"), t("Use both versions, one after the other"), () => resolve(view, conflict, "both"));
      if (many) add(t("Next conflict"), t("Next conflict"), () => toConflict(view, view.state.doc.line(conflict.from).from), false);
    }
    return bar;
  }
}

function read(state: EditorState, doing: Operation): Found {
  const conflicts = readConflicts(linesOf(state)), { doc } = state, ranges: Range<Decoration>[] = [];
  conflicts.forEach((conflict, index) => {
    const many = conflicts.length > 1;
    const bar = (line: number, part: Look["part"], name = "", title = "") => ranges.push(Decoration.replace({ widget: new Bar({ conflict, part, title, name, locked: state.readOnly, many }), block: true }).range(doc.line(line).from, doc.line(line).to));
    const shade = (part: string, from: number, to: number) => { for (let line = from + 1; line <= to; line++) ranges.push(Decoration.line({ class: `conflict-${part}` }).range(doc.line(line).from)); };
    bar(conflict.from, "ours", oursOf(doing), many ? t("Conflict {0} of {1}", index + 1, conflicts.length) : t("Conflict"));
    shade("ours", conflict.ours.from, conflict.ours.to);
    if (conflict.base) { bar(conflict.base.from, "base", t("Before both")); shade("base", conflict.base.from, conflict.base.to); }
    bar(conflict.theirs.from, "theirs", theirsOf(doing, conflict.theirs.name));
    shade("theirs", conflict.theirs.from, conflict.theirs.to);
    bar(conflict.to, "end");
  });
  return { conflicts, bars: Decoration.set(ranges, true) };
}

/** Only for a file that git says is in conflict: elsewhere the same marks are text. */
export function conflictBoxes(doing: Operation): Extension {
  return StateField.define<Found>({
    create: (state) => read(state, doing),
    update: (found, change) => change.docChanged || change.startState.readOnly !== change.state.readOnly ? read(change.state, doing) : found,
    provide: (field) => EditorView.decorations.from(field, ({ bars }) => bars),
  });
}
