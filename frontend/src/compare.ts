import { Change, type Chunk, diff, getChunks, getOriginalDoc } from "@codemirror/merge";
import { type EditorState, StateField } from "@codemirror/state";

/** How far the package looks before it gives up. A count, not a time: on a busy computer the same file must give the same answer. */
const LIMIT = { scanLimit: 500 };
/** Different lines that fit in one character each. */
const LETTERS = 0x10000;
/** Unchanged lines in one block that tell a comparison that gave up from a line that only changed place. */
const MANY = 20;

/** Every line as one character, the same for equal lines, and where each line starts. Nothing when they are too many. */
function rows(text: string, known: Map<string, number>) {
  const letters: string[] = [], starts = [0];
  for (const line of text.split("\n")) {
    const id = known.get(line) ?? known.size;
    if (id >= LETTERS) return null;
    known.set(line, id);
    letters.push(String.fromCharCode(id));
    starts.push(starts[starts.length - 1] + line.length + 1);
  }
  return { letters: letters.join(""), starts };
}

/** Where each letter is, or -1 when it is there more than once. */
function places(text: string) {
  const found = new Map<string, number>();
  for (let at = 0; at < text.length; at++) found.set(text[at], found.has(text[at]) ? -1 : at);
  return found;
}

/** The letters that are once in each text, the longest run of them in the same order: they did not change. */
function anchors(a: string, b: string): [number, number][] {
  const inB = places(b);
  const pairs = [...places(a)].map(([letter, at]): [number, number] => [at, inB.get(letter) ?? -1]).filter((pair) => !pair.includes(-1));
  // ends[n] is the pair that closes a run of n + 1 pairs as early as possible, before[i] the pair that comes before pair i in its run.
  const ends: number[] = [], before: number[] = [];
  pairs.forEach(([, other], i) => {
    let low = 0, high = ends.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (pairs[ends[middle]][1] < other) low = middle + 1; else high = middle;
    }
    before[i] = ends[low - 1];
    ends[low] = i;
  });
  const run: [number, number][] = [];
  for (let i = ends[ends.length - 1]; i !== undefined; i = before[i]) run.push(pairs[i]);
  return run.reverse();
}

/** What changed inside one piece of the two texts. */
const part = (a: string, b: string, { fromA, toA, fromB, toB }: Change) =>
  diff(a.slice(fromA, toA), b.slice(fromB, toB), LIMIT).map((change) => new Change(fromA + change.fromA, fromA + change.toA, fromB + change.fromB, fromB + change.toB));

/** What changed between one anchor and the next. The package alone gives up on a long text: between two anchors there is little to look at. */
function between(a: string, b: string): Change[] {
  let fromA = 0, fromB = 0;
  return [...anchors(a, b), [a.length, b.length]].flatMap(([toA, toB]) => {
    const changes = part(a, b, new Change(fromA, toA, fromB, toB));
    fromA = toA + 1;
    fromB = toB + 1;
    return changes;
  });
}

/** The lines that changed, as places in the two texts. */
function changedLines(a: string, b: string): Change[] | null {
  const known = new Map<string, number>(), before = rows(a, known), after = before && rows(b, known);
  if (!before || !after) return null;
  return between(before.letters, after.letters).map((change) => {
    const fromA = before.starts[change.fromA], fromB = after.starts[change.fromB];
    // The last line has no line break after it: lines added or removed there take the one before.
    const back = fromA > a.length || fromB > b.length ? 1 : 0;
    return new Change(fromA - back, before.starts[change.toA], fromB - back, after.starts[change.toB]);
  });
}

/** First the lines, then the characters inside the lines that changed. The package looks at characters alone, and gives up on a long file:
 *  one block from the first change to the last, that "Restore" takes back as a whole. */
function compare(a: string, b: string): Change[] {
  return (changedLines(a, b) ?? [new Change(0, a.length, 0, b.length)]).flatMap((lines) => part(a, b, lines));
}

export const PRECISION = { override: compare };

/** Whether a block also holds many lines that did not change. The shortest ones, a blank or a bracket, may stand between two changes. */
function holdsUnchanged(chunk: Chunk, state: EditorState): boolean {
  const lines = (text: string) => text.split("\n").filter((line) => line.trim().length > 1);
  const before = new Set(lines(getOriginalDoc(state).sliceString(chunk.fromA, chunk.endA)));
  let same = 0;
  return lines(state.sliceDoc(chunk.fromB, chunk.endB)).some((line) => before.has(line) && ++same >= MANY);
}

/** Whether the comparison gave up somewhere in the file. */
const gaveUp = (state: EditorState): boolean => (getChunks(state)?.chunks ?? []).some((chunk) => holdsUnchanged(chunk, state));

/** The same, kept by the editor: "Restore" would take back lines to keep. The text is read again only when the blocks change. */
export const unsafe = StateField.define<boolean>({
  create: gaveUp,
  update: (value, { startState, state }) => getChunks(startState)?.chunks === getChunks(state)?.chunks ? value : gaveUp(state),
});
