import { t } from "./i18n";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { type Task, api, useResource } from "./api";
import { Icon } from "./icons";
import { Dialog, Field, store, stored, useAction } from "./ui";

type Contexts = { available: boolean; contexts: string[]; current: string; manifests: string[] };
type Item = { kind: string; name: string; status: string; healthy: boolean; restarts: number; images: string[] };
type Listing = { namespaces: string[]; namespace: string; items: Item[] };
type Change = { title: string; body: { action: "apply" | "restart"; path?: string; kind?: string; name?: string }; diff: string };

const KIND: Record<string, string> = { deployment: t("Deployment"), statefulset: t("StatefulSet"), daemonset: t("DaemonSet"), pod: t("Pod"), service: t("Service"), job: t("Job"), cronjob: t("CronJob") };
const isProduction = (context: string) => /prod/i.test(context);

export function Kubernetes({ task, onOpen }: { task: Task; onOpen: (path: string) => void }) {
  const { busy, run } = useAction();
  const { data, error } = useResource<Contexts>(`tasks/${task.id}/kubernetes/`, () => false);
  const [context, setContext] = useState(() => stored("banco-k8s"));
  const [namespace, setNamespace] = useState("");
  const [listing, setListing] = useState<Listing | null>(null);
  const [output, setOutput] = useState<{ title: string; text: string; tail?: boolean } | null>(null);
  const [change, setChange] = useState<Change | null>(null);
  const [typed, setTyped] = useState("");
  const box = useRef<HTMLPreElement>(null);
  const chosen = data?.contexts.includes(context) ? context : "";
  const post = <T,>(body: object) => api<T>(`tasks/${task.id}/kubernetes/`, "POST", { context: chosen, namespace: listing?.namespace ?? namespace, ...body });
  const refresh = (space = namespace) => run(async () => setListing(await post<Listing>({ action: "list", namespace: space })));
  useEffect(() => { setListing(null); setOutput(null); if (chosen) void refresh(""); }, [chosen]);
  useEffect(() => { if (box.current && output?.tail) box.current.scrollTop = box.current.scrollHeight; }, [output]);
  if (error) return <pre className="bad">{error}</pre>;
  if (!data) return <p className="empty">{t("Looking for kubectl…")}</p>;
  if (!data.available) return <p className="empty">{t("kubectl is not installed on the Banco machine.")}</p>;
  if (!data.contexts.length) return <p className="empty">{t("No context in kubeconfig.")}</p>;
  const pick = (value: string) => { setContext(value); store("banco-k8s", value); };
  const show = (action: string, item: Item, label: string) => run(async () => setOutput({ tail: action === "logs", title: `${label} ${item.kind}/${item.name}`, text: (await post<{ text: string }>({ action, kind: item.kind, name: item.name })).text }));
  const prepare = (path: string) => run(async () => { setTyped(""); setChange({ title: t("Apply {0}?", path), body: { action: "apply", path }, diff: (await post<{ text: string }>({ action: "diff", path })).text || t("No differences from the cluster.") }); });
  const confirm = () => run(async () => {
    const { text } = await post<{ text: string }>({ ...change!.body, confirm: chosen });
    setChange(null);
    setOutput({ title: t("Result"), text });
    setListing(await post<Listing>({ action: "list" }));
  });
  // While the cluster answers the menus do not open. Not "disabled": the keyboard would leave them at every choice, and not come back.
  const closed = { "aria-disabled": busy, onKeyDown: (event: KeyboardEvent) => { if (busy && !event.metaKey && !event.ctrlKey && /^(.|Enter|F4|Arrow.+|Page.+|Home|End)$/.test(event.key)) event.preventDefault(); } };
  return (
    <div className="stack">
      <div className="row">
        <select id="k8s-context" className="auto" {...closed} aria-label={t("Context")} value={chosen} onChange={(e) => { if (!busy) pick(e.target.value); }}><option value="">{t("Choose the context")}</option>{data.contexts.map((name) => <option key={name}>{name}</option>)}</select>
        {listing && <select id="k8s-namespace" className="auto" {...closed} aria-label={t("Namespace")} value={listing.namespace} onChange={(e) => { if (busy) return; setNamespace(e.target.value); void refresh(e.target.value); }}>{listing.namespaces.map((name) => <option key={name}>{name}</option>)}</select>}
        {chosen && <button className="icon" aria-label={t("Refresh")} title={t("Refresh")} disabled={busy} onClick={() => refresh(listing?.namespace)}><Icon name="refresh" /></button>}
        {isProduction(chosen) && <b className="production">{t("Production")}</b>}
        {/* Always there: a reader announces only the words that come where it already looks. */}<span className="muted" role="status">{busy && t("Querying the cluster…")}</span>
      </div>
      {!chosen && <p className="empty">{t("Banco reads the cluster only after you choose a context.")}{data.current && ` ${t("The one active in kubectl is {0}.", data.current)}`}</p>}
      {listing && <ul className="rows">{listing.items.map((item) => (
        <li key={`${item.kind}/${item.name}`}><span className="kind-name">{KIND[item.kind] ?? item.kind}</span><div className="of-row"><b>{item.name}</b>{item.images.length > 0 && <small>{item.images.join(", ")}</small>}</div>
          <span className={`grow ${item.healthy ? "ok" : "warn"}`}>{item.status}{item.restarts > 0 && `, ${t("{0} restarts", item.restarts)}`}</span>
          {["pod", "deployment", "statefulset", "daemonset", "job"].includes(item.kind) && <button disabled={busy} onClick={() => show("logs", item, t("Log of"))}>Log</button>}
          <button disabled={busy} onClick={() => show("describe", item, t("Details of"))}>{t("Details")}</button><button disabled={busy} onClick={() => show("yaml", item, t("YAML of"))}>{t("YAML")}</button>
          {["deployment", "statefulset", "daemonset"].includes(item.kind) && <button disabled={busy} onClick={() => { setTyped(""); setChange({ title: t("Restart {0}/{1}?", item.kind, item.name), body: { action: "restart", kind: item.kind, name: item.name }, diff: "" }); }}>{t("Restart")}</button>}</li>))}
        {!listing.items.length && <li className="empty">{t("No resources in this namespace")}</li>}</ul>}
      {data.manifests.length > 0 && <><h3>{t("Project manifests")}</h3><ul className="rows">{data.manifests.map((path) => <li key={path}><button className="link grow" onClick={() => onOpen(path)}>{path}</button>{listing && <button disabled={busy} onClick={() => prepare(path)}>{t("Compare and apply")}</button>}</li>)}</ul></>}
      {output && <><div className="row"><h3 className="grow">{output.title}</h3><button onClick={() => setOutput(null)}>{t("Close")}</button></div><pre className="log" ref={box}>{output.text || t("No output")}</pre></>}
      {change && <Dialog title={change.title} onClose={() => setChange(null)}>
        <p>{t("Context")} <b className={isProduction(chosen) ? "production" : ""}>{chosen}</b>{" · "}{t("Namespace")} <b>{listing?.namespace}</b></p>
        {change.diff && <pre className="diff-text">{change.diff.split("\n").map((line, index) => <span key={index} className={/^\+(?!\+\+)/.test(line) ? "plus" : /^-(?!--)/.test(line) ? "minus" : ""}>{line}{"\n"}</span>)}</pre>}
        <form onSubmit={(e) => { e.preventDefault(); void confirm(); }}>
          {isProduction(chosen) && <Field label={t("Type {0} to confirm", chosen)}><input id="k8s-confirm" className="mono" autoComplete="off" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} /></Field>}
          <button className="danger" disabled={busy || (isProduction(chosen) && typed !== chosen)}>{change.body.action === "apply" ? t("Apply to cluster") : t("Restart")}</button></form></Dialog>}
    </div>
  );
}
