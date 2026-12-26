import { InterpreterSelect, LOCAL } from "./run";
import { useEffect, useState } from "react";
import { type Project, type Provider, type System, api } from "./api";
import { Confirm, Dialog, Field, useAction } from "./ui";

const KINDS: Record<Provider["kind"], [string, string]> = {
  subscription: ["Abbonamento Claude", "Usa Claude Code con il login di questa macchina. Consuma i limiti del tuo piano."],
  anthropic: ["API Anthropic", "Usa Claude Code con una chiave della Console, a consumo."],
  openai: ["LM Studio o API compatibile OpenAI", "Usa il motore di Banco. Va bene per LM Studio, Ollama, OpenAI, OpenRouter e simili."],
  anthropic_compatible: ["Claude Code su altro endpoint", "Claude Code verso un endpoint compatibile Anthropic. Anthropic non dà supporto per i modelli non Claude."],
};

export function ModelInput({ provider, value, onChange, id, label }: { provider?: Provider; value: string; onChange: (value: string) => void; id: string; label?: string }) {
  const [models, setModels] = useState<string[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setModels([]); setError("");
    if (provider) api<string[]>(`providers/${provider.id}/models/`)
      .then((found) => { if (live) setModels(found); }, (reason: Error) => { if (live) setError(reason.message); });
    return () => { live = false; };
  }, [provider?.id, provider?.base_url, provider?.has_key]);
  return (
    <>
      <input id={id} aria-label={label} list={`${id}-list`} value={value} onChange={(e) => onChange(e.target.value)}
        placeholder={provider?.model || (provider?.kind === "openai" ? "Scegli o scrivi un modello" : "Modello predefinito")} />
      <datalist id={`${id}-list`}>{models.map((model) => <option key={model} value={model} />)}</datalist>
      {error && <small className="warn">{error}</small>}
    </>
  );
}

const EMPTY = { name: "", kind: "openai" as Provider["kind"], base_url: "http://localhost:1234/v1", model: "", context_tokens: 32000, is_default: false };

function ProviderForm({ provider, onDone }: { provider: Provider | null; onDone: () => void }) {
  const { busy, run } = useAction();
  const [data, setData] = useState({ ...EMPTY, ...provider, api_key: "" });
  const [removing, setRemoving] = useState(false);
  const set = (values: Partial<typeof data>) => setData({ ...data, ...values });
  const remote = data.kind === "openai" || data.kind === "anthropic_compatible";
  const save = async () => {
    const { api_key, ...rest } = data;
    const body = { ...rest, base_url: remote ? rest.base_url : "", ...(api_key ? { api_key } : {}) };
    if (await run(() => api(provider ? `providers/${provider.id}/` : "providers/", provider ? "PATCH" : "POST", body), "Modello salvato.")) onDone();
  };
  return (
    <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <Field label="Nome"><input id="provider-name" required value={data.name} onChange={(e) => set({ name: e.target.value })} /></Field>
      <Field label="Tipo" hint={KINDS[data.kind][1]}>
        <select id="provider-kind" value={data.kind} onChange={(e) => set({ kind: e.target.value as Provider["kind"] })}>
          {Object.entries(KINDS).map(([kind, [label]]) => <option key={kind} value={kind}>{label}</option>)}
        </select>
      </Field>
      {remote && <Field label="Indirizzo" hint={data.kind === "openai" ? "Con /v1 finale. LM Studio: http://localhost:1234/v1" : "Senza /v1. LM Studio: http://localhost:1234"}>
        <input id="provider-url" type="url" required value={data.base_url} onChange={(e) => set({ base_url: e.target.value })} /></Field>}
      {data.kind !== "subscription" && <Field label="Chiave API" hint={provider?.has_key ? "Già salvata. Scrivi qui solo per sostituirla." : remote ? "Facoltativa per i server locali." : undefined}>
        <input id="provider-key" type="password" autoComplete="off" value={data.api_key} onChange={(e) => set({ api_key: e.target.value })} /></Field>}
      <Field label="Modello predefinito">{provider
        ? <ModelInput id="provider-model" provider={provider} value={data.model} onChange={(model) => set({ model })} />
        : <input id="provider-model" value={data.model} onChange={(e) => set({ model: e.target.value })} />}</Field>
      {data.kind === "openai" && <Field label="Contesto in token" hint="Lo stesso valore con cui carichi il modello. Per lavorare bene servono almeno 32.000 token.">
        <input id="provider-context" type="number" min={4000} step={1000} value={data.context_tokens} onChange={(e) => set({ context_tokens: Number(e.target.value) })} /></Field>}
      <label className="check"><input type="checkbox" checked={data.is_default} onChange={(e) => set({ is_default: e.target.checked })} /> Predefinito per i nuovi task</label>
      <div className="row"><button className="primary" disabled={busy}>Salva</button>
        {provider && <button type="button" disabled={busy} onClick={() => setRemoving(true)}>Elimina</button>}</div>
      {removing && <Confirm title="Eliminare questo modello?" text={`${provider!.name} e la sua chiave vengono rimossi da Banco.`} action="Elimina" onClose={() => setRemoving(false)}
        onYes={() => run(() => api(`providers/${provider!.id}/`, "DELETE"), "Modello eliminato.").then((ok) => { setRemoving(false); if (ok) onDone(); })} />}
    </form>
  );
}

