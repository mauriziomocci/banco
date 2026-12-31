// The line of a comment, case by case, with the history and the comparison of the page. test_editor.py runs it from the folder of the page.
import { history, moveLineDown, moveLineUp, redo, undo } from "@codemirror/commands";
import { EditorState, Transaction } from "@codemirror/state";
import { DRAFT, external, homeOf, moveHomes, remember } from "./src/anchor.ts";
import { changesBetween, inAnyStyle } from "./src/compare.ts";

/** A file with comments. What happens to it is told as a person sees it: lines by number, keys, another program. */
class File {
  constructor(text) {
    this.homes = new Map();
    this.said = new Map();
    this.time = 0;
    this.state = EditorState.create({ doc: text, extensions: [history(), remember(this.homes)] });
  }
  get text() { return this.state.doc.toString(); }
  line(n) { return this.state.doc.line(n); }

  /** As a comment that comes: its text tells where it is. */
  comment(line, id = DRAFT, line_text = this.line(line).text) {
    this.said.set(id, { line, line_text });
    this.homes.set(id, homeOf({ side: "new", line, line_text }, this.state.doc));
    return this;
  }
  /** The line where a comment is, or null, then the text and the number that the server is told. */
  at(id = DRAFT) {
    const home = this.homes.get(id), { line, line_text } = home ?? this.said.get(id);
    return [home && !home.cut ? line : null, line_text, line];
  }
  /** The server gives a number to the one being written. */
  add(id) { this.homes.set(id, this.homes.get(DRAFT)); this.homes.delete(DRAFT); return this; }

  step(tr) {
    const { startState, state, changes } = tr;
    this.state = state;
    if (tr.docChanged) moveHomes(this.homes, { startState, state, changes, transactions: [tr] });
    return this;
  }
  change(changes, userEvent, ...more) { return this.step(this.state.update({ changes, ...(userEvent ? { userEvent } : {}), annotations: [Transaction.time.of(this.time += 1000), ...more] })); }
  edit(from, to, insert = "", userEvent = "input.paste") { return this.change({ from, to, insert }, userEvent); }
  type(words, at) { [...words].forEach((key, n) => this.edit(at + n, at + n, key, "input.type")); return this; }
  after(line, words) { return this.type(words, this.line(line).to); }
  over(first, last, words) { return this.edit(this.line(first).from, this.line(last).to, words); }
  /** As Mod-y does. */
  cut(first, last = first) {
    const { from } = this.line(first), { to } = this.line(last);
    return from ? this.edit(from - 1, to, "", "delete.line") : this.edit(0, Math.min(this.state.doc.length, to + 1), "", "delete.line");
  }
  /** The same key many times, each on the character after `from`. */
  forward(times, from) { for (let n = 0; n < times; n++) this.edit(from, from + 1, "", "delete.forward"); return this; }
  backward(times, from) { for (let n = 0; n < times; n++) this.edit(from - n - 1, from - n, "", "delete.backward"); return this; }
  run(command, line) {
    if (line) this.state = this.state.update({ selection: { anchor: this.line(line).from } }).state;
    command({ state: this.state, dispatch: (tr) => this.step(tr) });
    return this;
  }
  undo() { return this.run(undo); }
  redo() { return this.run(redo); }

  /** Another program writes the file. */
  disk(change) { return this.change(changesBetween(this.text, change(this.text.split("\n")).join("\n")), null, external.of(true)); }
  /** The same, with nothing that tells what stayed. */
  whole(text) { return this.change({ from: 0, to: this.state.doc.length, insert: text }, null, external.of(true)); }
  reformat(text) { return this.change(changesBetween(this.text, text, inAnyStyle)); }
}
const open = (text, line, id) => line ? new File(text).comment(line, id) : new File(text);
const known = (text, line, words) => open(text).comment(line, 9, words).at(9);
const replaced = (line, words) => (rows) => rows.with(line - 1, words);

const wrong = [];
const is = (name, got, want) => { if (JSON.stringify(got) !== JSON.stringify(want)) wrong.push({ name, got, want }); };

