import type { Repository, Task } from "./api";
import { t } from "./i18n";
import { isUnborn } from "./leave";

export type Gesture = "switch" | "rebase" | "revert" | "stash" | "push";
type Place = { task: Pick<Task, "branch" | "base_commit">; local: Pick<Repository["local"][number], "name" | "upstream">[] };

/** Whether a branch of the remote is the one that the current one is the copy of. */
export const isCopied = ({ task, local }: Place, name: string) => !!name && local.find((item) => item.name === task.branch)?.upstream === name;

/** Why something cannot be done on a branch, or nothing. One answer for every place that offers it: a menu, a double click, a button.
 * The server has the last word, because the terminal may have moved the branches since they were read. */
export function whyNot(gesture: Gesture, place: Place, name = ""): string {
  const { task, local } = place;
  if (gesture !== "switch") {
    if (!isUnborn(task)) return "";
    return gesture === "rebase" ? t("{0} has no commits to move yet.", task.branch) : t("{0} has no commits yet: make the first one.", task.branch);
  }
  if (isCopied(place, name)) return t("You are already here: {0} is its local copy.", task.branch);
  // From a branch of the remote one goes to its local copy. Another branch with that name is not the copy: see `switch` in the server.
  const copy = name.slice(name.indexOf("/") + 1), same = local.find((item) => item.name === copy);
  if (!same || same.upstream === name || local.some((item) => item.name === name)) return "";
  return same.upstream ? t("There is already a branch {0}, which follows {1}. To work on {2}, create a branch with another name: New branch from here.", copy, same.upstream, name)
    : t("There is already a branch {0}, which does not follow {1}. To work on {1}, create a branch with another name: New branch from here.", copy, name);
}
