/** A piece of line inside a row: it goes through the row, comes down to its commit, or leaves it. */
export type Line = { from: number; to: number; part: "whole" | "top" | "bottom"; mine: boolean };
/** Where the commit of a row stands, and the lines of that row. `mine` is what the main branch of the drawing has. */
export type Cell = { lane: number; mine: boolean; lines: Line[] };
/** The commit a line is waiting for, further down. */
type Lane = { sha: string; mine: boolean };

/** The lines next to the history. Children come before their parents, and all the rows read so far are given: a line may start pages before it ends. `branch` is the one to follow, that one is on; without it the rows are of one branch only, and the first is its last commit. */
export function graphOf(rows: { sha: string; parents: string[]; refs: string[] }[], branch: string): Cell[] {
  // git says HEAD alone only when it is on no branch.
  const head = (branch ? rows.find((row) => row.refs.includes("HEAD")) ?? rows.find((row) => row.refs.includes(branch)) : rows[0])?.sha;
  let lanes: (Lane | null)[] = [], reached = false;
  return rows.map(({ sha, parents }) => {
    const before = lanes, after = [...lanes], waited = before.findIndex((lane) => lane?.sha === sha), moved = new Map<number, number>();
    // The first line is kept for the main branch until its last commit, that may be pages below. A line never takes the place of one that ends in the same row.
    const free = () => {
      let lane = reached ? 0 : 1;
      while (after[lane] || (before[lane] && lane !== waited)) lane++;
      return lane;
    };
    // Only its own row knows the last commit of the main branch: the lines that wait for it come there, and those above stay as they were.
    const lane = sha === head ? 0 : waited < 0 ? free() : waited, mine = sha === head || !!before[waited]?.mine;
    if (waited >= 0) after[waited] = null;
    if (sha === head) reached = true;
    const leaving = parents.map((parent, place): Line => {
      const other = after.findIndex((item) => item?.sha === parent), first = place === 0;
      // Two lines to the same commit become one, the leftmost: so a branch goes down straight along its first parents.
      const joins = other >= 0 && !(first && lane < other), to = joins ? other : first ? lane : free();
      if (other >= 0 && !joins) { moved.set(other, to); after[other] = null; }
      after[to] = { sha: parent, mine: mine || !!before[other]?.mine };
      return { from: lane, to, part: "bottom", mine };
    });
    const passing = before.flatMap((item, from): Line[] => !item ? [] : from === waited ? [{ from, to: lane, part: "top", mine: item.mine }] : [{ from, to: moved.get(from) ?? from, part: "whole", mine: item.mine }]);
    lanes = after;
    return { lane, mine, lines: [...passing, ...leaving] };
  });
}
