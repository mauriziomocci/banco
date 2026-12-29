import { type Project, type WorkComment, type WorkItem, api } from "./api";
import { t } from "./i18n";

/** An item by hand that begins: the text its agent receives, which can be read before it goes. `spec` when Spec Kit writes a specification from it. */
export type Job = { item: WorkItem; text: string; spec: boolean };

const MAX_COMMENTS = 12000;
/** The last comments that fit whole, each quoted as a block of code: its text is never part of the request. */
function quoted(comments: WorkComment[]): string {
  const blocks = comments.map(({ body }) => {
    const fence = "`".repeat(Math.max(3, ...(body.match(/`+/g) ?? []).map((run) => run.length + 1)));
    return `${fence}\n${body}\n${fence}`;
  });
  let room = MAX_COMMENTS;
  const kept = blocks.reverse().filter((block) => (room -= block.length) >= 0).reverse();
  const older = comments.length - kept.length;
  return [t("What people wrote about this item, the last comment at the end:"), older && t("Older comments left out: {0}.", older), ...kept].filter(Boolean).join("\n\n");
}

/** The item as a request: what it says, what people wrote about it and, unless it becomes a specification, how it ends. */
export async function requestOf(project: Project, item: WorkItem, spec: boolean): Promise<string> {
  const comments = await api<WorkComment[]>(`projects/${project.id}/backlog/${item.id}/comments/`);
  return [item.title, item.description, comments.length && quoted(comments),
    !spec && t("When it is done, run with record_command the tests that prove it, then call finish_item: the item goes to “To review”.")].filter(Boolean).join("\n\n");
}

/** From now on the item is in progress, in the hands of this conversation. */
export const handOver = (item: WorkItem, project: Project, task: number) => api(`projects/${project.id}/backlog/${item.id}/`, "PATCH", { task, state: "doing" });

/** Tie a new conversation to its item. A specification starts here: nobody has written its first message. */
export async function begin(project: Project, { item, spec }: Job, task: number, text: string): Promise<void> {
  await handOver(item, project, task);
  if (!spec) return;
  await api(`tasks/${task}/`, "PATCH", { title: item.title });
  await api(`tasks/${task}/spec/`, "POST", { step: "specify", text });
}
