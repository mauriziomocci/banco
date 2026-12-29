import { t } from "./i18n";
import { acceptCompletion, autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap, type CompletionContext } from "@codemirror/autocomplete";
import { copyLineDown, defaultKeymap, deleteLine, history, historyKeymap, indentWithTab, redo, selectAll, toggleComment, undo } from "@codemirror/commands";
import { css } from "@codemirror/lang-css";
import { html } from "@codemirror/lang-html";
import { java } from "@codemirror/lang-java";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { python } from "@codemirror/lang-python";
import { sql } from "@codemirror/lang-sql";
import { yaml } from "@codemirror/lang-yaml";
import { bracketMatching, foldGutter, foldKeymap, indentOnInput, indentUnit } from "@codemirror/language";
import { diff, unifiedMergeView, uncollapseUnchanged } from "@codemirror/merge";
import { type Diagnostic, linter, lintGutter, nextDiagnostic } from "@codemirror/lint";
import { gotoLine, openSearchPanel, highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { Annotation, Compartment, EditorState, type Line, MapMode, Prec, RangeSet, StateEffect, StateField, type Range, Text } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, GutterMarker, type ViewUpdate, WidgetType, crosshairCursor, drawSelection, gutter, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers, rectangularSelection } from "@codemirror/view";
import { type MouseEvent as PageMouseEvent, type ReactNode, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import type { Place, Refactoring } from "./refactor";
import { type BlameLine, type Comment, api } from "./api";
import { type Operation, conflictBoxes, toConflict } from "./boxes";
import { readConflicts } from "./conflicts";
import { codeColours } from "./highlight";
import { MAC } from "./keys";
import { moment, useStored } from "./ui";

const LANGUAGES: [RegExp, () => ReturnType<typeof python>][] = [
  [/\.pyi?$/, python], [/\.tsx?$/, () => javascript({ typescript: true, jsx: true })],
  [/\.[mc]?jsx?$/, () => javascript({ jsx: true })], [/\.java$/, java], [/\.json$/, json],
  [/\.(html|vue|svg|xml)$/, html], [/\.s?css$/, css], [/\.ya?ml$/, yaml], [/\.sql$/, () => sql()],
  [/\.(md|markdown)$/, () => markdown({ base: markdownLanguage, codeLanguages })],
];
// The fences of a document name their language as a person would.
const FENCES: Record<string, string> = { python: "py", typescript: "ts", javascript: "js", yaml: "yml" };
const codeLanguages = (name: string) => LANGUAGES.find(([kind]) => !kind.test(".md") && kind.test(`.${FENCES[name] ?? name}`))?.[1]().language ?? null;
const TEST_LINE = /^(\s*)(?:async\s+)?(?:def\s+(test\w*)|class\s+(Test\w*|\w+Tests?))\b/;
const external = Annotation.define<boolean>();

// --- gutters: breakpoints, tests, comments -----------------------------------------
class Mark extends GutterMarker {
  constructor(readonly className: string, readonly text = "", readonly title = "") { super(); }
  eq(other: Mark) { return other.className === this.className; }
  toDOM() {
    const node = document.createElement("span");
    node.className = this.className;
    node.textContent = this.text;
    node.title = this.title;
    return node;
  }
}
/** A press on a gutter. The right button, and Ctrl on a Mac, open the menu of the margin instead. */
const press = (action: (line: number, view: EditorView, event: MouseEvent) => void) => ({
  mousedown(view: EditorView, block: { from: number }, event: Event) {
    const mouse = event as MouseEvent;
    if (mouse.button || (MAC && mouse.ctrlKey)) return false;
    action(view.state.doc.lineAt(block.from).number, view, mouse);
    return true;
  },
});
const dot = new Mark("dot");
const run = new Mark("run-test", "▶", t("Run the test. With Alt: debug"));
const plus = new Mark("add-note", "+", t("Comment on this line"));

const setPoints = StateEffect.define<number[]>();
const points = StateField.define<RangeSet<GutterMarker>>({
  create: () => RangeSet.empty,
  update(value, transaction) {
    value = value.map(transaction.changes);
    for (const effect of transaction.effects) if (effect.is(setPoints)) {
      const { doc } = transaction.state;
      value = RangeSet.of(effect.value.filter((n) => n <= doc.lines).map((n) => dot.range(doc.line(n).from)), true);
    }
    return value;
  },
});

class Author extends GutterMarker {
  constructor(readonly line: BlameLine) { super(); }
  eq(other: Author) { return other.line.sha === this.line.sha; }
  toDOM() {
    const node = document.createElement("span");
    node.className = "author";
    const date = this.line.time ? moment(Number(this.line.time) * 1000) : "";
    if (this.line.sha) {
      const when = node.appendChild(document.createElement("time"));
      when.textContent = `${date} `;
      node.append(this.line.author.split(" ").at(-1)!);
    }
    node.title = this.line.sha ? `${this.line.summary}\n${this.line.author}, ${date}\n${this.line.sha.slice(0, 10)}` : t("Not committed yet");
    return node;
  }
}

const setStopped = StateEffect.define<number | null>();
const stopped = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(value, transaction) {
    for (const effect of transaction.effects) if (effect.is(setStopped)) {
      const n = effect.value;
      value = n && n <= transaction.state.doc.lines
        ? Decoration.set(Decoration.line({ class: "stopped" }).range(transaction.state.doc.line(n).from)) : Decoration.none;
    }
    return value;
  },
  provide: (field) => EditorView.decorations.from(field),
});

