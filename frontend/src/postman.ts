/** A request in the shape that Postman gives it in its files, so that a collection needs no other one. */

export type Pair = { key: string; value: string | null; disabled?: boolean };
export type Url = { protocol?: string; host?: string[]; port?: string; path?: string[]; query?: Pair[]; hash?: string; variable?: Pair[] };
export type Body = { mode: "raw" | "urlencoded"; raw?: string; urlencoded?: Pair[]; options?: { raw?: { language?: string } }; /** Kept, and not sent. */ disabled?: boolean };
export type PostmanRequest = { method: string; url: Url; header?: Pair[]; body?: Body };

/** Where the server that Banco starts for a Django project answers: `detect_run_configs` has the same port. */
const PROJECT_SERVER = "http://localhost:8000";
export const isOn = (pair: Pair) => !pair.disabled;

const inAddress = (text: string, signs: RegExp) => text.replace(signs, encodeURIComponent);

/** A sign that would end a parameter is written with its number: read again, the address has the same rows. */
export function addressOf({ protocol, host, port, path, query = [], hash }: Url): string {
  const rows = query.filter(isOn).map(({ key, value }) => `${inAddress(key, /[&#=]/g)}${value === null ? "" : `=${inAddress(value, /[&#]/g)}`}`);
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
  const [, protocol, authority, path, query, hash] = ADDRESS.exec(text.trimStart()) ?? [];
  const [, host, port] = /^(.*?)(?::(\d+))?$/s.exec(authority ?? "")!;
  const pairs = mergedQuery(old.query ?? [], query === undefined ? [] : query.split("&").map(parameter));
  const segments = path?.split("/"), names = (segments ?? []).filter((part) => /^:./.test(part)).map((part) => part.slice(1));
  const values = names.map((key) => old.variable?.find((pair) => pair.key === key) ?? { key, value: "" });
  const parts: Url = { protocol, host: host ? host.split(".") : undefined, port, path: segments, query: pairs.length ? pairs : undefined, hash, variable: values.length ? values : undefined };
  return Object.fromEntries(Object.entries(parts).filter(([, value]) => value !== undefined));
}

export const EMPTY_REQUEST: PostmanRequest = { method: "GET", url: withAddress({}, `${PROJECT_SERVER}/`), body: { mode: "raw", options: { raw: { language: "json" } } } };

export const kindOf = (body: Body | undefined): string => !body || body.disabled ? "" : body.mode === "raw" ? body.options?.raw?.language ?? "text" : body.mode;

/** Going to another kind, or to none, and back finds what was written there. */
export function ofKind(body: Body | undefined, kind: string): Body | undefined {
  if (!kind) return body && { ...body, disabled: true };
  const { disabled: _, ...kept } = body ?? { mode: "raw" };
  return kind === "urlencoded" ? { ...kept, mode: kind } : { ...kept, mode: "raw", options: { raw: { language: kind } } };
}

/** `ticket` alone may be a word half typed: a server has a scheme, a port, a dot, or is this machine. */
function serverOf({ protocol, host, port }: Url): string {
  const known = protocol ? /^https?$/.test(protocol) : port || host?.[1] || host?.[0] === "localhost";
  return host && known ? addressOf({ protocol: protocol ?? "http", host, port }) : PROJECT_SERVER;
}

const NAMED_GROUP = /\(\?P<(\w+)>(?:[^()\\]|\\.|\((?:[^()\\]|\\.)*\))*\)/g;

/** `<int:pk>` and `(?P<pk>[0-9]+)` become `:pk`, a value of the path. Inside a longer part they stay as `<pk>`. */
function pathOf(route: string): string {
  const plain = route.includes("(?P<") ? route.replace(NAMED_GROUP, "<$1>").replace(/\/\?$/, "").replaceAll("\\", "") : route;
  return plain.split("/").map((part) => part.replace(/<[^<>:]+:([^<>]+)>/g, "<$1>").replace(/^<([^<>]+)>$/, ":$1")).join("/");
}

/** The request for an endpoint of Django, on the server in use. */
export function forRoute(request: PostmanRequest, method: string, route: string): PostmanRequest {
  return { ...request, method, url: withAddress(request.url, serverOf(request.url) + pathOf(route)) };
}
