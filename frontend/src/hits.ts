/** The server stops here: at so many lines of one file, and at so many in all. */
export const IN_A_FILE = 50, IN_ALL = 300;

/** Whether the server may have more than it gave, and in which files. */
export function stoppedAt(hits: { path: string }[]): { any: boolean; files: Set<string> } {
  const counts = new Map<string, number>();
  hits.forEach(({ path }) => counts.set(path, (counts.get(path) ?? 0) + 1));
  const files = new Set([...counts].filter(([, count]) => count >= IN_A_FILE).map(([path]) => path));
  return { any: files.size > 0 || hits.length >= IN_ALL, files };
}
