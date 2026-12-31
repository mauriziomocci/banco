import { type LogRow, type Task, type TaskItem, api } from "./api";
import { t } from "./i18n";

/** What stays in sight is what the reader still has to act on. */
export type News = { text: string; stays: boolean };

/** How many copies, and pages of the history, are read to find the work: the server looks at every file of a copy it tells of. Past them Banco says only what git did. */
const COPIES = 20, PAGES = 5;

/** The task a branch was made for: its copy has the same name, whatever branch it is on now. The list tells neither, so the copies are read one at a time, the newest first.
 *  No single request answers: the folder has the branch that was merged, but knows neither which copy it was made for nor where that copy is now, and only the copy tells its last commit. */
async function taskOf(branch: string, tasks: TaskItem[]): Promise<Task | null> {
  const [kind, copy] = branch.split("/");
  if (kind !== "task" || !copy) return null;
  const copies = tasks.filter((item) => !item.in_place && item.state !== "missing").sort((a, b) => b.id - a.id);
  for (const { id } of copies.slice(0, COPIES)) {
    const task = await api<Task>(`tasks/${id}/`);
    if (task.worktree.split(/[\\/]/).pop() === copy) return task;
  }
  if (copies.length > COPIES) throw new Error();
  return null;
}

/** Whether the folder has a commit. Children come before their parents: past `floor`, which is under it, it is not there. */
async function has(folder: number, sha: string, floor: string) {
  for (let page = 0, skip = 0; page < PAGES; page += 1) {
    const rows = await api<LogRow[]>(`tasks/${folder}/log/?skip=${skip}`);
    for (const row of rows) {
      if (row.sha === sha) return true;
      if (row.sha === floor) return false;
    }
    if (!rows.length) return false;
    skip += rows.length;
  }
  throw new Error();
}

/** Where the last commit of the copy is, when the folder lacks it: the agent may have changed branch in there. */
async function leftOut(name: string, folder: number, tasks: TaskItem[]) {
  const task = await taskOf(name, tasks);
  if (!task) return "";
  const rows = await api<LogRow[]>(`tasks/${task.id}/log/`), { sha, refs } = rows[0];
  // The branch that was merged ends there: git has brought it.
  if (refs.includes(name)) return "";
  const floor = rows.some((row) => row.sha === task.base_commit) ? task.base_commit : "";
  if (await has(folder, sha, floor)) return "";
  return refs[0] && refs[0] !== "HEAD" ? refs[0] : sha.slice(0, 8);
}

/** What a merge did, in the words of the branch it went into. Git says yes also when nothing arrived: the work is looked for. */
export async function mergeNews(before: Task, after: Task, name: string, tasks: TaskItem[]): Promise<News> {
  let left: string;
  // The merge is made, whatever happens to the search: without an answer Banco says only what git did.
  try { left = await leftOut(name, after.id, tasks); } catch { return { text: t("The branch {0} is in {1}.", name, after.branch), stays: false }; }
  if (left) return { text: t("The last commit of the task is not in {0}. It is here: {1}.", after.branch, left), stays: true };
  const text = before.base_commit === after.base_commit ? t("Nothing to merge: {0} already has these commits.", after.branch) : t("Merged into {0}.", after.branch);
  return { text, stays: false };
}
