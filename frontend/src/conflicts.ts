/** The marks git leaves in a file, read again from the text at every change: undo brings a conflict back by itself. */

/** A version: the line of its mark, and its last line. Lines start from 1. */
export type Side = { name: string; from: number; to: number };
export type Conflict = { from: number; to: number; ours: Side; base: Side | null; theirs: Side };
export type Choice = "ours" | "theirs" | "both";

const OPEN = /^(<{7,})(?: (.*))?$/;

/** The conflict whose first mark is on this line. A block with two separators can be read in two ways: guessing would cut the code in the wrong place. */
function readOne(lines: string[], start: number): Conflict | null {
  const [, mark, name = ""] = OPEN.exec(lines[start])!;
  const is = (sign: string, line: string) => line === sign.repeat(mark.length) || line.startsWith(`${sign.repeat(mark.length)} `);
  const found: Record<string, number[]> = { "|": [], "=": [] };
  for (let n = start + 1; n < lines.length; n++) {
    if (is("<", lines[n])) return null;
    if (is("|", lines[n])) found["|"].push(n);
    if (lines[n] === "=".repeat(mark.length)) found["="].push(n);
    if (!is(">", lines[n])) continue;
    const [middle] = found["="], [common] = found["|"];
    if (found["="].length !== 1 || found["|"].length > 1 || common > middle) return null;
    const side = (title: string, from: number, to: number): Side => ({ name: title, from: from + 1, to });
    return {
      from: start + 1, to: n + 1, ours: side(name, start, common ?? middle),
      base: common === undefined ? null : side(lines[common].slice(mark.length + 1), common, middle),
      theirs: side(lines[n].slice(mark.length + 1), middle, n),
    };
  }
  return null;
}

export function readConflicts(lines: string[]): Conflict[] {
  const found: Conflict[] = [];
  for (let n = 0; n < lines.length; n++) {
    const one = OPEN.test(lines[n]) ? readOne(lines, n) : null;
    if (one) { found.push(one); n = one.to - 1; }
  }
  return found;
}

/** The lines that take the place of the conflict. */
export function chosen(lines: string[], conflict: Conflict, choice: Choice): string[] {
  const text = ({ from, to }: Side) => lines.slice(from, to);
  return [...choice === "theirs" ? [] : text(conflict.ours), ...choice === "ours" ? [] : text(conflict.theirs)];
}
