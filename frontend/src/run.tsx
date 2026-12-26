import { useState } from "react";
import { api, useResource, type Interpreter, type Project, type RunConfig } from "./api";
import { Dialog, Field, useAction } from "./ui";

export const LOCAL = "local";

/** The interpreter names, plus the one in use when it is an image nobody lists. */
export function InterpreterSelect({ id, project, value, inherit = false, onChange }: { id: string; project: Project; value: string; inherit?: boolean; onChange: (value: string) => void }) {
  const { data } = useResource<Interpreter[]>(`projects/${project.id}/interpreters/`, () => false);
  const image = value.startsWith("image:");
  const known = data ?? [{ id: LOCAL, name: "Questa macchina" }];
  return (
    <>
      <select id={id} value={image ? "image:" : value} onChange={(e) => onChange(e.target.value)}>
        {inherit && <option value="">Quello del progetto</option>}
        {known.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        {value && !image && !known.some((item) => item.id === value) && <option value={value}>{value.replace("compose:", "Compose, servizio ")}</option>}
        <option value="image:">Immagine Docker…</option>
      </select>
      {image && <input id={`${id}-image`} className="mono" required aria-label="Immagine Docker" placeholder="ticketing-api:dev" value={value.slice(6)} onChange={(e) => onChange(`image:${e.target.value.trim()}`)} />}
    </>
  );
}

/** Python always; other commands when the first word tells that it is Node or Java. The server checks again. */
export const debuggable = (config?: RunConfig) => !config || config.type === "python" || /^(host:\s*)?(\S*\/)?(node|npm|npx|yarn|pnpm|tsx|ts-node|vite|next|jest|java|mvnw?|gradlew?)(\s|$)/.test(config.command);

const NEW: RunConfig = { name: "", type: "python", command: "", interpreter: "" };

export function RunConfigs({ project, selected, onSaved, onClose }: { project: Project; selected: string; onSaved: (name: string) => void; onClose: () => void }) {
  const { busy, run } = useAction();
  const [items, setItems] = useState<RunConfig[]>(project.run_configs.length ? project.run_configs : [{ ...NEW, name: "Avvio" }]);
  const [index, setIndex] = useState(Math.max(project.run_configs.findIndex((item) => item.name === selected), 0));
  const item = items[index];
  const set = (values: Partial<RunConfig>) => setItems(items.map((old, at) => at === index ? { ...old, ...values } : old));
  const add = (value: RunConfig) => { setItems([...items, value]); setIndex(items.length); };
  const save = async () => {
    if (await run(() => api(`projects/${project.id}/`, "PATCH", { run_configs: items }))) onSaved(item?.name ?? "");
  };
  return (
    <Dialog title="Configurazioni di avvio" onClose={onClose}>
      <form className="configs" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="list">{items.map((config, at) => <button key={at} type="button" aria-current={at === index || undefined} onClick={() => setIndex(at)}>{config.name || "Senza nome"}</button>)}
          <button type="button" className="text" onClick={() => add({ ...NEW, name: "Nuova" })}>Aggiungi</button></div>
        {item ? <div className="stack">
          <Field label="Nome"><input id="c-name" required maxLength={80} value={item.name} onChange={(e) => set({ name: e.target.value })} /></Field>
          <Field label="Tipo"><select id="c-type" value={item.type} onChange={(e) => set({ type: e.target.value as RunConfig["type"] })}><option value="python">Python, con debug</option><option value="shell">Comando (npm, Maven, Docker…), con debug per Node e Java</option></select></Field>
          <Field label="Comando" hint={item.type === "python" ? "Quello che scriveresti dopo python." : "Per eseguirlo su questa macchina anche con un interprete in container, inizia con host:"}><input id="c-command" className="mono" required placeholder={item.type === "python" ? "manage.py runserver --noreload 0.0.0.0:8000" : "npm run dev"} value={item.command} onChange={(e) => set({ command: e.target.value })} /></Field>
          <Field label="Dove gira"><InterpreterSelect id="c-where" inherit project={project} value={item.interpreter} onChange={(interpreter) => set({ interpreter })} /></Field>
          <div className="row"><button type="button" onClick={() => add({ ...item, name: `${item.name} (copia)` })}>Duplica</button><button type="button" onClick={() => { setItems(items.filter((_, at) => at !== index)); setIndex(Math.max(index - 1, 0)); }}>Elimina</button></div>
        </div> : <p className="empty">Nessuna configurazione</p>}
        <div className="row foot"><button className="primary" disabled={busy}>Salva</button></div>
      </form>
    </Dialog>
  );
}