// --- cut away and back, with equal lines around ------------------------------------------------
const NONE = "    return None";
const THREE = `def one():\n    x = 1\n${NONE}\n\ndef two():\n    y = 2\n${NONE}\n\ndef three():\n    z = 3\n${NONE}\n`;
let f = open(THREE, 7).cut(7);
is("cut away, it does not go to an equal line", f.at(), [null, NONE, 7]);
is("undo gives its line back, not an equal one", f.undo().at(), [7, NONE, 7]);
is("redo takes it away", f.redo().at(), [null, NONE, 7]);
is("and undo again", f.undo().at(), [7, NONE, 7]);
is("written again by hand in the same place", f.cut(7).after(6, `\n${NONE}`).at(), [7, NONE, 7]);
is("cut with all the others and undone", f.cut(1, 11).undo().at(), [7, NONE, 7]);
is("everything over itself", open(THREE, 7).edit(0, THREE.length, THREE).at(), [7, NONE, 7]);
is("everything gone, and undo", open(THREE, 7).edit(0, THREE.length).undo().at(), [7, NONE, 7]);
is("pasted over with others, equal ones too", open("a\n}\nb\n}\nc", 4).over(1, 5, "A\n}\nB\n}\nC").at(), [4, "}", 4]);
is("cut with equal lines, a line above, put back", open("a\n}\n}\n}\nb", 3).cut(2, 4).edit(0, 0, "z\n").edit(3, 3, "\n}\n}\n}").at(), [4, "}", 4]);
is("first line, cut", open("x\nx\nb", 1).cut(1).at(), [null, "x", 1]);
is("first line, and undo", open("x\nx\nb", 1).cut(1).undo().at(), [1, "x", 1]);
is("last line without an end, cut", open("x\na\nx", 3).cut(3).at(), [null, "x", 3]);
is("last line, and undo", open("x\na\nx", 3).cut(3).undo().at(), [3, "x", 3]);
f = open(THREE, 7).cut(7).add(5);
is("added without its line: not an equal one", f.at(5), [null, NONE, 7]);
is("added, and undo", f.undo().at(5), [7, NONE, 7]);
f = open(THREE, 7).add(5);
is("added: the same line", f.at(5), [7, NONE, 7]);
is("added, and changed on the disk", f.disk(replaced(7, "    return 2")).at(5), [null, NONE, 7]);
is("added while its line changes, it goes on from there", open(THREE, 7).after(7, "x").add(5).after(7, "y").at(5), [7, `${NONE}xy`, 7]);

// --- empty lines -------------------------------------------------------------------------------
f = open("a\n\nb\n\nc", 2).backward(1, 2);
is("an empty line and Backspace", f.at(), [null, "", 2]);
is("an empty line, and undo", f.undo().at(), [2, "", 2]);
is("an empty line is cut", f.cut(2).at(), [null, "", 2]);
is("Enter in its place", f.after(1, "\n").at(), [2, "", 2]);
is("the line above an empty one is cut: it stays", open("a\nb\n\nc", 3).edit(2, 4, "", "delete.cut").at(), [2, "", 2]);
is("a file with one empty line", open("", 1).at(), [1, "", 1]);
is("an empty line moved down", open("a\n\nb\nc", 2).run(moveLineDown, 2).at(), [3, "", 3]);
is("an empty line moved up", open("a\nb\n\nc", 3).run(moveLineUp, 3).at(), [2, "", 2]);
is("an empty line, and the one below moved up", open("a\n\nb\nc", 2).run(moveLineUp, 3).at(), [3, "", 3]);
is("a line pasted at the start of an empty one", open("a\n\nb", 2).edit(2, 2, "x\n").at(), [3, "", 3]);
is("typed at the end of the line above the gap", open("cd\n\n\n", 3).cut(3, 4).after(1, "x").after(1, "\n\n").at(), [3, "", 3]);

