import type { Task } from "./api";

type Where = Pick<Task, "branch" | "repository">;

/** A commit was checked out by itself: what is committed here is on no branch. */
export const onNoBranch = ({ branch }: Pick<Task, "branch">) => branch.startsWith("HEAD ");

/** The commits that leaving would lose: `ahead` counts them only on no branch, elsewhere it counts what is to be sent. */
export const leftBehind = (task: Where) => onNoBranch(task) ? task.repository!.ahead : 0;
