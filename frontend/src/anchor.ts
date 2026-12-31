import { invertedEffects } from "@codemirror/commands";
import { Annotation, type ChangeDesc, type Line, MapMode, StateEffect, type Text } from "@codemirror/state";
import type { ViewUpdate } from "@codemirror/view";
import type { Comment } from "./api";

/**
 * The line of a comment. While it has one, `from` and `to` hold the letters that are its own: a line joined to it brings others.
 * Without it they hold the gap that it left, from a line break to a line break, and `cut` what went away there, above it and below it.
 * `written` is the text it was written for, which is told when the line goes away one letter at a time.
 */
export type Home = Pick<Comment, "line" | "line_text"> & { written: string; from: number; to: number; cut: [above: string, below: string] | null };
/** Every comment by its number. Null is for the ones that no line has. */
type Homes = Map<number, Home | null>;
type Update = Pick<ViewUpdate, "changes" | "startState" | "state" | "transactions">;

/** The comment being written, among the ones already added: those have a number from the server. */
export const DRAFT = 0;
/** A text read again from the disk: nobody typed it here. */
export const external = Annotation.define<boolean>();
const isExternal = ({ transactions }: Update) => transactions.some((item) => item.annotation(external));

export const homeOn = ({ number, text, from, to }: Line, written = text): Home => ({ line: number, line_text: text, written, from, to, cut: null });

/** Where a comment is when only its text tells: the same number, or the only line of the file. With more than one nothing tells which. */
export function homeOf({ side, line, line_text }: Pick<Comment, "side" | "line" | "line_text">, doc: Text): Home | null {
  const same: Line[] = [];
  if (side === "new") for (let n = 1; n <= doc.lines; n++) if (doc.line(n).text === line_text) same.push(doc.line(n));
  const found = same.find(({ number }) => number === line) ?? (same.length === 1 ? same[0] : null);
  return found && homeOn(found);
}

// The first line has a break above it and the last one a break below, as the others: they stay at -1 and one after the end.
const mapped = (changes: ChangeDesc, place: number, side: number) => place < 0 ? -1 : place > changes.length ? changes.newLength + 1 : changes.mapPos(place, side);
const piece = (doc: Text, from: number, to: number) => from === to ? "" : `${from < 0 ? "\n" : ""}${doc.sliceString(from, to)}${to > doc.length ? "\n" : ""}`;
const numberAt = (doc: Text, place: number) => place < 0 ? 0 : doc.lineAt(place).number;
const breaks = (text: string) => text.split("\n").length - 1;
const isBreak = (doc: Text, place: number) => piece(doc, place, place + 1) === "\n";

const countOf = (lines: string[]) => { const times = new Map<string, number>(); for (const line of lines) times.set(line, (times.get(line) ?? 0) + 1); return times; };

/** Where line `n` of some lines is in some others, or -1. Equal lines are told apart by the nearest line above that both have `once`, or else by the top: it is as many of them after it. */
function fromAbove(old: string[], now: string[], n: number, once: (line: string) => boolean): { at: number; sure: boolean } {
  let above = n;
  while (above >= 0 && !once(old[above])) above--;
  let at = above < 0 ? -1 : now.indexOf(old[above]);
  for (let k = above + 1; k <= n; k++) if (old[k] === old[n] && (at = now.indexOf(old[n], at + 1)) < 0) break;
  return { at, sure: above >= 0 };
}

/** The same from above and from below, which must agree: a line written again among its equals may be any of them. */
function lineAfter(old: string[], now: string[], n: number): number {
  if (!now.includes(old[n])) return -1;
  const before = countOf(old), after = countOf(now), once = (line: string) => before.get(line) === 1 && after.get(line) === 1;
  const down = fromAbove(old, now, n, once), up = fromAbove(old.toReversed(), now.toReversed(), old.length - 1 - n, once), at = up.at < 0 ? -1 : now.length - 1 - up.at;
  return down.sure && !up.sure || down.at === at ? down.at : up.sure && !down.sure ? at : -1;
}

/** Line `n` of a text that was here, in the piece of the page that is here now. Only whole lines count, between two breaks. */
function lineIn(was: string, n: number, doc: Text, from: number, to: number): Line | null {
  const [old, now] = [was, piece(doc, from, to)].map((text) => text.split("\n").slice(1, -1)), at = lineAfter(old, now, n - 1);
  return at < 0 ? null : doc.line(numberAt(doc, from) + at + 1);
}

/** Whether a line is cut away: a break goes with the letter beside it, or an empty line joins the empty one above. */
function isCut({ from, to }: Line, changes: ChangeDesc): boolean {
  const gone = (place: number, what: MapMode) => changes.mapPos(place, 1, what) === null, { TrackDel, TrackBefore } = MapMode;
  return gone(from, TrackDel) || gone(to, TrackDel) || from === to && gone(from, TrackBefore) && !gone(from - 1, TrackBefore);
}

/** The first of its own letters that is still there, spaces apart. */
function letterOf({ from, to }: Home, own: Line, changes: ChangeDesc): number | null {
  while (from < to && (!own.text[from - own.from].trim() || changes.mapPos(from, 1, MapMode.TrackAfter) === null)) from++;
  return from < to ? changes.mapPos(from, 1) : null;
}

