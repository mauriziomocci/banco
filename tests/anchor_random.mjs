// Random changes on a file with comments, with the history and the comparison of the page. test_editor.py runs it from the folder of the page.
// Where a comment must be is known without mapping a place: each character has its own mark, so it is known whose letters a line has.
// What works on whole lines (moves, pastes, another program) also knows where each line went.
import { history, redo, redoDepth, undo, undoDepth } from "@codemirror/commands";
import { EditorState, Transaction } from "@codemirror/state";
import { DRAFT, external, homeOf, homeOn, moveHomes, remember } from "./src/anchor.ts";
import { changesBetween } from "./src/compare.ts";

const SEQUENCES = 8000;
const WORDS = ["", "", "", "a", "a", "a", "b", "ab", "ab", "aa", "}", "}", "ba", "  a", "  a", "  ", "a b"];
class Wrong extends Error {}

/** Numbers from 0 to 1, always the same for a seed. */
const randoms = (seed) => () => {
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};

// --- the marks -------------------------------------------------------------------------------
let born = 0;
const marked = (text) => [...text].map((ch) => ({ ch, id: ++born }));
const ids = (chars) => chars.map(({ id }) => id);
const letters = (chars) => ids(chars.filter(({ ch }) => ch.trim()));
/** Every character after a change: the one it was, or a new one. */
function markedAfter(chars, { changes, newDoc }) {
  const text = newDoc.toString(), out = [];
  let at = 0;
  changes.iterChangedRanges((fromA, toA, fromB, toB) => {
    out.push(...chars.slice(at, fromA), ...marked(text.slice(fromB, toB)));
    at = toA;
  }, true);
  return [...out, ...chars.slice(at)];
}
/** Whether no line was joined or parted. */
function insideLines({ changes, startState }) {
  let inside = true;
  changes.iterChanges((from, to, _from, _to, words) => { inside &&= words.lines === 1 && !startState.sliceDoc(from, to).includes("\n"); });
  return inside;
}

// --- what must be true -----------------------------------------------------------------------
const linesWith = (words, lines) => lines.flatMap((text, n) => text === words ? [n + 1] : []);
/** The line that a text alone tells: the same number, or the only one. */
function lineTold({ line, line_text }, lines) {
  const same = linesWith(line_text, lines);
  return same.includes(line) ? line : same.length === 1 ? same[0] : null;
}

/**
 * Why a comment is not where it must be after a change. `own` holds the marks of the letters of its line, `maybe` those written on a line that it shares with others.
 * The marks after `lost` were written since its line went away. With `past`, undo went back before the comment: its marks are of another time.
 */
function wrong({ was, own, maybe, written, lost = 0, past }, now, { chars, out, before, after, disk, went }) {
  const old = new Set(ids(chars)), here = now.on ? letters(out.slice(now.from, now.to)) : [];
  if (now.on && after[now.on - 1] !== now.text) return "its text is not the one of its line";
  if (!now.on && ![was.text, written].includes(now.text)) return "without a line, its text is not the one it had";
  const target = was.on && went ? went(was.on) : null, alone = was.text.trim() && linesWith(was.text, before).length === 1 && linesWith(was.text, after).length <= 1;
  if (target && alone && now.on !== target && (now.on || !disk)) return "its text is there once, and it is not on it";
  if (!past && here.length && here.every((id) => (was.on ? old.has(id) : id <= lost) && !own.has(id) && !maybe.has(id))) return "it is on a line that was there already";
  if (disk && was.on && now.on && ![was.text, written].includes(now.text)) return "another program changed its line, and it is still on it";
  return was.on && !target ? wrongLetters({ was, own, maybe, past }, now, { chars, out, old, here, disk }) : "";
}
/** The same for the letters of its line, when only they tell where it went. */
function wrongLetters({ was, own, maybe, past }, now, { chars, out, old, here, disk }) {
  const alive = new Set(ids(out)), dead = (n) => !!chars[n] && !alive.has(chars[n].id);
  const cut = dead(was.from - 1) && dead(was.from) || dead(was.to) && dead(was.to - 1), left = [...own].some((id) => alive.has(id));
  if (cut) return !past && here.length && !here.some((id) => !old.has(id) || own.has(id)) ? "its line is cut away, and it has one" : "";
  if (!left || disk) return "";
  if (!now.on) return "it lost its line, which has letters of its own";
  return here.some((id) => own.has(id) || maybe.has(id)) ? "" : "it is on a line without its letters";
}

