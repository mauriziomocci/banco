import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { css } from "@codemirror/lang-css";
import { html } from "@codemirror/lang-html";
import { java } from "@codemirror/lang-java";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { python } from "@codemirror/lang-python";
import { yaml } from "@codemirror/lang-yaml";
import { bracketMatching, defaultHighlightStyle, indentUnit, syntaxHighlighting } from "@codemirror/language";
import { highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { Compartment, EditorState, RangeSet, StateEffect, StateField } from "@codemirror/state";
import { oneDarkHighlightStyle } from "@codemirror/theme-one-dark";
import { Decoration, type DecorationSet, EditorView, GutterMarker, drawSelection, gutter, highlightActiveLine, keymap, lineNumbers } from "@codemirror/view";
import { useEffect, useRef } from "react";

const languages: [RegExp, () => ReturnType<typeof python>][] = [
  [/\.pyi?$/, python], [/\.tsx?$/, () => javascript({ typescript: true, jsx: true })],
  [/\.[mc]?jsx?$/, () => javascript({ jsx: true })], [/\.java$/, java], [/\.json$/, json],
  [/\.(html|vue|svg|xml)$/, html], [/\.s?css$/, css], [/\.ya?ml$/, yaml],
];

const setBreakpoints = StateEffect.define<number[]>();
const setCurrent = StateEffect.define<number | null>();

class Dot extends GutterMarker {
  toDOM() {
    const dot = document.createElement("span");
    dot.className = "dot";
    return dot;
  }
}
const dot = new Dot();
const breakpoints = StateField.define<RangeSet<GutterMarker>>({
  create: () => RangeSet.empty,
  update(value, transaction) {
    value = value.map(transaction.changes);
    for (const effect of transaction.effects) {
      if (effect.is(setBreakpoints)) {
        const { doc } = transaction.state;
        value = RangeSet.of(
          effect.value.filter((n) => n <= doc.lines).map((n) => dot.range(doc.line(n).from)), true);
      }
    }
    return value;
  },
});
const currentLine = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(value, transaction) {
    for (const effect of transaction.effects) {
      if (effect.is(setCurrent)) {
        const n = effect.value;
        value = n && n <= transaction.state.doc.lines
          ? Decoration.set(Decoration.line({ class: "stopped" }).range(transaction.state.doc.line(n).from))
          : Decoration.none;
      }
    }
    return value;
  },
  provide: (field) => EditorView.decorations.from(field),
});

type Props = {
  path: string; content: string; dark: boolean; readOnly: boolean; line: number | null;
  points: number[]; stoppedAt: number | null;
  onChange: (value: string) => void; onSave: () => void; onToggle: (line: number) => void;
  onDefinition: (line: number, column: number) => void;
};

export function Editor(props: Props) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef(props);
  latest.current = props;
  const locked = useRef(new Compartment());

  useEffect(() => {
    const language = languages.find(([pattern]) => pattern.test(props.path));
    const jump = (target: EditorView, position: number) => {
      const line = target.state.doc.lineAt(position);
      latest.current.onDefinition(line.number, position - line.from);
      return true;
    };
    const editor = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: props.content,
        extensions: [
          breakpoints, currentLine,
          gutter({
            class: "points", markers: (v) => v.state.field(breakpoints), initialSpacer: () => dot,
            domEventHandlers: {
              mousedown(v, block) { latest.current.onToggle(v.state.doc.lineAt(block.from).number); return true; },
            },
          }),
          lineNumbers(), history(), drawSelection(), bracketMatching(), highlightActiveLine(),
          highlightSelectionMatches(), search({ top: true }), indentUnit.of("    "),
          syntaxHighlighting(props.dark ? oneDarkHighlightStyle : defaultHighlightStyle),
          EditorView.theme({}, { dark: props.dark }),
          language ? language[1]() : [],
          locked.current.of(EditorState.readOnly.of(props.readOnly)),
          keymap.of([
            { key: "Mod-s", preventDefault: true, run: () => { latest.current.onSave(); return true; } },
            { key: "F12", run: (v) => jump(v, v.state.selection.main.head) },
            { key: "F9", run: (v) => { latest.current.onToggle(v.state.doc.lineAt(v.state.selection.main.head).number); return true; } },
            indentWithTab, ...defaultKeymap, ...historyKeymap, ...searchKeymap,
          ]),
          EditorView.domEventHandlers({
            mousedown(event, v) {
              if (!(event.metaKey || event.ctrlKey) || event.button) return false;
              const position = v.posAtCoords({ x: event.clientX, y: event.clientY });
              return position === null ? false : jump(v, position);
            },
          }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) latest.current.onChange(update.state.doc.toString());
          }),
          EditorView.contentAttributes.of({ "aria-label": `Codice di ${props.path}` }),
        ],
      }),
    });
    view.current = editor;
    return () => editor.destroy();
    // A different file, content from disk or theme needs a fresh editor.
  }, [props.path, props.content, props.dark]);

  useEffect(() => {
    view.current?.dispatch({ effects: locked.current.reconfigure(EditorState.readOnly.of(props.readOnly)) });
  }, [props.readOnly, props.path, props.content, props.dark]);
  const points = props.points.join();
  useEffect(() => {
    view.current?.dispatch({ effects: setBreakpoints.of(points ? points.split(",").map(Number) : []) });
  }, [points, props.path, props.content, props.dark]);
  useEffect(() => {
    const editor = view.current;
    if (!editor) return;
    editor.dispatch({ effects: setCurrent.of(props.stoppedAt) });
    const target = props.stoppedAt ?? props.line;
    if (target && target <= editor.state.doc.lines) {
      const { from } = editor.state.doc.line(target);
      editor.dispatch({ selection: { anchor: from }, effects: EditorView.scrollIntoView(from, { y: "center" }) });
    }
  }, [props.stoppedAt, props.line, props.path, props.content, props.dark]);

  return <div className="editor" ref={host} />;
}