// --- notes: React content inside block widgets -----------------------------------------
type Slot = { key: string; line: number; host: HTMLElement };
class Note extends WidgetType {
  constructor(readonly slot: Slot) { super(); }
  eq(other: Note) { return other.slot.key === this.slot.key; }
  toDOM() { return this.slot.host; }
  ignoreEvent() { return true; }
}
const setNotes = StateEffect.define<Slot[]>();
/** Before the next line, not after its own: there CodeMirror 6.44 loses the end of the line when somebody types. */
const under = (doc: Text, { to }: Line, widget: WidgetType) => {
  const last = to === doc.length;
  return Decoration.widget({ widget, block: true, side: last ? 1 : -1 }).range(last ? to : to + 1);
};
const notes = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(value, { state: { doc }, changes, effects }) {
    if (!changes.empty) {
      const moved: Range<Decoration>[] = [];
      value.between(0, changes.length, (from, _, { spec }) => { moved.push(under(doc, doc.lineAt(changes.mapPos(spec.side < 0 ? from - 1 : from, -1)), spec.widget)); });
      value = Decoration.set(moved, true);
    }
    for (const effect of effects) if (effect.is(setNotes)) value = Decoration.set(effect.value.map((slot) => under(doc, doc.line(Math.min(slot.line, doc.lines)), new Note(slot))), true);
    return value;
  },
  provide: (field) => EditorView.decorations.from(field),
});

/** A comment being written: kept until it is added or cancelled. */
export type HalfComment = Home & Pick<Comment, "body">;
/** The line a comment is about. */
type Home = Pick<Comment, "side" | "line" | "line_text">;

/** The line a comment talks about: same number, or the nearest line with the same text. Never another one: without its line there is none. */
function placeComment(comment: Home, lines: string[]): number | null {
  if (comment.side === "old") return null;
  if (lines[comment.line - 1] === comment.line_text) return comment.line;
  let best: number | null = null;
  lines.forEach((line, index) => {
    if (line === comment.line_text && (best === null || Math.abs(index + 1 - comment.line) < Math.abs(best - comment.line))) best = index + 1;
  });
  return best;
}

