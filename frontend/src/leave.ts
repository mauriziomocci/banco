import { type Task, api } from "./api";

/** How many commits would be on no branch after leaving: git says it only in the terminal. Read now, because the terminal moves the folder without telling the page. */
export async function leftBehind(id: number): Promise<number> {
  const { branch, repository } = await api<Task>(`tasks/${id}/`);
  return branch.startsWith("HEAD ") ? repository!.ahead : 0;
}