// --- the file and its comments ---------------------------------------------------------------
class Page {
  constructor(seed) {
    Object.assign(this, { next: randoms(seed), homes: new Map(), comments: new Map(), done: [], undone: [], time: 1000 });
    this.hurry = this.chance(0.5);
    const text = this.some(1 + this.int(9)), doc = this.chance(0.1) ? text.replaceAll("\n", "\r\n") : text;
    this.state = EditorState.create({ doc, extensions: [history(), remember(this.homes)] });
    this.chars = marked(`${this.state.doc}`);
    this.trace = [`seed ${seed}`, JSON.stringify(text)];
  }

  int(n) { return Math.floor(this.next() * n); }
  chance(p) { return this.next() < p; }
  pick(list) { return list[this.int(list.length)]; }
  some(n) { return Array.from({ length: n }, () => this.pick(WORDS)).join("\n"); }
  get lines() { return `${this.state.doc}`.split("\n"); }
  /** The comments that have a line. */
  get placed() { return [...this.comments].flatMap(([id, { was, written }]) => was.on ? [{ id, was, written }] : []); }
  /** A line, more often one with a comment. */
  near() { const { doc } = this.state, { placed } = this; return doc.line(placed.length && this.chance(0.7) ? this.pick(placed).was.on : 1 + this.int(doc.lines)); }
  spot() { const { from, to } = this.near(); return this.chance(0.3) ? from : this.chance(0.4) ? to : from + this.int(to - from + 1); }
  two() { return [this.spot(), this.spot()].sort((a, b) => a - b); }
  few(n) { const first = this.near(), { doc } = this.state; return [first, doc.line(Math.min(doc.lines, first.number + this.int(n)))]; }

  fail(reason, ...story) { this.trace.push(...story); throw new Wrong(reason); }
  seen(id) {
    const home = this.homes.get(id), { line, line_text: text } = home ?? this.comments.get(id).said;
    if (!home || home.cut) return { on: null, text, line };
    if (line > this.state.doc.lines) this.fail("its number is past the end");
    const { from, to } = this.state.doc.line(line);
    return { on: line, text, line, from, to };
  }
  snapshot() { return { chars: this.chars, comments: new Map([...this.comments].map(([id, comment]) => [id, { ...comment, home: this.homes.get(id) }])) }; }