/** It follows its line while somebody types, above it or in it. A line cut away, whole or at one of its ends, may come back: its text is kept, at the same height. */
function follow<T extends Home>(home: T, { startState, state, changes }: ViewUpdate, before: string[]): T {
  const line = placeComment(home, before) ?? Math.min(home.line, before.length), { from, to } = startState.doc.line(line);
  const at = (place: number, side: number) => state.doc.lineAt(changes.mapPos(place, side));
  const cut = changes.mapPos(from, 1, MapMode.TrackDel) === null || changes.mapPos(to, -1, MapMode.TrackDel) === null;
  if (cut) return { ...home, line: Math.max(at(from, -1).number, Math.min(line, at(to, 1).number)) };
  const now = at(to, -1);
  return { ...home, line: now.number, line_text: before[line - 1] === home.line_text ? now.text : home.line_text };
}

/** Where the comments already added are, for each text as it was read from the disk: they follow their lines until it is read again. */
const homes = new WeakMap<Props["loaded"], Map<number, Home>>();
function homesOf(loaded: Props["loaded"]) {
  if (!homes.has(loaded)) homes.set(loaded, new Map());
  return homes.get(loaded)!;
}

/** The line of a comment that was added, on the text as it was read and then changed here: none when the line is gone. */
export function placeOf({ id, side, line, line_text }: Comment, loaded: Props["loaded"], lines: string[]): number | null {
  const known = homesOf(loaded), home = known.get(id) ?? { side, line, line_text }, place = placeComment(home, lines);
  if (place && !known.has(id)) known.set(id, { ...home, line: place });
  return place;
}

/** Where the differences fold away what did not change, over this place. */
function foldsOver(state: EditorState, place: number): number[] {
  const found: number[] = [];
  for (const set of state.facet(EditorView.decorations)) if (!(set instanceof Function)) set.between(place, place, (from, to, { spec }) => { if (spec.block && from < to) found.push(from); });
  return found;
}

const diffView = (original: string) => unifiedMergeView({
  original, gutter: true, highlightChanges: true, collapseUnchanged: { margin: 4, minSize: 8 },
  mergeControls: (type, action) => {
    const button = document.createElement("button");
    button.textContent = t("Restore");
    button.title = t("Put these lines back as they were");
    button.className = type === "reject" ? "revert" : "revert hidden";
    button.onmousedown = action;
    return button;
  },
});

type Spot = { line: number; column: number; end_line: number; end_column: number };
type Problem = Spot & { message: string; code: string | number; severity: "error" | "warning"; fix: { title: string; edits: (Spot & { text: string })[] } | null };

/** Another file has changed: this one may have new problems, or fewer. */
const filesChanged = StateEffect.define<null>();

/** Problems found by the project's own tools, on the text as it is now. */
const problems = (taskId: number, path: string, inConflict: () => boolean) => {
  // The marks of git are no mistake of who writes: until they are there, every tool would complain of them.
  const inspect = async (doc: Text) => inConflict() && readConflicts(doc.toString().split("\n")).length ? [] : api<Problem[]>(`tasks/${taskId}/inspect/`, "POST", { path, content: doc.toString() }).catch(() => []);
  const at = (doc: Text, line: number, column: number) => { const row = doc.line(Math.min(Math.max(line, 1), doc.lines)); return Math.min(row.from + column - 1, row.to); };
  // The text may be newer than the look that found the problem: look again, and fix the same problem where it is now.
  const fix = async (view: EditorView, item: Problem, seen: Text, from: number) => {
    const { doc } = view.state;
    const now = doc.eq(seen) ? item : (await inspect(doc)).find((other) => other.message === item.message && at(doc, other.line, other.column) === from);
    if (!now?.fix || !view.state.doc.eq(doc)) return;
    const place = (line: number, column: number) => line > doc.lines ? doc.length : at(doc, line, column);
    view.dispatch({ changes: now.fix.edits.map((edit) => ({ from: place(edit.line, edit.column), to: place(edit.end_line, edit.end_column), insert: edit.text })) });
  };
  return linter(async ({ state: { doc } }): Promise<Diagnostic[]> => (await inspect(doc)).map((item) => {
    const from = at(doc, item.line, item.column), to = Math.max(from, at(doc, item.end_line, item.end_column));
    return { from, to, severity: item.severity, message: `${item.message}${item.code ? ` (${item.code})` : ""}`,
      actions: item.fix ? [{ name: item.fix.title, apply: (view: EditorView, now: number) => void fix(view, item, doc, now) }] : [] };
  }).sort((a, b) => a.from - b.from), {
    // A new look at the same text must not close what the reader is reading.
    hideOn: (change) => change.docChanged ? null : false,
    delay: path.endsWith(".py") ? 600 : 2200, needsRefresh: (update) => update.transactions.some((item) => item.effects.some((effect) => effect.is(filesChanged))) });
};

