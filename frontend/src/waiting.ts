/** Who waits for an answer: one rule for the number on the icon, the strip and the list. */
import type { TaskItem } from "./api";

/** A permission is answered from the list too, so it comes before a plan. The conversation on screen is not waiting unseen. */
export function waitingTasks(tasks: TaskItem[], open?: number | null) {
  const asked = (state: string) => tasks.filter((item) => item.state === state && !item.archived && item.id !== open);
  return [...asked("approval"), ...asked("plan")];
}