  /** A change goes through the logic, and every comment is looked at. `went(n)` tells where line n went, `exact` is how all was when the history goes back there. */
  step(what, tr, { exact, disk = false, went } = {}) {
    const change = { exact, disk, went, before: this.lines, chars: this.chars, last: born, out: markedAfter(this.chars, tr), inside: insideLines(tr) };
    this.state = tr.state;
    moveHomes(this.homes, { startState: tr.startState, state: tr.state, changes: tr.changes, transactions: [tr] });
    change.after = this.lines;
    for (const [id, comment] of this.comments) {
      const reason = this.judge(id, comment, change), { was } = comment, now = this.seen(id);
      if (reason) this.fail(`${what}: ${reason}`, `comment ${id} was on ${was.on} ${JSON.stringify(was.text)} and is on ${now.on} ${JSON.stringify(now.text)}`);
      this.settle(id, comment, change);
    }
    this.chars = exact?.chars ?? change.out;
  }
  judge(id, comment, change) {
    const home = this.homes.get(id), then = change.exact?.comments.get(id), now = this.seen(id);
    if (change.exact && then?.home !== home) comment.past = true;
    if (!home) {  // no line had its text: only a text read again may have it
      if (change.disk) this.homes.set(id, homeOf({ side: "new", ...comment.said }, this.state.doc));
      return this.seen(id).on === (change.disk ? lineTold(comment.said, change.after) : null) ? "" : "known by its text alone, it is not where that tells";
    }
    if (then && then.home === home) return ["on", "text", "line"].every((key) => now[key] === then.was[key]) ? "" : "it is not as before the change";
    return wrong(comment, now, change);
  }
  /** After a change that was right: which letters are its own from now on, and which may be. */
  settle(id, comment, { exact, chars, last, out, inside }) {
    const { was, own } = comment, now = this.seen(id), old = new Set(ids(chars)), here = now.on ? letters(out.slice(now.from, now.to)) : [];
    const mine = here.filter((id) => own.has(id)), news = here.filter((id) => !old.has(id)), then = exact?.comments.get(id);
    if (here.some((id) => old.has(id) && !own.has(id))) comment.joined = true;  // what is written there from now on may be of either
    const shared = !inside || comment.joined;
    if (was.on && !now.on) comment.lost = last;
    comment.was = now;
    if (now.on && (!was.on || !mine.length && !shared)) Object.assign(comment, { own: new Set(here), maybe: new Set(), joined: false });
    else if (now.on) Object.assign(comment, { own: new Set([...mine, ...(shared ? [] : news)]), maybe: new Set([...comment.maybe, ...(shared ? news : [])]) });
    if (exact) for (const key of ["own", "maybe"]) comment[key] = new Set(out.flatMap(({ id }, n) => comment[key].has(id) ? [exact.chars[n].id] : []));  // what undo brings back has its old marks
    if (then?.home && then.home === this.homes.get(id)) for (const key of ["was", "own", "maybe", "lost"]) comment[key] = then[key];
  }

  edit(what, changes, userEvent, { disk = false, went } = {}) {
    const before = this.snapshot(), depth = undoDepth(this.state);
    this.time += this.hurry && !disk && this.chance(0.6) ? 50 : 1000;
    const tr = this.state.update({ changes, ...(userEvent ? { userEvent } : {}), annotations: [Transaction.time.of(this.time), ...(disk ? [external.of(true)] : [])] });
    if (tr.changes.empty) return;
    this.trace.push(`${what} ${JSON.stringify(tr.changes)} -> ${JSON.stringify(`${tr.newDoc}`)}`);
    this.step(what, tr, { disk, went });
    if (undoDepth(this.state) > depth || !this.done.length) this.done.push(before);  // or else the history joined it to the change before
    this.undone.length = 0;
  }
  /** Undo and redo: `from` holds how all was before each change that they take back, `to` how it is before they do. */
  back(what, command, from, to, across) {
    const before = this.snapshot(), depth = across(this.state);
    let tr = null;
    if (!command({ state: this.state, dispatch: (done) => { tr = done; } })) return;
    const exact = from.pop();
    if (across(tr.state) > depth) to.push(before);  // a change that came to nothing is not kept
    if (tr.changes.empty) { this.state = tr.state; return; }
    this.trace.push(`${what} -> ${JSON.stringify(`${tr.newDoc}`)}`);
    this.step(what, tr, { exact });
  }

  comment(id, said, home, written) {
    this.homes.set(id, home);
    this.comments.set(id, { said, written, own: new Set(), maybe: new Set() });
    const comment = this.comments.get(id), was = comment.was = this.seen(id);
    if (was.on) comment.own = new Set(letters(this.chars.slice(was.from, was.to)));
    this.trace.push(`comment ${id} is written on ${was.on} ${JSON.stringify(was.text)}`);
    return was;
  }
}

