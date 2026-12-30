import type { HttpAnswer } from "./api";

/** The evidence of a request sent from the window. `words` say why an answer is not whole. */
export const evidenceOf = ({ method, url, body }: { method: string; url: string; body: string }, answer: HttpAnswer, words: Record<HttpAnswer["cut"], string>) => ({
  kind: "http", title: `${method} ${url}`, text: `${method} ${url}\n${body}\n\n${answer.status} ${answer.reason} (${answer.ms} ms)\n${answer.cut && `${words[answer.cut]}\n`}${answer.body}`,
});
