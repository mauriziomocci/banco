import type { Task } from "./api";

type Where = Pick<Task, "branch" | "repository">;

/** A commit was checked out by itself: what is committed here is on no branch. */
export const onNoBranch = ({ branch }: Pick<Task, "branch">) => branch.startsWith("HEAD ");

/** The commits that leaving would lose: `ahead` counts them only on no branch, elsewhere it counts what is to be sent. */
export const leftBehind = (task: Where) => onNoBranch(task) ? task.repository!.ahead : 0;

/** The name that git gives to no files at all, with its two kinds of hash. */
const NO_FILES = ["4b825dc642cb6eb9a060e54bf8d69288fbee4904", "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"];

/** A branch before its first commit: git does not list it, and has nothing of it to move, to put aside or to send. */
export const isUnborn = ({ base_commit }: Pick<Task, "base_commit">) => NO_FILES.includes(base_commit);