// --- what a person does ----------------------------------------------------------------------
const typed = (page) => page.edit("a key", { from: page.spot(), insert: page.pick(["a", "b", "}", " "]) }, "input.type");
const enter = (page) => page.edit("Enter", { from: page.spot(), insert: "\n" }, "input");
function enterIndented(page) {
  const at = page.spot(), { from, text } = page.state.doc.lineAt(at), blanks = (words) => /^\s*/.exec(words)[0];
  page.edit("Enter", { from: text.slice(0, at - from).trim() ? at : from, to: at + blanks(text.slice(at - from)).length, insert: `\n${blanks(text)}` }, "input");
}
function backspace(page) { const at = page.spot(); if (at) page.edit("Backspace", { from: at - 1, to: at }, "delete.backward"); }
function forward(page) { const at = page.spot(); if (at < page.state.doc.length) page.edit("Delete", { from: at, to: at + 1 }, "delete.forward"); }
/** Whole lines with one of their breaks: the one above if there is one, as the editor does. */
const withBreak = (page, first, last) => first.from ? { from: first.from - 1, to: last.to } : { from: 0, to: Math.min(page.state.doc.length, last.to + 1) };
const cutLines = (page) => page.edit("the lines are cut", withBreak(page, ...page.few(page.chance(0.7) ? 1 : 4)), "delete.line");
function cutBelow(page) { const [first, last] = page.few(3); page.edit("the lines are selected and cut", { from: first.from, to: Math.min(page.state.doc.length, last.to + 1) }, "delete.cut"); }
function erase(page) { const [from, to] = page.two(); page.edit("a selection is cut", { from, to }, "delete.selection"); }
function paste(page) { const [from, to] = page.chance(0.5) ? page.two() : Array(2).fill(page.spot()); page.edit("a paste", { from, to, insert: page.some(1 + page.int(4)) }, "input.paste"); }
/** Some lines are pasted again: a few are gone, one may be new. */
function pasteOver(page) {
  const [first, last] = page.few(5), { doc } = page.state, top = first.number;
  const kept = doc.sliceString(first.from, last.to).split("\n").map((text, n) => ({ text, was: top + n })).filter(() => page.chance(0.8));
  if (page.chance(0.5)) kept.splice(page.int(kept.length + 1), 0, { text: page.pick(WORDS), was: 0 });
  const went = (n) => {
    if (n < top) return n;
    if (n > last.number) return n - last.number - 1 + top + Math.max(kept.length, 1);
    const at = kept.findIndex(({ was }) => was === n);
    return at < 0 ? null : top + at;
  };
  page.edit("a paste over whole lines", { from: first.from, to: last.to, insert: kept.map(({ text }) => text).join("\n") }, "input.paste", { went });
}
function pasteSame(page) { const [{ from }, { to }] = page.few(5); page.edit("the same text over itself", { from, to, insert: page.state.sliceDoc(from, to) }, "input.paste"); }
function replaceAll(page) {
  const { doc } = page.state, text = page.pick([() => `${doc}`, () => `${page.pick(WORDS)}\n${doc}`, () => page.some(1 + page.int(9)), () => ""])();
  page.edit("all is replaced", { from: 0, to: doc.length, insert: text });
}
function copyLine(page) { const { from, to, text } = page.near(); page.edit("a line is copied", page.chance(0.5) ? { from, insert: `${text}\n` } : { from: to, insert: `\n${text}` }, "input.copyline"); }
function moveLines(page) {
  const [first, last] = page.few(3), down = page.chance(0.5), { doc } = page.state;
  if (down ? last.to === doc.length : !first.from) return;
  const other = doc.lineAt(down ? last.to + 1 : first.from - 1), step = down ? 1 : -1;
  const went = (n) => n >= first.number && n <= last.number ? n + step : n === other.number ? (down ? first.number : last.number) : n;
  const changes = down ? [{ from: last.to, to: other.to }, { from: first.from, insert: `${other.text}\n` }] : [{ from: other.from, to: first.from }, { from: last.to, insert: `\n${other.text}` }];
  page.edit("the lines are moved", changes, "move.line", { went });
}
function dropLines(page) {
  const [first, last] = page.few(3), { doc } = page.state, to = last.to + 1, { from: at, number: top } = doc.line(1 + page.int(doc.lines));
  if (last.to === doc.length || at >= first.from && at <= to) return;
  const count = last.number - first.number + 1, down = top > last.number;
  const went = (n) => {
    if (n >= first.number && n <= last.number) return n - first.number + top - (down ? count : 0);
    if (down) return n > last.number && n < top ? n - count : n;
    return n >= top && n < first.number ? n + count : n;
  };
  page.edit("the lines are dropped somewhere else", [{ from: first.from, to }, { from: at, insert: doc.sliceString(first.from, to) }], "move.drop", { went });
}
function manyChanges(page) {
  const places = Array.from({ length: 2 * (2 + page.int(2)) }, () => page.int(page.state.doc.length + 1)).sort((a, b) => a - b), changes = [];
  for (let i = 0; i < places.length; i += 2) if (!i || places[i] > places[i - 1]) changes.push({ from: places[i], to: page.chance(0.4) ? places[i] : places[i + 1], insert: page.chance(0.4) ? "" : page.some(1 + page.int(2)) });
  page.edit("several changes", changes, "input");
}
const lineAbove = (page) => page.edit("a line above", { from: 0, insert: "z\n" }, "input.paste");

