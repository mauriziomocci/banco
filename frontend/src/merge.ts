import { type LogRow, type Task, type TaskItem, api } from "./api";
import { t } from "./i18n";

/** What stays in sight is what the reader still has to act on. */
export type News = { text: string; stays: boolean };

/** The task this branch was made for: its copy has the same name, whatever branch it is on now. The list does not tell it: tasks are read one at a time, the newest first. */
async function taskOf(branch: string, tasks: TaskItem[]): Promise<Task | null> {
  const [kind, copy] = branch.split("/");
  if (kind !== "task" || !copy) return null;
  for (const { id } of tasks.filter((item) => !item.in_place && item.state !== "missing").sort((a, b) => b.id - a.id)) {
    const task = await api<Task>(`tasks/${id}/`);
    if (task.worktree.split(/[\\/]/).pop() === copy) return task;
  }
  return null;
}

/** Whether the folder has a commit. Children come before their parents: past `floor`, which is under it, it is not there. */
async function has(folder: number, sha: string, floor: string) {
  for (let skip = 0; ;) {
    const rows = await api<LogRow[]>(`tasks/${folder}/log/?skip=${skip}`);
    for (const row of rows) {
      if (row.sha === sha) return true;
      if (row.sha === floor) return false;
    }
    if (!rows.length) return false;
    skip += rows.length;
  }
}

/** Where the last commit of the copy is, when the folder lacks it: the agent may have changed branch in there. */
async function leftOut(task: Task, folder: number) {
  const rows = await api<LogRow[]>(`tasks/${task.id}/log/`), { sha, refs: [branch] } = rows[0];
  const floor = rows.some((row) => row.sha === task.base_commit) ? task.base_commit : "";
  if (await has(folder, sha, floor)) return "";
  return branch && branch !== "HEAD" ? branch : sha.slice(0, 8);
}

/** What a merge did, in the words of the branch it went into. Git says yes also when nothing arrived: the work is looked for. */
export async function mergeNews(before: Task, after: Task, name: string, tasks: TaskItem[]): Promise<News> {
  const source = await taskOf(name, tasks), left = source && await leftOut(source, after.id);
  if (left) return { text: t("The last commit of the task is not in {0}. It is here: {1}.", after.branch, left), stays: true };
  const text = before.base_commit === after.base_commit ? t("Nothing to merge: {0} already has these commits.", after.branch) : t("Merged into {0}.", after.branch);
  return { text, stays: false };
}