/** The line at a place, with what is its own there: the blanks beside it too, that nobody else wants. Without a letter of its own, one that has others is their line. */
function lineAt(place: number, { from, to, written }: Home, changes: ChangeDesc, doc: Text): Home | null {
  const line = doc.lineAt(place), start = Math.max(changes.mapPos(from, -1), line.from), end = Math.min(changes.mapPos(to, 1), line.to);
  const letters = (from: number, to: number) => doc.sliceString(from, to).trim();
  if (!letters(start, end) && line.text.trim()) return null;
  return { ...homeOn(line, written), from: letters(line.from, start) ? start : line.from, to: letters(end, line.to) ? end : line.to };
}

/** The gap after a change. What goes away beside it is part of it from now on. A break stays at both its ends: written again there, everything is as it was. */
function gapAfter({ from, to, cut, ...home }: Home, changes: ChangeDesc, old: Text, doc: Text, side: number): Home {
  const back = changes.invertedDesc;
  let start = mapped(changes, from, side), end = Math.max(mapped(changes, to, -side), start);
  let above = piece(old, mapped(back, start, -1), from) + cut![0], below = cut![1] + piece(old, to, mapped(back, end, 1));
  const opened = start < end && isBreak(doc, start) && above[0] === "\n", closed = start < end && isBreak(doc, end - 1) && below.endsWith("\n");
  if (!opened && isBreak(doc, start - 1)) { start--; above = `\n${above}`; }
  if (!closed && isBreak(doc, end)) { end++; below = `${below}\n`; }
  return { ...home, line: numberAt(doc, start) + breaks(above), from: start, to: end, cut: [above, below] };
}

/** Moved with the keys or the mouse, it is cut here and written there by the same change: the first piece cut is the first one written, and so on. */
function movedTo(own: Line, changes: ChangeDesc, old: Text, doc: Text): Line | null {
  const cuts: [number, number][] = [], written: [number, number][] = [];
  changes.iterChangedRanges((fromA, toA, fromB, toB) => {
    if (fromA < toA) cuts.push([fromA - 1, toA + 1]);
    if (fromB < toB) written.push([fromB - 1, toB + 1]);
  }, true);
  const n = cuts.findIndex(([from, to]) => from < own.from && own.to < to);
  return written[n] ? lineIn(piece(old, ...cuts[n]), own.number - numberAt(old, cuts[n][0]), doc, ...written[n]) : null;
}

/** The line that a comment still has after a change, and the text to tell if it has none. */
function kept(home: Home, own: Line, { changes, state: { doc } }: Update): { line: Home | null; letter: boolean; line_text: string } {
  if (isCut(own, changes)) return { line: null, letter: false, line_text: own.text.trim() ? own.text : home.written };
  const letter = letterOf(home, own, changes), line = lineAt(letter ?? changes.mapPos(home.from, -1), home, changes, doc);
  return { line, letter: letter !== null, line_text: line && own.text.trim() ? own.text : home.written };
}

/** A comment follows its line. Cut away, or changed by another program, the line leaves a gap, where the same text may be written again. */
export function follow(home: Home, update: Update): Home {
  const { changes, startState: { doc: old }, state: { doc } } = update, moves = update.transactions.some((item) => item.isUserEvent("move"));
  const side = moves ? 1 : -1;  // what a move writes beside a place was in the file already: it is not in it
  const own = home.cut ? null : old.line(home.line), after = own && kept(home, own, update);
  const line = after?.line && !(isExternal(update) && after.line.line_text !== home.line_text) ? after.line : null;
  if (line && after?.letter) return line;
  const gap: Home = own ? { ...home, line_text: after!.line_text, from: home.from - +(home.from === own.from), to: home.to + +(home.to === own.to), cut: ["\n", "\n"] } : home;
  const lost = gapAfter(gap, changes, old, doc, side), [above, below] = lost.cut!;
  const found = lineIn(above + lost.line_text + below, breaks(above), doc, lost.from, lost.to) ?? (own && !line && moves ? movedTo(own, changes, old, doc) : null);
  return found && changes.invertedDesc.touchesRange(found.from, found.to) ? homeOn(found, home.written) : line ?? lost;
}

/** Undo gives back the places with the text: only the history knows which one of two equal lines came back. */
const homesBefore = StateEffect.define<Map<Home, Home>>();
export const remember = (homes: Homes) => invertedEffects.of(({ docChanged }) => docChanged ? [homesBefore.of(new Map([...homes.values()].flatMap((home) => home ? [[home, { ...home }]] : [])))] : []);
export function moveHomes(homes: Homes, update: Update) {
  // Changes made in a hurry are undone together: the last one here is the first that was made.
  const before = update.transactions.flatMap(({ effects }) => effects).filter((effect) => effect.is(homesBefore)).at(-1)?.value as Map<Home, Home> | undefined;
  homes.forEach((home) => { if (home) Object.assign(home, before?.get(home) ?? follow(home, update)); });
}