/** The ways to cut a line away. */
const CUTS = [
  (page, { from, to }) => page.edit("its line is cut", { from: from - 1, to }, "delete.line"),
  (page, { from, to }) => page.edit("its line is selected and cut", { from, to: to + 1 }, "delete.cut"),
  (page, { from, to }) => { page.edit("its letters", { from, to }, "delete.selection"); page.edit("Backspace", { from: from - 1, to: from }, "delete.backward"); },
  (page, { from, length }) => { for (let n = length + 1; n; n--) page.edit("Delete", { from: from - 1, to: from }, "delete.forward"); },
];
/** Its line is cut in one of those ways, something is typed far from there, and it is written again. */
function cutAndWriteAgain(page) {
  const able = page.placed.filter(({ was: { on, text }, written }) => text.trim() && text !== "z" && text === written && on > 1 && on < page.state.doc.lines);
  if (!able.length) return;
  const { id, was: { on, text } } = page.pick(able), above = page.state.doc.line(on - 1).text.trim();
  page.pick(above ? CUTS : CUTS.slice(0, 3))(page, page.state.doc.line(on));
  if (page.seen(id).on) page.fail("cut away, it has a line", `comment ${id} is on ${page.seen(id).on}`);
  const count = page.int(3), back = on + count;
  for (let n = 0; n < count; n++) lineAbove(page);
  const [at, words] = page.chance(0.5) ? [page.state.doc.line(back - 1).to, `\n${text}`] : [page.state.doc.line(back).from, `${text}\n`];
  if (page.chance(0.5)) page.edit("it is pasted again", { from: at, insert: words }, "input.paste");
  else [...words].forEach((key, n) => page.edit("it is typed again", { from: at + n, insert: key }, "input.type"));
  if (page.seen(id).on !== back) page.fail("it is not on the line that came back", `comment ${id} is on ${page.seen(id).on}, not on ${back}`);
}
/** A piece is cut and put back, with more lines above: each comment is on the right one of the equal lines. */
function cutAndPutBack(page) {
  const [first, last] = page.few(5), { from, to } = withBreak(page, first, last), text = page.state.sliceDoc(from, to), count = page.int(3);
  const inside = page.placed.filter(({ was: { on, text } }) => on >= first.number && on <= last.number && text.trim());
  page.edit("a piece is cut", { from, to }, "delete.cut");
  if (!from && count || inside.some(({ id }) => page.seen(id).on)) return;
  for (let n = 0; n < count; n++) lineAbove(page);
  page.edit("the piece is put back", { from: from + 2 * count, insert: text }, "input.paste");
  for (const { id, was } of inside) if (page.seen(id).on !== was.on + count) page.fail("the piece is back, and it is not where it was", `comment ${id} was on ${was.on} and is on ${page.seen(id).on}`);
}
/** Another program writes the file: each line stays, changes, goes away, or has a new one above. */
function writtenByAnother(page) {
  const [changed, gone, added] = page.pick([[0.15, 0, 0], [0, 0.15, 0], [0, 0, 0.15], [0.05, 0.05, 0.05], [1, 0, 0]]), places = [], text = page.chance(0.3) ? ["z", "z"] : [];
  for (const words of page.lines) {
    if (page.chance(added)) text.push(page.pick(WORDS));
    if (page.chance(gone)) { places.push(null); continue; }
    const other = page.chance(changed) ? page.pick(WORDS) : words;
    text.push(other);
    places.push(other === words ? text.length : null);
  }
  page.edit("the file is read again", changesBetween(`${page.state.doc}`, text.join("\n")), null, { disk: true, went: (n) => places[n - 1] });
}
function undoSome(page) { for (let n = 1 + page.int(4); n; n--) page.back("undo", undo, page.done, page.undone, redoDepth); }
function redoSome(page) { for (let n = 1 + page.int(4); n; n--) page.back("redo", redo, page.undone, page.done, undoDepth); }
/** The button beside a line: the comment being written goes there. */
function write(page) { const line = page.near(); page.comment(DRAFT, {}, homeOn(line), line.text); }
/** The server gives it a number. It goes on from there, also without its line. */
function add(page) {
  if (!page.comments.has(DRAFT) || page.comments.size > 5) return;
  const id = ++born, rename = (map) => { if (map.has(DRAFT)) { map.set(id, map.get(DRAFT)); map.delete(DRAFT); } };
  [page.homes, page.comments, ...[...page.done, ...page.undone].map(({ comments }) => comments)].forEach(rename);
  page.trace.push(`it is added as ${id}`);
}
/** From the server or from the browser: only its text tells where it is. */
function arrive(page) {
  if (page.comments.size > 5) return;
  const { lines } = page, said = { line: 1 + page.int(12), line_text: page.pick(page.chance(0.8) ? lines : WORDS) }, want = lineTold(said, lines);
  if (page.comment(++born, said, homeOf({ side: "new", ...said }, page.state.doc), said.line_text).on !== want) page.fail("it comes, and it is not where its text tells", `it must be on ${want}`);
}

/** How often each is done. */
const ACTIONS = [
  [10, typed], [6, enter], [4, enterIndented], [8, backspace], [6, forward], [8, cutLines], [6, cutBelow], [6, erase], [6, paste], [8, pasteOver], [2, pasteSame], [2, replaceAll], [2, copyLine],
  [6, moveLines], [2, dropLines], [4, manyChanges], [8, cutAndWriteAgain], [6, cutAndPutBack], [8, writtenByAnother], [16, undoSome], [10, redoSome], [2, write], [2, add], [1, arrive],
].flatMap(([times, action]) => Array(times).fill(action));

const stories = new Map();  // the shortest one for each reason
for (let seed = 1; seed <= SEQUENCES; seed++) {
  const page = new Page(seed);
  try {
    write(page);
    if (page.chance(0.5)) { add(page); write(page); }
    for (let n = 4 + page.int(20); n; n--) page.pick(ACTIONS)(page);
  } catch (error) {
    if (!(error instanceof Wrong)) throw error;
    const story = page.trace.join("\n"), other = stories.get(error.message);
    if (!other || story.length < other.length) stories.set(error.message, story);
  }
}
console.log(JSON.stringify([...stories]));
