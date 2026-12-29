/** What the page shows: so many lines of one file, and so many in all. The server gives one more of each when there is one. */
export const IN_A_FILE = 50, IN_ALL = 300;

/** The lines to show, and what is left out: in which files, and whether anywhere. */
export function firstOf<Found extends { path: string }>(hits: Found[]) {
  const counts = new Map<string, number>(), cut = new Set<string>();
  const shown = hits.filter(({ path }) => {
    const count = (counts.get(path) ?? 0) + 1;
    counts.set(path, count);
    if (count > IN_A_FILE) cut.add(path);
    return count <= IN_A_FILE;
  }).slice(0, IN_ALL);
  return { shown, cut, more: shown.length < hits.length };
}