/** The words that CodeMirror writes by itself. It puts its number in the place of $. */
const WORDS = {
  Find: t("Find"), Replace: t("Replace"), next: t("Next|match"), previous: t("Previous|match"), all: t("All|matches"), "match case": t("Match case"), regexp: t("Regular expression"), "by word": t("Whole words"), replace: t("Replace"), "replace all": t("Replace all"), close: t("Close"),
  "current match": t("current match"), "on line": t("on line"), "replaced match on line $": t("match replaced on line {0}", "$"), "replaced $ matches": t("{0} matches replaced", "$"), "Go to line": t("Go to line"), go: t("Go"),
  "$ unchanged lines": t("{0} unchanged lines", "$"), "Revert this chunk": t("Restore these lines"), "Selection deleted": t("Selection deleted"), "folded code": t("folded code"), unfold: t("Unfold"), to: t("to|lines"), "Control character": t("Control character"), Diagnostics: t("Problems"), "No diagnostics": t("No problems"), Completions: t("Suggestions"),
};
const COMMANDS = { undo, redo, selectAll, find: openSearchPanel, line: gotoLine, comment: toggleComment, problem: nextDiagnostic, conflict: (view: EditorView) => toConflict(view) };
export type EditorHandle = { reformat: () => Promise<void>;  focus: () => void; selection: () => { text: string; from: number; to: number }; place: () => Omit<Place, "path">; edit: (action: EditAction) => Promise<void> };
export type EditAction = "cut" | "copy" | "paste" | keyof typeof COMMANDS;
type Props = {
  taskId: number; path: string; /** What git is doing, when this file is in conflict. */ conflict: Operation | null; loaded: { text: string }; /** The text as it is now, with what is still to save. */ now: () => string; original: string | null; dark: boolean; readOnly: boolean; visible: boolean; /** The one that has the keyboard. */ working: boolean; version: string;
  target: { line: number } | null; breakpoints: number[]; stoppedAt: number | null; comments: Comment[]; blame: BlameLine[] | null; wrap: boolean;
  renderComment: (comment: Comment) => ReactNode; renderDraft: (draft: HalfComment, onChange: (body: string) => void, onClose: () => void) => ReactNode;
  onChange: (text: string) => void; onBlur: () => void; onToggle: (line: number) => void;
  onDefinition: (line: number, column: number) => void; onCursor: (line: number, column: number) => void;
  onTest: (name: string, debug: boolean) => void; onAsk: () => void; onFormat: () => void; onRefactor: (action: Refactoring) => void; onUsages: () => void; onMenu: (x: number, y: number) => void; onMargin: (x: number, y: number, line: number) => void; /** The author of a line was chosen. */ onAuthor: (line: number) => void; handle: (handle: EditorHandle | null) => void;
};

