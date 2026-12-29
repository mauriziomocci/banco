import { Change, diff, presentableDiff } from "@codemirror/merge";

/** How far the package looks before it gives up. A count, not a time: on a busy computer the same file must give the same answer. */
const LIMIT = { scanLimit: 500 };
/** Milliseconds for the words that changed, in all the changes together: a new text must not stop the editor. The lines never wait for a time. */
const WORDS = 50;
/** Different lines that fit in one character each: from here on, a character is half of another, and the package can look for ever. */
const LETTERS = 0xd800;

/** A change found inside a piece, as places in the whole. */
const from = (a: number, b: number) => (change: Change) => new Change(a + change.fromA, a + change.toA, b + change.fromB, b + change.toB);

/** Every line as a number, the same for equal lines, and where each line starts. */
function rows(text: string, known: Map<string, number>) {
  const lines: number[] = [], starts = [0];
  for (const line of text.split("\n")) {
    const id = known.get(line) ?? known.size;
    known.set(line, id);
    lines.push(id);
    starts.push(starts[starts.length - 1] + line.length + 1);
  }
  return { lines, starts };
}

/** Where each line is, in order. */
function places(lines: number[]) {
  const found = new Map<number, number[]>();
  lines.forEach((line, at) => { const seen = found.get(line); if (seen) seen.push(at); else found.set(line, [at]); });
  return found;
}

/** Equal lines of the two texts: the ones that are once in each, or all of them, the first with the first and so on. */
function pairs(a: number[], b: number[], alone: boolean): [number, number][] {
  const inB = places(b), found: [number, number][] = [];
  for (const [line, at] of places(a)) {
    const other = inB.get(line);
    if (!other || (alone && at.length + other.length > 2)) continue;
    for (let n = 0; n < at.length && n < other.length; n++) found.push([at[n], other[n]]);
  }
  return found.sort(([one], [two]) => one - two);
}

/** The longest run of pairs in the same order in the two texts: those lines did not change. */
function inOrder(all: [number, number][]): [number, number][] {
  // ends[n] is the pair that closes a run of n + 1 pairs as early as possible, before[i] the pair that comes before pair i in its run.
  const ends: number[] = [], before: number[] = [];
  all.forEach(([, other], i) => {
    let low = 0, high = ends.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (all[ends[middle]][1] < other) low = middle + 1; else high = middle;
    }
    before[i] = ends[low - 1];
    ends[low] = i;
  });
  const run: [number, number][] = [];
  for (let i = ends[ends.length - 1]; i !== undefined; i = before[i]) run.push(all[i]);
  return run.reverse();
}

/** What the package finds, with every line as one character. On a long text it gives up without a word: it leaves in a change lines that are on both sides. */
function byPackage(a: number[], b: number[]): readonly Change[] {
  const letters = new Map<number, string>();
  const text = (lines: number[]) => lines.map((line) => {
    if (!letters.has(line)) letters.set(line, String.fromCharCode(letters.size));
    return letters.get(line);
  }).join("");
  const one = text(a), two = text(b);
  return letters.size > LETTERS ? [new Change(0, a.length, 0, b.length)] : diff(one, two, LIMIT);
}

/** The lines that changed, as positions in the two lists. A change never holds a line that is on both sides: where one is left, the text is split there. */
function changedLines(a: number[], b: number[]): Change[] {
  if (!a.length || !b.length) return a.length || b.length ? [new Change(0, a.length, 0, b.length)] : [];
  const alone = inOrder(pairs(a, b, true));
  if (alone.length) return between(a, b, alone);
  return byPackage(a, b).flatMap((change) => {
    const one = a.slice(change.fromA, change.toA), two = b.slice(change.fromB, change.toB), left = inOrder(pairs(one, two, false));
    return left.length ? between(one, two, left).map(from(change.fromA, change.fromB)) : [change];
  });
}

/** What changed between one line that stayed and the next. */
function between(a: number[], b: number[], stayed: [number, number][]): Change[] {
  let fromA = 0, fromB = 0;
  return [...stayed, [a.length, b.length]].flatMap(([toA, toB]) => {
    const changes = changedLines(a.slice(fromA, toA), b.slice(fromB, toB)).map(from(fromA, fromB));
    fromA = toA + 1;
    fromB = toB + 1;
    return changes;
  });
}

/** The words that changed inside a change of lines. When there is no time left the lines are marked whole, but for the line break that both end with, or start with at the end of the text. */
function changedWords(a: string, b: string, left: number): readonly Change[] {
  if (left > 0) return presentableDiff(a, b, { ...LIMIT, timeout: left });
  if (a === b) return [];
  const first = a.startsWith("\n") && b.startsWith("\n") ? 1 : 0, last = !first && a.endsWith("\n") && b.endsWith("\n") ? 1 : 0;
  return [new Change(first, a.length - last, first, b.length - last)];
}

/** First the lines, then the characters inside the lines that changed. The package looks at characters alone, and gives up on a long file:
 *  one block from the first change to the last, that "Restore" takes back as a whole. */
function compare(a: string, b: string): Change[] {
  const known = new Map<string, number>(), before = rows(a, known), after = rows(b, known);
  const lines = changedLines(before.lines, after.lines), end = Date.now() + WORDS;
  return lines.flatMap((change) => {
    // The last line has no line break after it: lines added or removed there take the one before.
    const back = before.starts[change.fromA] > a.length || after.starts[change.fromB] > b.length ? 1 : 0;
    const fromA = before.starts[change.fromA] - back, fromB = after.starts[change.fromB] - back;
    // The words are joined here, a change at a time: the package joins them all together, and on thousands of changes it stops the editor.
    return changedWords(a.slice(fromA, before.starts[change.toA]), b.slice(fromB, after.starts[change.toB]), end - Date.now()).map(from(fromA, fromB));
  });
}

export const BY_LINES = { override: compare };
