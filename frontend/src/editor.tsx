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
import { unifiedMergeView, uncollapseUnchanged } from "@codemirror/merge";
import { type Diagnostic, linter, lintGutter, nextDiagnostic } from "@codemirror/lint";
import { gotoLine, openSearchPanel, highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { Compartment, EditorState, type Line, Prec, RangeSet, StateEffect, StateField, type Range, Text } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, GutterMarker, WidgetType, crosshairCursor, drawSelection, gutter, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers, rectangularSelection } from "@codemirror/view";
import { type MouseEvent as PageMouseEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { DRAFT, type Home, external, homeOf, homeOn, moveHomes, remember } from "./anchor";
import type { Place, Refactoring } from "./refactor";
import { type BlameLine, type Comment, api } from "./api";
import { type Operation, conflictBoxes, toConflict } from "./boxes";
import { BY_LINES, changesBetween, inAnyStyle } from "./compare";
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
/** A dot on the line of each position. */
const dots = (doc: Text, positions: number[]) => RangeSet.of([...new Set(positions.map((at) => doc.lineAt(at).from))].map((from) => dot.range(from)), true);
const points = StateField.define<RangeSet<GutterMarker>>({
  create: () => RangeSet.empty,
  update(value, transaction) {
    const { doc } = transaction.state;
    // A breakpoint follows the text that started its line: Enter there takes it down with the line.
    if (transaction.docChanged) {
      const moved: number[] = [];
      for (const cursor = value.iter(); cursor.value; cursor.next()) moved.push(transaction.changes.mapPos(cursor.from, 1));
      value = dots(doc, moved);
    }
    for (const effect of transaction.effects) if (effect.is(setPoints)) value = dots(doc, effect.value.filter((n) => n <= doc.lines).map((n) => doc.line(n).from));
    return value;
  },
});
/** The lines with a breakpoint. */
const pointed = (state: EditorState) => {
  const lines: number[] = [];
  for (const cursor = state.field(points).iter(); cursor.value; cursor.next()) lines.push(state.doc.lineAt(cursor.from).number);
  return lines;
};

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
type Slot = { key: number; line: number; host: HTMLElement };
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
export type HalfComment = Pick<Comment, "side" | "line" | "line_text" | "body">;

/** Where the differences fold away what did not change, over this place. */
function foldsOver(state: EditorState, place: number): number[] {
  const found: number[] = [];
  for (const set of state.facet(EditorView.decorations)) if (!(set instanceof Function)) set.between(place, place, (from, to, { spec }) => { if (spec.block && from < to) found.push(from); });
  return found;
}

const diffView = (original: string) => unifiedMergeView({
  original, gutter: true, highlightChanges: true, collapseUnchanged: { margin: 4, minSize: 8 }, diffConfig: BY_LINES,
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
  taskId: number; path: string; /** What git is doing, when this file is in conflict. */ conflict: Operation | null; loaded: { text: string }; /** The files are being read again: the comments may talk about a text that is not here yet. */ behind: boolean; original: string | null; dark: boolean; readOnly: boolean; visible: boolean; /** The one that has the keyboard. */ working: boolean; version: string;
  target: { line: number } | null; breakpoints: number[]; stoppedAt: number | null; comments: Comment[]; blame: BlameLine[] | null; wrap: boolean;
  renderComment: (comment: Comment) => ReactNode; renderDraft: (draft: HalfComment, onChange: (body: string) => void, onClose: (added?: number) => void) => ReactNode;
  onChange: (text: string) => void; onBlur: () => void; onToggle: (line: number) => void; onPointsMoved: (lines: number[]) => void;
  onDefinition: (line: number, column: number) => void; onCursor: (line: number, column: number) => void;
  onTest: (name: string, debug: boolean) => void; onAsk: () => void; onFormat: () => void; onRefactor: (action: Refactoring) => void; onUsages: () => void; onMenu: (x: number, y: number) => void; onMargin: (x: number, y: number, line: number) => void; /** The author of a line was chosen. */ onAuthor: (line: number) => void; handle: (handle: EditorHandle | null) => void;
};

// taste-exempt: one CodeMirror view and the parts that change in it; the comments of its lines share that view and its slots.
export function Editor(props: Props) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef(props);
  latest.current = props;
  const parts = useRef({ locked: new Compartment(), theme: new Compartment(), diff: new Compartment(), blame: new Compartment(), wrap: new Compartment(), conflict: new Compartment() });
  const slots = useRef(new Map<number, HTMLElement>());
  const above = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useStored<HalfComment | null>(`banco-note-${props.taskId}-${props.path}`, null);
  const homes = useRef(new Map<number, Home | null>());
  const [moved, redraw] = useState({});  // the lines of the comments are others
  const close = (added?: number) => {
    const home = homes.current.get(DRAFT);
    if (added && home) homes.current.set(added, home);  // the text may have changed since it was sent
    homes.current.delete(DRAFT);
    setDraft(null);
  };
  const asked = useRef(false);  // the button beside a line, which takes the keyboard to the comment
  const theme = (dark: boolean) => EditorView.theme({}, { dark });
  const differences = (original: string | null) => original === null ? [] : [
    diffView(original),
    gutter({
      class: "note-gutter", lineMarker: () => plus, initialSpacer: () => plus,
      domEventHandlers: press((n, v) => {
        const home = homeOn(v.state.doc.line(n)), { line, line_text } = home;
        asked.current = true;
        homes.current.set(DRAFT, home);
        setDraft((old) => ({ side: "new", line, line_text, body: old?.body ?? "" }));
      }),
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
    const tellPlace = (state: EditorState) => {
      const { head } = state.selection.main, line = state.doc.lineAt(head);
      latest.current.onCursor(line.number, head - line.from + 1);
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
          foldGutter(), highlightActiveLineGutter(), history(), remember(homes.current), drawSelection(), indentOnInput(), bracketMatching(), closeBrackets(),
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
            if (update.docChanged) {
              if (!update.transactions.some((item) => item.annotation(external))) latest.current.onChange(update.state.doc.toString());
              const lines = pointed(update.state);
              if (lines.join() !== pointed(update.startState).join()) latest.current.onPointsMoved(lines);
              moveHomes(homes.current, update);
              const home = homes.current.get(DRAFT);
              if (home) setDraft((old) => old && { ...old, line: home.line, line_text: home.line_text });
              if (homes.current.size) redraw({});
            }
            if (update.selectionSet || update.docChanged) tellPlace(update.state);
          }),
          EditorView.contentAttributes.of({ "aria-label": t("Code of {0}", path), tabindex: "0" }),
        ],
      }),
    });
    view.current = editor;
    tellPlace(editor.state);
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
        editor.dispatch({ changes: changesBetween(old, content, inAnyStyle) });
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

  // New text from disk. The one before is still here: the comments follow the differences.
  useEffect(() => {
    const editor = view.current!;
    const old = editor.state.doc.toString(), text = props.loaded.text.replace(/\r\n?/g, "\n");  // as the editor ends its lines
    if (old !== text) editor.dispatch({ changes: changesBetween(old, text), annotations: external.of(true) });
  }, [props.loaded]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.locked.reconfigure(EditorState.readOnly.of(props.readOnly)) }); }, [props.readOnly]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.theme.reconfigure(theme(props.dark)) }); }, [props.dark]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.diff.reconfigure(differences(props.original)) }); if (props.original === null && draft && !draft.body.trim()) close(); }, [props.original]);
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
  useEffect(() => { view.current!.dispatch({ effects: setPoints.of(marks ? marks.split(",").map(Number) : []) }); }, [marks]);  // not on a new text: the dots have followed it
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

  // Each comment is on its line, which is followed also while the differences are closed. Without one it stays above the code, the one being written first, and says which line it was.
  const told: { id: number; said: Pick<Comment, "side" | "line" | "line_text">; content: ReactNode }[] = props.comments.map((comment) => ({ id: comment.id, said: comment, content: props.renderComment(comment) }));
  if (draft) {
    const { line, line_text } = homes.current.get(DRAFT) ?? draft;
    told.unshift({ id: DRAFT, said: draft, content: props.renderDraft({ ...draft, line, line_text }, (body) => setDraft((old) => old && { ...old, body }), (added) => { close(added); view.current?.focus(); }) });
  }
  // One that has just come looks for its line by its text, in the text that it was written on. If it finds none, it looks again when the file is read again.
  const looked = useRef(props.loaded);
  useEffect(() => {
    if (props.behind) return;
    const again = looked.current !== props.loaded, { doc } = view.current!.state;
    const lost = told.filter(({ id }) => again ? !homes.current.get(id) : !homes.current.has(id));
    looked.current = props.loaded;
    lost.forEach(({ id, said }) => homes.current.set(id, homeOf(said, doc)));
    if (lost.length) redraw({});
  });
  const lineOf = (id: number) => { const home = homes.current.get(id); return home && !home.cut ? home.line : null; };
  const placed = props.original === null ? [] : told.filter(({ id }) => homes.current.has(id));
  const hostFor = (id: number) => {
    let node = slots.current.get(id);
    if (!node) {
      node = document.createElement("div");
      node.className = "note-host";
      node.contentEditable = "false";
      slots.current.set(id, node);
    }
    return node;
  };
  const layout = placed.map(({ id }) => `${id}:${lineOf(id)}`).join(), written = homes.current.get(DRAFT);
  useEffect(() => {
    const editor = view.current!, now = placed.map(({ id }) => ({ key: id, line: lineOf(id), host: hostFor(id) }));
    const box = slots.current.get(DRAFT), writing = asked.current || !!box?.contains(document.activeElement);
    const line = now.find(({ key }) => key === DRAFT)?.line, folds = line ? foldsOver(editor.state, editor.state.doc.line(line).to) : [];
    editor.dispatch({ effects: [setNotes.of(now.flatMap(({ line, ...slot }) => line ? [{ ...slot, line }] : [])), ...folds.map((from) => uncollapseUnchanged.of(from))] });
    const lost = now.flatMap(({ line, host }) => line ? [] : [host]), { children } = above.current!;
    // Put there again, a box loses the keyboard, the accent that is being typed and how far it was scrolled.
    if (lost.length !== children.length || lost.some((host, n) => host !== children[n])) above.current!.replaceChildren(...lost);
    if (writing) box?.querySelector("textarea")?.focus();
    asked.current = false;
    const observer = new ResizeObserver(() => editor.requestMeasure());
    now.forEach(({ host }) => observer.observe(host));
    return () => observer.disconnect();
  }, [layout, moved, written, props.original]);
  const gone = ({ line, line_text }: Pick<Comment, "line" | "line_text">) => <p>{t("Line {0} is gone: {1}", line, line_text.trim() || t("it was empty"))}</p>;

  return <>
    <div className="editor" hidden={!props.visible} onContextMenu={margin}>
      <div className={placed.some(({ id }) => !lineOf(id)) ? "orphans" : undefined} ref={above} />
      <div className="slot" ref={host} />
    </div>
    {placed.map(({ id, said, content }) => createPortal(<>{!lineOf(id) && gone(homes.current.get(id) ?? said)}{content}</>, hostFor(id), `${id}`))}
  </>;
}