export function Editor(props: Props) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef(props);
  latest.current = props;
  const parts = useRef({ locked: new Compartment(), theme: new Compartment(), diff: new Compartment(), blame: new Compartment(), wrap: new Compartment(), conflict: new Compartment() });
  const slots = useRef(new Map<string, HTMLElement>());
  const [draft, setDraft] = useStored<HalfComment | null>(`banco-note-${props.taskId}-${props.path}`, null);
  const drafting = useRef(draft);
  drafting.current = draft;
  const asked = useRef(false);  // the button beside a line, which takes the keyboard to the comment
  const theme = (dark: boolean) => EditorView.theme({}, { dark });
  const differences = (original: string | null) => original === null ? [] : [
    diffView(original),
    gutter({
      class: "note-gutter", lineMarker: () => plus, initialSpacer: () => plus,
      domEventHandlers: press((line, v) => { asked.current = true; setDraft((old) => ({ side: "new", line, line_text: v.state.doc.line(line).text, body: old?.body ?? "" })); }),
    }),
  ];

  useEffect(() => {
    const { path, taskId } = props;
    const language = LANGUAGES.find(([pattern]) => pattern.test(path));
    const isPython = path.endsWith(".py");
    const jump = (target: EditorView, position: number) => {
      const line = target.state.doc.lineAt(position);
      latest.current.onDefinition(line.number, position - line.from);
      return true;
    };
    const here = (action: (line: number) => void) => (v: EditorView) => { action(v.state.doc.lineAt(v.state.selection.main.head).number); return true; };
    const complete = async (context: CompletionContext) => {
      const word = context.matchBefore(/[\w]*/);
      const before = context.state.sliceDoc(Math.max(0, context.pos - 1), context.pos);
      if (!context.explicit && !word?.text && before !== ".") return null;
      const line = context.state.doc.lineAt(context.pos);
      const found = await api<{ label: string; type: string }[]>(`tasks/${taskId}/complete/`, "POST",
        { path, content: context.state.doc.toString(), line: line.number, column: context.pos - line.from }).catch(() => []);
      return context.aborted || !found.length ? null : { from: word?.from ?? context.pos, options: found, validFor: /^\w*$/ };
    };
    const testName = (v: EditorView, from: number) => {
      const line = v.state.doc.lineAt(from);
      const match = TEST_LINE.exec(line.text);
      if (!match) return "";
      if (match[3]) return match[3];
      for (let n = line.number - 1; match[1] && n > 0; n--) {
        const owner = /^class\s+(\w+)/.exec(v.state.doc.line(n).text);
        if (owner) return `${owner[1]}::${match[2]}`;
      }
      return match[2];
    };
    const editor = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: props.loaded.text,
        extensions: [
          parts.current.blame.of([]), parts.current.wrap.of([]), parts.current.conflict.of([]), points, stopped, notes,
          gutter({
            class: "points", markers: (v) => v.state.field(points), initialSpacer: () => dot,
            domEventHandlers: press((line) => latest.current.onToggle(line)),
          }),
          lineNumbers({ domEventHandlers: press((line) => latest.current.onToggle(line)) }),
          isPython && /(^|\/)(tests?|test_\w+|\w+_test)(\/|\.py$)/.test(path) ? gutter({
            class: "tests", initialSpacer: () => run,
            lineMarker: (v, block) => TEST_LINE.test(v.state.doc.lineAt(block.from).text) ? run : null,
            domEventHandlers: press((line, v, event) => {
              const name = testName(v, v.state.doc.line(line).from);
              if (name) latest.current.onTest(name, event.altKey);
            }),
          }) : [],
          /\.(pyi?|json|[mc]?jsx?|tsx?)$/.test(path) ? [problems(taskId, path, () => !!latest.current.conflict), lintGutter()] : [],
          foldGutter(), highlightActiveLineGutter(), history(), drawSelection(), indentOnInput(), bracketMatching(), closeBrackets(),
          rectangularSelection(), crosshairCursor(), highlightActiveLine(), highlightSelectionMatches(), search({ top: true }), indentUnit.of(isPython || path.endsWith(".java") ? "    " : "  "),
          EditorState.allowMultipleSelections.of(true), EditorState.phrases.of(WORDS),
          autocompletion(isPython ? { override: [complete] } : {}),
          codeColours, parts.current.theme.of(theme(props.dark)),
          language ? language[1]() : [],
          parts.current.locked.of(EditorState.readOnly.of(props.readOnly)),
          parts.current.diff.of(differences(props.original)),
          Prec.high(keymap.of([
            { key: "Mod-s", preventDefault: true, run: () => { latest.current.onBlur(); return true; } },
            { key: "Mod-b", run: (v) => jump(v, v.state.selection.main.head) }, { key: "F12", run: (v) => jump(v, v.state.selection.main.head) },
            { key: "Mod-F8", run: here((line) => latest.current.onToggle(line)) },
            { key: "Mod-d", run: copyLineDown, preventDefault: true }, { key: "Mod-Backspace", run: deleteLine }, { key: "Mod-y", run: deleteLine },
            { key: "Mod-/", run: toggleComment }, { key: "Mod-l", run: gotoLine, preventDefault: true },
            { key: "Mod-Alt-l", run: () => { latest.current.onFormat(); return true; } }, { key: "F2", run: nextDiagnostic },
            { key: "Shift-F6", run: () => { latest.current.onRefactor("rename"); return true; } },
            { key: "Mod-Alt-v", run: () => { latest.current.onRefactor("extract_variable"); return true; } },
            { key: "Mod-Alt-m", run: () => { latest.current.onRefactor("extract_function"); return true; } },
            { key: "Mod-Alt-n", run: () => { latest.current.onRefactor("inline"); return true; } },
            { key: "Mod-F6", run: () => { latest.current.onRefactor("signature"); return true; } },
            { key: "F6", run: () => { latest.current.onRefactor("move"); return true; } },
            { key: "Ctrl-Alt-o", run: () => { latest.current.onRefactor("imports"); return true; } },
            { key: "Alt-F7", run: () => { latest.current.onUsages(); return true; } },
            { key: "Alt-Enter", run: () => { latest.current.onAsk(); return true; } },
            { key: "Tab", run: acceptCompletion },
          ])),
          keymap.of([indentWithTab, ...closeBracketsKeymap, ...completionKeymap, ...foldKeymap, ...defaultKeymap, ...historyKeymap, ...searchKeymap]),
          EditorView.domEventHandlers({
            mousedown(event, v) {
              if (!(event.metaKey || event.ctrlKey) || event.button) return false;
              const position = v.posAtCoords({ x: event.clientX, y: event.clientY });
              return position === null ? false : jump(v, position);
            },
            contextmenu(event, v) {
              const position = v.posAtCoords({ x: event.clientX, y: event.clientY });
              const { from, to } = v.state.selection.main;
              // Like any IDE: a click outside the selection moves the cursor there first.
              if (position !== null && (position < from || position > to)) v.dispatch({ selection: { anchor: position } });
              event.preventDefault();
              latest.current.onMenu(event.clientX, event.clientY);
              return true;
            },
            blur: () => { latest.current.onBlur(); },
          }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged && !update.transactions.some((item) => item.annotation(external))) {
              latest.current.onChange(update.state.doc.toString());
              const added = homesOf(latest.current.loaded);
              if (drafting.current || added.size) {
                const before = update.startState.doc.toString().split("\n");
                added.forEach((home, id) => added.set(id, follow(home, update, before)));
                if (drafting.current) setDraft((old) => old && follow(old, update, before));
              }
            }
            if (update.selectionSet || update.docChanged) {
              const line = update.state.doc.lineAt(update.state.selection.main.head);
              latest.current.onCursor(line.number, update.state.selection.main.head - line.from + 1);
            }
          }),
          EditorView.contentAttributes.of({ "aria-label": t("Code of {0}", path), tabindex: "0" }),
        ],
      }),
    });
    view.current = editor;
    latest.current.handle({
      focus: () => editor.focus(),
      selection: () => {
        const { from, to } = editor.state.selection.main;
        return { text: editor.state.sliceDoc(from, to), from: editor.state.doc.lineAt(from).number, to: editor.state.doc.lineAt(to).number };
      },
      place: () => {
        const { state } = editor;
        const { from, to, head } = state.selection.main;
        const first = state.doc.lineAt(from), last = state.doc.lineAt(to);
        const word = state.wordAt(head);
        return { line: first.number, column: from - first.from, end_line: last.number, end_column: to - last.from, word: word ? state.sliceDoc(word.from, word.to) : "" };
      },
      reformat: async () => {
        const before = editor.state.doc;
        const { content } = await api<{ content: string }>(`tasks/${latest.current.taskId}/format/`, "POST", { path: latest.current.path, content: before.toString() });
        const old = before.toString();
        if (editor.state.doc !== before || content === old) return;
        // Only what changes, so the cursor, the breakpoints and the comments stay where they are.
        editor.dispatch({ changes: diff(old, content).map(({ fromA, toA, fromB, toB }) => ({ from: fromA, to: toA, insert: content.slice(fromB, toB) })) });
      },
      edit: async (action) => {
        editor.focus();
        if (action in COMMANDS) { COMMANDS[action as keyof typeof COMMANDS](editor); return; }
        const { from, to } = editor.state.selection.main;
        if (action === "paste") editor.dispatch(editor.state.replaceSelection(await navigator.clipboard.readText()));
        else if (from !== to) {
          await navigator.clipboard.writeText(editor.state.sliceDoc(from, to));
          if (action === "cut") editor.dispatch(editor.state.replaceSelection(""));
        }
        editor.focus();
      },
    });
    return () => { latest.current.handle(null); editor.destroy(); };
  }, [props.path]);

  // New text from disk: change only what differs, so cursor and scroll stay put.
  useEffect(() => {
    const editor = view.current!;
    const old = editor.state.doc.toString();
    const { text } = props.loaded;
    if (old === text) return;
    let from = 0;
    while (from < old.length && old[from] === text[from]) from++;
    let end = 0;
    while (end < Math.min(old.length, text.length) - from && old[old.length - 1 - end] === text[text.length - 1 - end]) end++;
    editor.dispatch({ changes: { from, to: old.length - end, insert: text.slice(from, text.length - end) }, annotations: external.of(true) });
  }, [props.loaded]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.locked.reconfigure(EditorState.readOnly.of(props.readOnly)) }); }, [props.readOnly]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.theme.reconfigure(theme(props.dark)) }); }, [props.dark]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.diff.reconfigure(differences(props.original)) }); if (props.original === null && draft && !draft.body.trim()) setDraft(null); }, [props.original]);
  useEffect(() => {
    const { blame } = props;
    view.current!.dispatch({ effects: parts.current.blame.reconfigure(!blame ? [] : gutter({
      class: "blame", lineMarker: (v, block) => { const line = blame[v.state.doc.lineAt(block.from).number - 1]; return line ? new Author(line) : null; },
      domEventHandlers: { click: (v, block) => { latest.current.onAuthor(v.state.doc.lineAt(block.from).number); return true; } },
    })) });
  }, [props.blame]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.wrap.reconfigure(props.wrap ? EditorView.lineWrapping : []) }); }, [props.wrap, props.path]);
  const doing = props.conflict && JSON.stringify(props.conflict);
  useEffect(() => {
    const editor = view.current!;
    editor.dispatch({ effects: parts.current.conflict.reconfigure(doing ? conflictBoxes(JSON.parse(doing)) : []) });
    if (doing && latest.current.working) toConflict(editor, -1);
  }, [doing, props.path]);
  const margin = (event: PageMouseEvent) => {
    if (!(event.target as Element).closest(".cm-gutters")) return;
    event.preventDefault();
    const v = view.current!;
    v.focus();
    const { from } = v.lineBlockAtHeight(event.clientY - v.documentTop);
    props.onMargin(event.clientX, event.clientY, v.state.doc.lineAt(from).number);
  };
  // Only what is on screen looks again at the files, and a hidden editor does it when it comes back.
  const seen = useRef(props.version);
  useEffect(() => {
    if (!props.visible || seen.current === props.version) return;
    seen.current = props.version;
    view.current!.dispatch({ effects: filesChanged.of(null) });
  }, [props.version, props.visible]);
  const marks = props.breakpoints.join();
  useEffect(() => { view.current!.dispatch({ effects: setPoints.of(marks ? marks.split(",").map(Number) : []) }); }, [marks, props.loaded]);
  useEffect(() => {
    const editor = view.current!;
    editor.requestMeasure();
    if (!props.visible) return;
    const line = props.stoppedAt ?? props.target?.line;
    editor.dispatch({ effects: setStopped.of(props.stoppedAt) });
    if (line && line <= editor.state.doc.lines) {
      const { from } = editor.state.doc.line(line);
      editor.dispatch({ selection: { anchor: from }, effects: EditorView.scrollIntoView(from, { y: "center" }) });
      editor.focus();
    }
  }, [props.stoppedAt, props.target, props.visible]);

  // A hidden editor must not keep the keyboard: keys would go to the wrong file.
  useEffect(() => { if (!props.visible) view.current!.contentDOM.blur(); else if (props.working) view.current!.focus(); }, [props.visible, props.working]);

  // Comments show in the diff, anchored to their line. One being written that lost it stays above the code, and goes with the line it was written for.
  const placed: { key: string; line: number | null; content: ReactNode }[] = [];
  if (props.original !== null) {
    const lines = props.now().split("\n");
    for (const comment of props.comments) {
      const line = placeOf(comment, props.loaded, lines);
      if (line) placed.push({ key: `c${comment.id}`, line, content: props.renderComment(comment) });
    }
    if (draft) {
      const line = placeComment(draft, lines);
      placed.push({ key: "draft", line, content: props.renderDraft({ ...draft, line: line ?? draft.line }, (body) => setDraft({ ...draft, body }), () => { setDraft(null); view.current?.focus(); }) });
    }
  }
  const hostFor = (key: string) => {
    let node = slots.current.get(key);
    if (!node) {
      node = document.createElement("div");
      node.className = "note-host";
      node.contentEditable = "false";
      slots.current.set(key, node);
    }
    return node;
  };
  const layout = placed.map((item) => `${item.key}:${item.line}`).join();
  useEffect(() => {
    const editor = view.current!;
    const written = placed.find(({ key }) => key === "draft"), box = slots.current.get("draft");
    const writing = asked.current || !!box?.contains(document.activeElement);
    const folds = written?.line ? foldsOver(editor.state, editor.state.doc.line(Math.min(written.line, editor.state.doc.lines)).to) : [];
    editor.dispatch({ effects: [setNotes.of(placed.flatMap(({ key, line }) => line ? [{ key, line, host: hostFor(key) }] : [])), ...folds.map((from) => uncollapseUnchanged.of(from))] });
    if (box && written && !written.line) host.current!.prepend(box);
    else if (box?.parentElement === host.current) box!.remove();
    if (written && writing) box?.querySelector("textarea")?.focus();
    asked.current = false;
    const observer = new ResizeObserver(() => editor.requestMeasure());
    placed.forEach(({ key }) => observer.observe(hostFor(key)));
    return () => observer.disconnect();
  }, [layout, draft, props.loaded, props.original]);

  return <>
    <div className="editor" ref={host} hidden={!props.visible} onContextMenu={margin} />
    {placed.map((item) => createPortal(item.content, hostFor(item.key), item.key))}
  </>;
}
