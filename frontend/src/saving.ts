// What a window saves, when another one may have changed the same thing since it was opened.

/** Only the fields changed here: sending the others back would undo what was done elsewhere. */
export const changedFields = <T extends object>(opened: T, mine: T): Partial<T> =>
  Object.fromEntries(Object.entries(mine).filter(([key, value]) => value !== opened[key as keyof T])) as Partial<T>;

/** An item of a list being edited: where it was in the list the window opened with, none if added here. */
export type Edited<T> = T & { was?: number };

/**
 * The list as it is now, with what was done here since it was read: added, changed, removed.
 * An item is known by the name it had then, and by its place among those of that name: names may repeat.
 */
export function withChanges<T extends { name: string }>(opened: T[], mine: Edited<T>[], now: T[]): T[] {
  const known = (list: T[]) => list.map((item, at) => JSON.stringify([item.name, list.slice(0, at).filter((other) => other.name === item.name).length]));
  const then = known(opened), today = known(now);
  const same = (one: T, two: T) => JSON.stringify(one) === JSON.stringify(two);
  const plain = ({ was: _, ...item }: Edited<T>) => item as unknown as T;
  const here = new Map(mine.filter((item) => item.was !== undefined).map((item) => [then[item.was!], plain(item)]));
  const kept = now.flatMap((item, at) => {
    const was = then.indexOf(today[at]);
    if (was < 0) return [item];  // added elsewhere
    const own = here.get(today[at]);
    if (!own) return [];  // removed here
    return [same(own, opened[was]) ? item : own];  // untouched here: as the other window left it
  });
  // Changed here and removed elsewhere in the meantime: the change is not lost.
  const back = [...here].filter(([name, own]) => !today.includes(name) && !same(own, opened[then.indexOf(name)])).map(([, own]) => own);
  return [...kept, ...back, ...mine.filter((item) => item.was === undefined).map(plain)];
}
