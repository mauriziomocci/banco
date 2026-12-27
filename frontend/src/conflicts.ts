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

type Changed = { kind: "hunk" | "add" | "del" | "ctx"; old: number | null; new: number | null; text: string };
/** The two versions, what is in the file now, and where it comes from: nowhere when somebody wrote it. */
export type Reread = { ours: string[]; theirs: string[]; name: string; now: string[]; came: Choice | "" };

/** The comparison from the first line to the last: the server leaves out what is far from a change. */
function whole(lines: Changed[], now: string[]): Changed[] {
  const all: Changed[] = [];
  let next = 1;
  const fill = (end: number) => { for (; next < end; next++) all.push({ kind: "ctx", old: null, new: next, text: now[next - 1] }); };
  for (const line of lines) {
    if (line.kind === "hunk") continue;
    if (line.new !== null) { fill(line.new); next++; }
    all.push(line);
  }
  fill(now.length + 1);
  return all;
}

/** Each conflict of a version of the file, next to what took its place. */
export function reread(lines: Changed[], now: string[]): Reread[] {
  const all = whole(lines, now), old = all.filter((line) => line.kind !== "add"), before = old.map((line) => line.text);
  return readConflicts(before).map((conflict) => {
    let first = all.indexOf(old[conflict.from - 1]), last = all.indexOf(old[conflict.to - 1]) + 1;
    while (all[last]?.kind === "add") last++;
    const kept = all.slice(first, last).filter((line) => line.kind !== "del").map((line) => line.text);
    // Among equal lines the comparison may keep the one inside and take away the one next to the conflict.
    while (kept.length && all[last]?.kind === "del" && all[last].text === kept.at(-1)) { kept.pop(); last++; }
    while (kept.length && all[first - 1]?.kind === "del" && all[first - 1].text === kept[0]) { kept.shift(); first--; }
    const same = (choice: Choice) => chosen(before, conflict, choice).join("\n") === kept.join("\n");
    return {
      ours: chosen(before, conflict, "ours"), theirs: chosen(before, conflict, "theirs"), name: conflict.theirs.name,
      now: kept, came: (["ours", "theirs", "both"] as const).find(same) ?? "",
    };
  });
}