// --- another program changes the file ----------------------------------------------------------
const above = (...lines) => (rows) => [...lines, ...rows];
f = open(THREE, 7).disk(replaced(7, "    return 2"));
is("disk: the line changed there, and the equal ones are not it", f.at(), [null, NONE, 7]);
is("disk: its height goes with the lines above", f.disk(above("import os", "")).at(), [null, NONE, 9]);
is("disk: changed back, it is on it again", f.disk(replaced(9, NONE)).at(), [9, NONE, 9]);
is("disk: undone here, its line is back", open(THREE, 7).disk(replaced(7, "    return 2")).undo().at(), [7, NONE, 7]);
is("disk: only one equal line is left, and it is not it", open(THREE.split("\n").slice(0, 8).join("\n"), 7).disk(replaced(7, "    return 2")).at(), [null, NONE, 7]);
is("disk: lines added above", open(THREE, 7).disk(above("import os", "")).at(), [9, NONE, 9]);
is("disk: an equal line added above", open(THREE, 7).disk(above("def zero():", NONE, "")).at(), [10, NONE, 10]);
is("disk: a line cut there", open(THREE, 7).disk((rows) => rows.toSpliced(6, 1)).at(), [null, NONE, 7]);
is("disk: the first of three functions cut", open(THREE, 7).disk((rows) => rows.slice(4)).at(), [3, NONE, 3]);
is("disk: typed here first, then lines above", open(THREE, 7).after(7, "0").disk(above("import os")).at(), [8, `${NONE}0`, 8]);
is("disk: an empty line, with lines above and one far away", open(THREE, 4).disk((rows) => ["import os", ...rows, "end = 1"]).at(), [5, "", 5]);
is("disk: Windows line ends", open("a\r\nx\r\nb\r\nx\r\n", 4).disk(above("0")).at(), [5, "x", 5]);
const long = Array.from({ length: 5000 }, (_, n) => n % 9 ? `total_${n} = ${n}` : NONE);
is("disk: a long file, two changes far away", open(long.join("\n"), 2503).disk((rows) => ["import os", ...rows.slice(0, -1), "end"]).at(), [2504, NONE, 2504]);
is("no comparison: the same number has its text", open("a\nx\nb\nx", 2).whole("c\nx\nd\nx").at(), [2, "x", 2]);
is("no comparison: one line has its text", open("a\nx\nb", 2).whole("c\nd\ne\nx").at(), [4, "x", 4]);
is("no comparison: more than one, none", open("a\nx\nb", 2).whole("x\nd\ne\nx").at(), [null, "x", 2]);
is("no comparison: nobody", open("a\nx\nb", 2).whole("c\nd").at(), [null, "x", 2]);

// --- only the text tells -----------------------------------------------------------------------
is("it comes: the same number", known(THREE, 7, NONE), [7, NONE, 7]);
is("it comes: the only line", known(THREE, 40, "    y = 2"), [6, "    y = 2", 6]);
is("it comes: more than one, none", known(THREE, 40, NONE), [null, NONE, 40]);
is("it comes: nobody", known(THREE, 3, "gone"), [null, "gone", 3]);
is("it comes, and its text is typed later: nothing tells that it is its line", open(THREE).comment(3, 9, "gone").after(1, "\ngone").at(9), [null, "gone", 3]);
const TWO = `def a():\n    x = 1\n${NONE}\n\ndef b():\n    y = 2\n${NONE}\n\ndef c():\n    pass`;
is("two Enter at the top bring an equal line on its number: still none", open(TWO).comment(5, 9, NONE).edit(0, 0, "\n").edit(0, 0, "\n").at(9), [null, NONE, 5]);
is("only one equal line is left: still none", open(TWO).comment(5, 9, NONE).after(3, "x").at(9), [null, NONE, 5]);

