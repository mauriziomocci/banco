// What a window saves, when another one may have changed the same thing since it was opened.

/** Only the fields changed here: sending the others back would undo what was done elsewhere. */
export const changedFields = <T extends object>(opened: T, mine: T): Partial<T> =>
  Object.fromEntries(Object.entries(mine).filter(([key, value]) => value !== opened[key as keyof T])) as Partial<T>;
