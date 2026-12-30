import { useState } from "react";
import { type HttpAnswer, api } from "./api";
import { evidenceOf } from "./http-evidence";
import { RequestForm } from "./http-request";
import { t } from "./i18n";
import type { PostmanRequest } from "./postman";
import { type Ready, prepare } from "./postman-send";
import { useAction } from "./ui";

const CUT: Record<HttpAnswer["cut"], string> = { "": "", size: t("Response cut: it is too long. This is its beginning."), time: t("Response interrupted: the server had not finished.") };

/** Why a request does not leave, if so. */
function refusal({ problem, missing }: Ready): string {
  if (problem === "address") return t("Write the address of the request.");
  if (problem === "twice") return t("Not sent: two headers have the same name.");
  return missing.length ? t("Not sent. Without a value: {0}.", missing.join(", ")) : "";
}

/** `sent` is the request that had this answer: the one in the form may have changed since then. */
function Answer({ taskId, sent, answer }: { taskId: number; sent: Ready; answer: HttpAnswer }) {
  const { busy, run } = useAction();
  const save = () => run(() => api(`tasks/${taskId}/evidence/`, "POST", evidenceOf(sent, answer, CUT)), t("Saved to evidence."));
  return <>
    <p><b className={answer.status < 400 ? undefined : "warn"}>{answer.status} {answer.reason}</b> <span className="muted">{answer.ms} ms</span> <button className="link" disabled={busy} onClick={() => void save()}>{t("Save as evidence")}</button></p>
    {answer.cut && <p className="warn">{CUT[answer.cut]}</p>}
    <pre className="output">{answer.body || t("Empty response")}</pre>
    <details><summary>{t("Headers")}</summary><pre>{Object.entries(answer.headers).map(([key, value]) => `${key}: ${value}`).join("\n")}</pre></details>
  </>;
}

export function HttpClient({ taskId, request, setRequest }: { taskId: number; request: PostmanRequest; setRequest: (request: PostmanRequest) => void }) {
  const { busy, run } = useAction();
  const [last, setLast] = useState<{ sent: Ready; answer: HttpAnswer } | null>(null);
  const send = () => run(async () => {
    const sent = prepare(request), refused = refusal(sent), { method, url, headers, body } = sent;
    if (refused) throw new Error(refused);
    setLast({ sent, answer: await api<HttpAnswer>(`tasks/${taskId}/http/`, "POST", { method, url, headers, body }) });
  });
  return (
    <div className="split">
      <RequestForm request={request} onChange={setRequest} onSend={() => void send()} action={<button className="primary" disabled={busy}>{busy ? t("Sending…") : t("Send")}</button>} />
      <div className="stack">{last ? <Answer taskId={taskId} {...last} /> : <p className="empty">{t("The response appears here. The project's server must be running.")}</p>}</div>
    </div>);
}