// --- typing ------------------------------------------------------------------------------------
is("Enter before its words", open("a\n    b", 2).edit(6, 6, "\n    ", "input").at(), [3, "    b", 3]);
is("Enter in the middle", open("a\nbc\nd", 2).edit(3, 3, "\n", "input").at(), [2, "b", 2]);
f = open("one\ntwo\nthree", 2).backward(1, 4);
is("Backspace at its start joins it", f.at(), [1, "onetwo", 1]);
is("and Enter there parts them: its own words are below", f.edit(3, 3, "\n", "input").at(), [2, "two", 2]);
is("written over, one key at a time", open("a\nbc\nd", 2).edit(2, 4, "").type("xyz", 2).at(), [2, "xyz", 2]);
is("joined to a line of blanks, those are its own", open("z\n  \naa\n}", 3).backward(1, 5).edit(2, 2, "b").edit(5, 7, "", "delete.selection").at(), [2, "b  ", 2]);
const FOUR = "a = 1\nb = 2\nc = 3\nd = 4";
is("Delete at the end of the line above, until it is gone", open(FOUR, 3).forward(6, 11).at(), [null, "c = 3", 3]);
is("Backspace from the line below, until it is gone", open(FOUR, 2).backward(6, 12).at(), [null, "b = 2", 2]);
is("the same with an equal line above", open("}\n}\na", 2).forward(2, 1).at(), [null, "}", 2]);
f = open(FOUR, 2).edit(6, 11, "", "delete.selection").backward(1, 6);
is("emptied and then cut, it keeps the text it was written for", f.at(), [null, "b = 2", 2]);
is("and it comes back", f.edit(5, 5, "\nb = 2").at(), [2, "b = 2", 2]);

// --- moves and pastes --------------------------------------------------------------------------
is("the line above it moves down", open("a\nx\nb", 2).run(moveLineDown, 1).at(), [1, "x", 1]);
is("the line below it moves up", open("a\nx\nb", 2).run(moveLineUp, 3).at(), [3, "x", 3]);
is("it moves down", open("a\nx\nb", 2).run(moveLineDown, 2).at(), [3, "x", 3]);
is("an equal line moved beside the gap does not take it", open("pass\nx\npass\nend", 3).cut(3).run(moveLineUp, 2).at(), [null, "pass", 3]);
is("an equal line cut and pasted back beside the gap does not take it", open(TWO, 7).cut(7).over(2, 6, `    x = 1\n${NONE}\n\ndef b():\n    y = 2`).at(), [null, NONE, 7]);
const WORDS = ["one", "two", "three"];
WORDS.forEach((word, n) => {
  const cut = () => open("top\none\ntwo\nthree\nend", n + 2).edit(4, 18, "", "delete.cut");
  is(`three lines cut and written again after the line above, on ${word}`, cut().edit(3, 3, `\n${WORDS.join("\n")}`).at(), [n + 2, word, n + 2]);
  is(`three lines cut and written again before the line below, on ${word}`, cut().edit(4, 4, `${WORDS.join("\n")}\n`).at(), [n + 2, word, n + 2]);
});
const OK = "    assert response.status_code == 200";
const checks = (...names) => names.flatMap((name) => [`def test_${name}(client):`, `    response = client.get("/${name}")`, OK, ""]).join("\n"), ABC = checks("a", "b", "c");
is("everything replaced, with one more function above", open(ABC, 7).edit(0, ABC.length, checks("new", "a", "b", "c")).at(), [11, OK, 11]);
is("two functions replaced, with one more above", open(ABC, 7).over(1, 8, checks("new", "a", "b")).at(), [11, OK, 11]);
is("cut and written again in the other order", open(ABC, 7).over(1, 8, checks("b", "a")).at(), [3, OK, 3]);
f = open("}\n\n}\n\n  \n  a\na\n", 7).edit(13, 15, "a\nb\na");
is("a paste with its text twice: none", f.at(), [null, "a", 7]);
is("and then a letter in one of the two: the other one is not it", f.after(7, "a").at(), [null, "a", 7]);

