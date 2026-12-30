import type { HttpAnswer } from "./api";

/** The evidence of a request sent from the window. `note` says that the answer is not whole, if so. */
export const evidenceOf = ({ method, url, body }: { method: string; url: string; body: string }, answer: HttpAnswer, note: string) => ({
  kind: "http", title: `${method} ${url}`, text: `${method} ${url}\n${body}\n\n${answer.status} ${answer.reason} (${answer.ms} ms)\n${note && `${note}\n`}${answer.body}`,
});
