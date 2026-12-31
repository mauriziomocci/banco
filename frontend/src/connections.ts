/** Which connection a new piece of work starts from: the page proposes, whoever works decides. */
import type { Provider } from "./api";

/** The connection and the model chosen last, kept by the browser, with the default of that moment. */
export type Last = { provider: number; model: string; usual: number };
export const NONE: Last = { provider: 0, model: "", usual: 0 };

/** What can be told without calling the endpoint: the subscription needs the login, the Anthropic API a key. */
export const connected = (item: Provider, loggedIn?: boolean) =>
  item.kind === "subscription" ? loggedIn !== false : item.kind !== "anthropic" || item.has_key;

const able = (providers: Provider[]) => providers.filter((item) => item.connected !== false);
const usualOf = (providers: Provider[]) => providers.find((item) => item.is_default) ?? providers[0];

export const remembered = (providers: Provider[], provider: number, model: string): Last =>
  ({ provider, model, usual: usualOf(providers)?.id ?? 0 });

/** The one chosen last, unless another default was set since. One that is not connected only when no other is. */
export function startFrom(providers: Provider[], last: Last) {
  const ready = able(providers);
  const usual = usualOf(providers);
  const kept = ready.find((item) => item.id === last.provider && last.usual === usual?.id);
  const found = kept ?? ready.find((item) => item === usual) ?? ready[0] ?? usual;
  return { provider: found?.id, model: kept ? last.model : "" };
}

/** The one picked now, the author too, while it can answer. Else another than the author: the last one, or the first. */
export function reviewerFor(providers: Provider[], author: number, last: number, picked = 0) {
  const ready = able(providers);
  if (ready.some((item) => item.id === picked)) return picked;
  const others = ready.filter((item) => item.id !== author);
  const found = others.find((item) => item.id === last) ?? others[0];
  return found?.id ?? author;
}