// --- a file of steps, as in e2e/notes.py ---------------------------------------------------------
const ROWS = Array.from({ length: 60 }, (_, n) => `step_${n + 1} = ${n + 1}`), STEPS = `${ROWS.join("\n")}\n`;
for (const id of [DRAFT, 3]) {
  const start = (line, text = STEPS) => open(text, line, id), who = id ? "added" : "being written", next = start(12).line(13).from;
  is(`steps, ${who}: at the end of its line`, start(12).after(12, "00").at(id), [12, "step_12 = 1200", 12]);
  is(`steps, ${who}: a new line after it`, start(12).after(12, "\nx").at(id), [12, "step_12 = 12", 12]);
  is(`steps, ${who}: at the start of the next line`, start(12).type("x", next).at(id), [12, "step_12 = 12", 12]);
  is(`steps, ${who}: the next line is joined on purpose`, start(12).forward(1, next - 1).at(id), [12, "step_12 = 12step_13 = 13", 12]);
  is(`steps, ${who}: at the end of the file`, start(60, ROWS.join("\n")).after(60, "0").at(id), [60, "step_60 = 600", 60]);
}
is("steps: a line just written", open(STEPS).after(10, "\nfresh = 1").comment(11).at(), [11, "fresh = 1", 11]);
f = open(STEPS).after(8, "\none = 1\ntwo = 2").comment(14);
is("steps: others written above meanwhile", f.after(9, "\nthree = 3").at(), [15, "step_12 = 12", 15]);
is("steps: the line itself changes", f.after(15, "0").at(), [15, "step_12 = 120", 15]);
is("steps: a line right below", f.after(15, "\nfour = 4").at(), [15, "step_12 = 120", 15]);
is("steps: typed here and written by another program", f.after(9, "\nfive = 5").after(16, "0").disk(above("above = 0")).at(), [17, "step_12 = 1200", 17]);
f = open(STEPS, 14, 3).after(14, "0").after(9, "\nx = 1");
is("steps: an added one follows", f.at(3), [15, "step_14 = 140", 15]);
is("steps: without its line on the disk", f.disk((rows) => rows.filter((row) => !row.startsWith("step_14"))).at(3), [null, "step_14 = 140", 15]);
for (const line of [15, 16, 17]) {
  f = open(STEPS, line).over(15, 17, "g").after(15, "one = 0");
  is(`steps: three typed over, on ${line}`, f.at(), [null, `step_${line} = ${line}`, line]);
  while (f.text !== STEPS) f.undo();
  is(`steps: and undo, on ${line}`, f.at(), [line, `step_${line} = ${line}`, line]);
}
is("steps: written again among others", open(STEPS, 16).over(15, 17, "two = 2\nthree = 3\nstep_16 = 16\nstep_17 = 17").at(), [17, "step_16 = 16", 17]);
is("steps: another program changes it while it is written", open(STEPS, 20).disk(replaced(20, "step_20 = 21")).at(), [null, "step_20 = 20", 20]);
f = open(STEPS, 18).add(4).cut(18);
is("steps: added, cut away", f.at(4), [null, "step_18 = 18", 18]);
is("steps: and back", f.undo().at(4), [18, "step_18 = 18", 18]);
is("steps: and it follows", f.after(18, "0").at(4), [18, "step_18 = 180", 18]);
is("steps: it comes when its line has other words", known(f.text, 18, "step_18 = 18"), [null, "step_18 = 18", 18]);
is("steps: it comes from the browser with an old number", known(STEPS, 40, "step_33 = 33"), [33, "step_33 = 33", 33]);
is("steps: the button moves it", open(STEPS, 11).comment(13).at(), [13, "step_13 = 13", 13]);
is("steps: other lines change", open(STEPS, 13).disk((rows) => rows.with(39, "step_40 = 4").with(59, "step_60 = 6")).at(), [13, "step_13 = 13", 13]);

// --- the formatter -----------------------------------------------------------------------------
is("reformatted: other blanks in its line, and new lines below", open("x\nstep_18  = 180\na=1\nb=2", 2).reformat("x\nstep_18 = 180\na = 1\nb = 2").at(), [2, "step_18 = 180", 2]);
["if a :", "  b=1", "  c = 1", "  d=1"].forEach((row, n, rows) => {
  const now = ["if a:", "    b = 1", "    c = 1", "    d = 1"];
  is(`reformatted: all the lines change, on ${JSON.stringify(row)}`, open(rows.join("\n"), n + 1).reformat(now.join("\n")).at(), [n + 1, now[n], n + 1]);
});
console.log(JSON.stringify(wrong));
