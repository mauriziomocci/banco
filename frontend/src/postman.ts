/** A request in the shape that Postman gives it in its files, so that a collection needs no other one. */

export type Pair = { key: string; value: string | null; disabled?: boolean };
export type Url = { protocol?: string; host?: string[]; port?: string; path?: string[]; query?: Pair[]; hash?: string; variable?: Pair[] };
export type Body = { mode: "raw" | "urlencoded"; raw?: string; urlencoded?: Pair[]; options?: { raw?: { language?: string } } };
export type PostmanRequest = { method: string; url: Url; header?: Pair[]; body?: Body };

/** Where the server that Banco starts for a Django project answers: `detect_run_configs` has the same port. */
const PROJECT_SERVER = "http://localhost:8000";
export const isOn = (pair: Pair) => !pair.disabled;

export function addressOf({ protocol, host, port, path, query = [], hash }: Url): string {
  const rows = query.filter(isOn).map(({ key, value }) => value === null ? key : `${key}=${value}`);
  return `${protocol === undefined ? "" : `${protocol}://`}${host?.join(".") ?? ""}${port ? `:${port}` : ""}${path ? `/${path.join("/")}` : ""}${rows.length ? `?${rows.join("&")}` : ""}${hash === undefined ? "" : `#${hash}`}`;
}

const ADDRESS = /^(?:([\w+.-]+):\/\/)?([^/?#]*)(?:\/([^?#]*))?(?:\?([^#]*))?(?:#(.*))?$/s;
const parameter = (text: string): Pair => {
  const at = text.indexOf("=");
  return at < 0 ? { key: text, value: null } : { key: text.slice(0, at), value: text.slice(at + 1) };
};

/** The rows that are off stay where they are, the others follow the address. */
const mergedQuery = (old: Pair[], found: Pair[]) => {
  const queue = [...found];
  return [...old.flatMap((pair) => isOn(pair) ? queue.splice(0, 1) : [pair]), ...queue];
};

/** The parts of an address while it is written. The values of its path are not in it: they come from the old one. */
export function withAddress(old: Url, text: string): Url {
  const [, protocol, authority, path, query, hash] = ADDRESS.exec(text) ?? [];
  const [, host, port] = /^(.*?)(?::(\d+))?$/s.exec(authority ?? "")!;
  const pairs = mergedQuery(old.query ?? [], query === undefined ? [] : query.split("&").map(parameter));
  const segments = path?.split("/"), names = (segments ?? []).filter((part) => /^:./.test(part)).map((part) => part.slice(1));
  const values = names.map((key) => old.variable?.find((pair) => pair.key === key) ?? { key, value: "" });
  const parts: Url = { protocol, host: host ? host.split(".") : undefined, port, path: segments, query: pairs.length ? pairs : undefined, hash, variable: values.length ? values : undefined };
  return Object.fromEntries(Object.entries(parts).filter(([, value]) => value !== undefined));
}

export const EMPTY_REQUEST: PostmanRequest = { method: "GET", url: withAddress({}, `${PROJECT_SERVER}/`), body: { mode: "raw", options: { raw: { language: "json" } } } };

/** The request for an endpoint of Django, on the server in use. `/tickets/<int:pk>/` asks for the value of `pk`. */
export function forRoute(request: PostmanRequest, method: string, route: string): PostmanRequest {
  const server = /^https?:\/\/[^/?#]+/.exec(addressOf(request.url))?.[0] ?? PROJECT_SERVER;
  return { ...request, method, url: withAddress(request.url, server + route.replace(/<(?:[^<>:]+:)?([^<>]+)>/g, ":$1")) };
}
