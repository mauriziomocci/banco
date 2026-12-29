import { Change, type Chunk, diff, getChunks, getOriginalDoc } from "@codemirror/merge";
import type { EditorState } from "@codemirror/state";

/** Milliseconds to look for the lines that changed. It happens again at every key inside a block, and a key must be on screen within 50:
 *  the package takes some 30 to draw the old lines of a large block again. */
const TIME = 10;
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

/** The lines that changed, as places in the two texts. */
function changedLines(a: string, b: string): Change[] | null {
  const known = new Map<string, number>(), before = rows(a, known), after = before && rows(b, known);
  if (!before || !after) return null;
  return diff(before.letters, after.letters, { timeout: TIME }).map((change) => {
    const fromA = before.starts[change.fromA], fromB = after.starts[change.fromB];
    // The last line has no line break after it: lines added or removed there take the one before.
    const back = fromA > a.length || fromB > b.length ? 1 : 0;
    return new Change(fromA - back, before.starts[change.toA], fromB - back, after.starts[change.toB]);
  });
}

/** First the lines, then the characters inside the lines that changed. The package looks at characters alone, and gives up on a long file:
 *  one block from the first change to the last, that "Restore" takes back as a whole. */
function compare(a: string, b: string): Change[] {
  return (changedLines(a, b) ?? [new Change(0, a.length, 0, b.length)]).flatMap(({ fromA, toA, fromB, toB }) =>
    diff(a.slice(fromA, toA), b.slice(fromB, toB), { scanLimit: 500 })
      .map((part) => new Change(fromA + part.fromA, fromA + part.toA, fromB + part.fromB, fromB + part.toB)));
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
export const gaveUp = (state: EditorState): boolean => (getChunks(state)?.chunks ?? []).some((chunk) => holdsUnchanged(chunk, state));