export function Providers({ providers, system, onChange, onClose }: { providers: Provider[]; system: System | null; onChange: () => void; onClose: () => void }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const done = () => { setEditing(null); onChange(); };
  return (
    <Dialog title="Modelli" onClose={onClose}>
      <ul className="rows">
        {providers.map((provider) => (
          <li key={provider.id} className="wrap">
            <div className="grow"><b>{provider.name}</b>{provider.is_default && <em> predefinito</em>}
              <small>{KINDS[provider.kind][0]}{provider.base_url && `, ${provider.base_url}`}</small>
              {provider.kind === "subscription" && system && <small className={system.claude.logged_in ? "" : "warn"}>
                {system.claude.logged_in ? `Collegato${system.claude.plan ? `, piano ${system.claude.plan}` : ""}` : "Non collegato: nella cartella di Banco esegui ./banco login"}</small>}
            </div>
            <button onClick={() => setEditing(editing === provider.id ? null : provider.id)}>{editing === provider.id ? "Annulla" : "Modifica"}</button>
            {editing === provider.id && <ProviderForm provider={provider} onDone={done} />}
          </li>
        ))}
      </ul>
      {editing === "new" ? <ProviderForm provider={null} onDone={done} /> : <button onClick={() => setEditing("new")}>Aggiungi modello</button>}
    </Dialog>
  );
}

export function ProjectSettings({ project, onChange, onClose }: { project: Project; onChange: () => void; onClose: () => void }) {
  const { busy, run } = useAction();
  const [data, setData] = useState({ ...project, checks: project.checks.join("\n") });
  const [removing, setRemoving] = useState(false);
  const set = (values: Partial<typeof data>) => setData({ ...data, ...values });
  const save = async () => {
    if (await run(() => api(`projects/${project.id}/`, "PATCH", { ...data, checks: data.checks.split("\n") }), "Progetto salvato.")) { onChange(); onClose(); }
  };
  return (
    <Dialog title={project.name} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <p className="muted"><code>{project.path}</code></p>
        <Field label="Branch di partenza"><input id="p-base" required value={data.base_branch} onChange={(e) => set({ base_branch: e.target.value })} /></Field>
        <Field label="Verifiche, una per riga" hint="Girano nel worktree del task, con il virtualenv del progetto se c'è. Con un interprete in container girano lì dentro, tranne i comandi docker, kubectl e git e quelli che iniziano con host:">
          <textarea id="p-checks" className="mono" rows={5} value={data.checks} onChange={(e) => set({ checks: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={data.auto_checks} onChange={(e) => set({ auto_checks: e.target.checked })} /> Eseguile da sole quando l'agente finisce</label>
        <Field label="Istruzioni per gli agenti" hint="Si aggiungono al CLAUDE.md del progetto."><textarea id="p-notes" rows={3} value={data.instructions} onChange={(e) => set({ instructions: e.target.value })} /></Field>
        <Field label="Preparazione del worktree" hint="Comando eseguito alla creazione di ogni task. $BANCO_PROJECT è la cartella del progetto. .env e node_modules arrivano già da soli."><textarea id="p-setup" className="mono" rows={2} value={data.setup_command} onChange={(e) => set({ setup_command: e.target.value })} /></Field>
        <Field label="Interprete" hint="Esecuzione, debug, test, verifiche e manage.py girano qui. In un container il codice del task viene montato nella cartella indicata sotto."><InterpreterSelect id="p-interpreter" project={project} value={data.interpreter} onChange={(interpreter) => set({ interpreter })} /></Field>
        {data.interpreter !== LOCAL && <Field label="Python nel container"><input id="p-python" className="mono" value={data.interpreter_python} onChange={(e) => set({ interpreter_python: e.target.value })} /></Field>}
        <Field label="Debugger già in ascolto" hint="Serve solo per collegarsi a un processo avviato altrove, per esempio 127.0.0.1:5678 dove gira debugpy --listen 0.0.0.0:5678."><input id="p-attach" className="mono" value={data.debug_attach} onChange={(e) => set({ debug_attach: e.target.value })} /></Field>
        <Field label="Cartella del codice nel container"><input id="p-root" className="mono" value={data.debug_remote_root} onChange={(e) => set({ debug_remote_root: e.target.value })} /></Field>
        <div className="row"><button className="primary" disabled={busy}>Salva</button><button type="button" onClick={() => setRemoving(true)}>Togli da Banco</button></div>
      </form>
      {removing && <Confirm title="Togliere il progetto?" text="Il repository sul disco resta com'è." action="Togli" onClose={() => setRemoving(false)}
        onYes={() => run(() => api(`projects/${project.id}/`, "DELETE"), "Progetto tolto.").then((ok) => { setRemoving(false); if (ok) { onChange(); onClose(); } })} />}
    </Dialog>
  );
}
