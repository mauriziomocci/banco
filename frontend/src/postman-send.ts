import { type Body, type Pair, type PostmanRequest, type Url, addressOf, isOn, kindOf } from "./postman.ts";

/** A request as it leaves. What stops it is said here, and the page has the words. */

export type Ready = { method: string; url: string; headers: Record<string, string>; body: string };
/** `missing` are the parts of the path without a value. */
export type Refusal = { missing: string[]; problem: "" | "address" | "twice" };

const IN_FORM = /[^\w.~-]/gu, IN_QUERY = /%(?![\da-fA-F]{2})|[^\w.~%!$'()*+,;=:@\/?-]/gu, IN_PATH = /%(?![\da-fA-F]{2})|[^\w.~%!$&'()*+,;=:@\/-]/gu;
const encoded = (text: string, unsafe: RegExp) => text.replace(unsafe, encodeURIComponent);
const rowsOf = (rows: Pair[] = []) => rows.filter((pair) => isOn(pair) && pair.key);

export const headerRows = (text: string): Pair[] => text.split("\n").filter((row) => row.includes(":")).map((row) => ({ key: row.slice(0, row.indexOf(":")).trim(), value: row.slice(row.indexOf(":") + 1).trim() }));

/** What is pasted in a row, if it is a list of headers. One line is one only where a header is expected. */
export function pastedRows(text: string, one: boolean): Pair[] {
  const rows = headerRows(text);
  return one || rows.length > 1 ? rows : [];
}

function sentAddress(url: Url): { url: string; missing: string[] } {
  const own = new Map((url.variable ?? []).filter(({ value }) => value).map(({ key, value }) => [`:${key}`, value!]));
  const missing = (url.path ?? []).flatMap((part) => /^:./.test(part) ? own.has(part) ? [] : [part] : part.match(/<[^<>]+>/g) ?? []);
  const path = url.path?.map((part) => own.has(part) ? encoded(own.get(part)!, IN_FORM) : encoded(part, IN_PATH));
  const query = rowsOf(url.query).map(({ key, value }) => ({ key: encoded(key, IN_QUERY).replaceAll("=", "%3D"), value: value === null ? null : encoded(value, IN_QUERY) }));
  const text = addressOf({ ...url, path, query, hash: undefined });
  return { url: !text || url.protocol ? text : `http://${text}`, missing };
}

function contentOf(body: Body | undefined): { text: string; kind: string } {
  if (!kindOf(body)) return { text: "", kind: "" };
  if (body?.mode === "urlencoded") return { text: rowsOf(body.urlencoded).map(({ key, value }) => `${encoded(key, IN_FORM)}=${encoded(value ?? "", IN_FORM)}`).join("&"), kind: "application/x-www-form-urlencoded" };
  return body?.raw ? { text: body.raw, kind: body.options?.raw?.language === "json" ? "application/json" : "text/plain" } : { text: "", kind: "" };
}

/** A request that only reads leaves without its body. */
export const sendsBody = (method: string) => method !== "GET";

/** A request that cannot leave is not there to be sent. */
export function prepare(request: PostmanRequest): Refusal & { ready: Ready | null } {
  const { url, missing } = sentAddress(request.url), content = contentOf(sendsBody(request.method) ? request.body : undefined);
  const own = rowsOf(request.header).map(({ key, value }): [string, string] => [key.trim(), (value ?? "").trim()]).filter(([key]) => key), names = own.map(([key]) => key.toLowerCase());
  const added: [string, string][] = content.kind && !names.includes("content-type") ? [["Content-Type", content.kind]] : [];
  const problem = !url ? "address" : new Set(names).size < names.length ? "twice" : "";
  const ready = { method: request.method, url, headers: Object.fromEntries([...own, ...added]), body: content.text };
  return { ready: problem || missing.length ? null : ready, missing, problem };
}
