import { useEffect, useRef, useState } from "react";
import { type Task, api, useResource } from "./api";
import { Icon } from "./icons";
import { Dialog, Field, useAction } from "./ui";

type Contexts = { available: boolean; contexts: string[]; current: string; manifests: string[] };
type Item = { kind: string; name: string; status: string; healthy: boolean; restarts: number; images: string[] };
type Listing = { namespaces: string[]; namespace: string; items: Item[] };
type Change = { title: string; body: { action: "apply" | "restart"; path?: string; kind?: string; name?: string }; diff: string };

const KIND: Record<string, string> = { deployment: "Deployment", statefulset: "StatefulSet", daemonset: "DaemonSet", pod: "Pod", service: "Service", job: "Job", cronjob: "CronJob" };
const isProduction = (context: string) => /prod/i.test(context);

export function Kubernetes({ task, onOpen }: { task: Task; onOpen: (path: string) => void }) {
  const { busy, run } = useAction();
  const { data, error } = useResource<Contexts>(`tasks/${task.id}/kubernetes/`, () => false);
  const [context, setContext] = useState(() => localStorage.getItem("banco-k8s") ?? "");
  const [namespace, setNamespace] = useState("");
  const [listing, setListing] = useState<Listing | null>(null);
  const [output, setOutput] = useState<{ title: string; text: string } | null>(null);
  const [change, setChange] = useState<Change | null>(null);
  const [typed, setTyped] = useState("");
  const box = useRef<HTMLPreElement>(null);
  const chosen = data?.contexts.includes(context) ? context : "";
  const post = <T,>(body: object) => api<T>(`tasks/${task.id}/kubernetes/`, "POST", { context: chosen, namespace: listing?.namespace ?? namespace, ...body });
  const refresh = (space = namespace) => run(async () => setListing(await post<Listing>({ action: "list", namespace: space })));
  useEffect(() => { setListing(null); setOutput(null); if (chosen) void refresh(""); }, [chosen]);
  useEffect(() => { if (box.current && output?.title.startsWith("Log")) box.current.scrollTop = box.current.scrollHeight; }, [output]);
  if (error) return <pre className="bad">{error}</pre>;
  if (!data) return <p className="empty">Cerco kubectl…</p>;
  if (!data.available) return <p className="empty">kubectl non è installato sulla macchina di Banco.</p>;
  if (!data.contexts.length) return <p className="empty">Nessun contesto in kubeconfig.</p>;
  const pick = (value: string) => { setContext(value); localStorage.setItem("banco-k8s", value); };
  const show = (action: string, item: Item, label: string) => run(async () => setOutput({ title: `${label} ${item.kind}/${item.name}`, text: (await post<{ text: string }>({ action, kind: item.kind, name: item.name })).text }));
  const prepare = (path: string) => run(async () => { setTyped(""); setChange({ title: `Applicare ${path}?`, body: { action: "apply", path }, diff: (await post<{ text: string }>({ action: "diff", path })).text || "Nessuna differenza con il cluster." }); });
  const confirm = () => run(async () => {
    const { text } = await post<{ text: string }>({ ...change!.body, confirm: chosen });
    setChange(null);
    setOutput({ title: "Risultato", text });
    setListing(await post<Listing>({ action: "list" }));
  });
  return (
    <div className="stack">
      <div className="row">
        <select id="k8s-context" className="auto" aria-label="Contesto" value={chosen} onChange={(e) => pick(e.target.value)}><option value="">Scegli il contesto</option>{data.contexts.map((name) => <option key={name}>{name}</option>)}</select>
        {listing && <select id="k8s-namespace" className="auto" aria-label="Namespace" value={listing.namespace} onChange={(e) => { setNamespace(e.target.value); void refresh(e.target.value); }}>{listing.namespaces.map((name) => <option key={name}>{name}</option>)}</select>}
        {chosen && <button className="icon" aria-label="Aggiorna" title="Aggiorna" disabled={busy} onClick={() => refresh(listing?.namespace)}><Icon name="refresh" /></button>}
        {isProduction(chosen) && <b className="production">Produzione</b>}{busy && <span className="muted">Chiedo al cluster…</span>}
      </div>
      {!chosen && <p className="empty">Banco legge il cluster solo dopo che scegli un contesto{data.current && `. Quello attivo in kubectl è ${data.current}`}.</p>}
      {listing && <ul className="rows">{listing.items.map((item) => (
        <li key={`${item.kind}/${item.name}`}><span className="kind-name">{KIND[item.kind] ?? item.kind}</span><div className="grow"><b>{item.name}</b>{item.images.length > 0 && <small>{item.images.join(", ")}</small>}</div>
          <span className={item.healthy ? "ok" : "warn"}>{item.status}{item.restarts > 0 && `, ${item.restarts} riavvii`}</span>
          {["pod", "deployment", "statefulset", "daemonset", "job"].includes(item.kind) && <button disabled={busy} onClick={() => show("logs", item, "Log di")}>Log</button>}
          <button disabled={busy} onClick={() => show("describe", item, "Dettagli di")}>Dettagli</button><button disabled={busy} onClick={() => show("yaml", item, "YAML di")}>YAML</button>
          {["deployment", "statefulset", "daemonset"].includes(item.kind) && <button disabled={busy} onClick={() => { setTyped(""); setChange({ title: `Riavviare ${item.kind}/${item.name}?`, body: { action: "restart", kind: item.kind, name: item.name }, diff: "" }); }}>Riavvia</button>}</li>))}
        {!listing.items.length && <li className="empty">Nessuna risorsa in questo namespace</li>}</ul>}
      {data.manifests.length > 0 && <><h3>Manifest del progetto</h3><ul className="rows">{data.manifests.map((path) => <li key={path}><button className="link grow" onClick={() => onOpen(path)}>{path}</button>{listing && <button disabled={busy} onClick={() => prepare(path)}>Confronta e applica</button>}</li>)}</ul></>}
      {output && <><div className="row"><h3 className="grow">{output.title}</h3><button onClick={() => setOutput(null)}>Chiudi</button></div><pre className="log" ref={box}>{output.text || "Nessun output"}</pre></>}
      {change && <Dialog title={change.title} onClose={() => setChange(null)}>
        <p>Contesto <b className={isProduction(chosen) ? "production" : ""}>{chosen}</b>, namespace <b>{listing?.namespace}</b></p>
        {change.diff && <pre className="diff-text">{change.diff.split("\n").map((line, index) => <span key={index} className={/^\+(?!\+\+)/.test(line) ? "plus" : /^-(?!--)/.test(line) ? "minus" : ""}>{line}{"\n"}</span>)}</pre>}
        <form onSubmit={(e) => { e.preventDefault(); void confirm(); }}>
          {isProduction(chosen) && <Field label={`Per confermare scrivi ${chosen}`}><input id="k8s-confirm" className="mono" autoComplete="off" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} /></Field>}
          <button className="danger" disabled={busy || (isProduction(chosen) && typed !== chosen)}>{change.body.action === "apply" ? "Applica al cluster" : "Riavvia"}</button></form></Dialog>}
    </div>
  );
}
