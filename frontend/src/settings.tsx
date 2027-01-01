import { t } from "./i18n";
import { InterpreterSelect, LOCAL } from "./run";
import { useEffect, useLayoutEffect, useState } from "react";
import { type Project, type Provider, type System, api, nameOf, type Model } from "./api";
import { Confirm, Dialog, Field, useAction } from "./ui";
import { changedFields } from "./saving";

const KINDS: Record<Provider["kind"], [string, string]> = {
  subscription: [t("Claude subscription"), t("Uses Claude Code with this machine's login. It counts against your plan's limits.")],
  anthropic: [t("Anthropic API"), t("Uses Claude Code with a Console key, pay as you go.")],
  openai: [t("LM Studio or OpenAI-compatible API"), t("Uses Banco's engine. Works with LM Studio, Ollama, OpenAI, OpenRouter and similar.")],
  anthropic_compatible: [t("Anthropic-compatible API"), t("Claude Code against an Anthropic-compatible endpoint. Anthropic does not support non-Claude models.")],
};

/** The models of a connection. `asked` grows to read them again, with the old ones still there. */
export function useModels(provider: Provider | undefined, asked = 0) {
  const [models, setModels] = useState<Model[] | null>(null);
  const [error, setError] = useState("");
  const connection = [provider?.id, provider?.base_url, provider?.has_key];
  useEffect(() => { setModels(null); setError(""); }, connection);
  useEffect(() => {
    if (!provider) return;
    let live = true;
    api<Model[]>(`providers/${provider.id}/models/`)
      .then((found) => { if (live) { setModels(found); setError(""); } }, (reason: Error) => { if (live) setError(reason.message); });
    return () => { live = false; };
  }, [asked, ...connection]);
  return { models, error };
}

export function ModelInput({ provider, value, onChange, id, label }: { provider?: Provider; value: string; onChange: (value: string) => void; id: string; label?: string }) {
  const { models, error } = useModels(provider);
  return (
    <>
      <input id={id} aria-label={label} list={`${id}-list`} value={value} onChange={(e) => onChange(e.target.value)}
        placeholder={provider?.model || (provider?.kind === "openai" ? t("Choose or type a model") : t("Default model"))} />
      <datalist id={`${id}-list`}>{models?.filter((model) => model.id).map((model) => <option key={model.id} value={model.id}>{model.name}</option>)}</datalist>
      {error && <small className="warn">{error}</small>}
    </>
  );
}

/** Where LM Studio answers for each type that has an address. */
const ADDRESSES: Partial<Record<Provider["kind"], string>> = { openai: "http://localhost:1234/v1", anthropic_compatible: "http://localhost:1234" };
const EMPTY = { name: "", kind: "openai" as Provider["kind"], base_url: ADDRESSES.openai!, model: "", context_tokens: 32000, is_default: false };

function ProviderForm({ provider, onDone }: { provider: Provider | null; onDone: () => void }) {
  const { busy, run } = useAction();
  const [opened] = useState(() => ({ ...EMPTY, ...provider, api_key: "" }));
  const [data, setData] = useState(opened);
  const [removing, setRemoving] = useState(false);
  // An address somebody wrote or saved is theirs: only a proposed one follows the type.
  const [written, setWritten] = useState(!!provider?.base_url);
  const set = (values: Partial<typeof data>) => setData({ ...data, ...values });
  const retype = (kind: Provider["kind"]) => set({ kind, base_url: written ? data.base_url : ADDRESSES[kind] ?? data.base_url });
  const remote = data.kind === "openai" || data.kind === "anthropic_compatible";
  const save = async () => {
    const value = { ...data, base_url: remote ? data.base_url : "" };
    const { api_key, ...rest } = provider ? changedFields(opened, value) : value;
    // A key goes with the address read on screen, never with one that was changed elsewhere meanwhile.
    const body = api_key ? { ...rest, api_key, kind: value.kind, base_url: value.base_url } : rest;
    if (await run(() => api(provider ? `providers/${provider.id}/` : "providers/", provider ? "PATCH" : "POST", body), t("Model saved."))) onDone();
  };
  return (
    <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <Field label={t("Name")}><input id="provider-name" required value={data.name} onChange={(e) => set({ name: e.target.value })} /></Field>
      <Field label={t("Type")} hint={KINDS[data.kind][1]}>
        <select id="provider-kind" value={data.kind} onChange={(e) => retype(e.target.value as Provider["kind"])}>
          {Object.entries(KINDS).map(([kind, [label]]) => <option key={kind} value={kind}>{label}</option>)}
        </select>
      </Field>
      {remote && <Field label={t("Address")} hint={[data.kind === "openai" ? t("With the trailing /v1. LM Studio: http://localhost:1234/v1") : t("Without /v1. LM Studio: http://localhost:1234"), provider && t("The conversations go on at the new address.")].filter(Boolean).join(" ")}>
        <input id="provider-url" type="url" required value={data.base_url} onChange={(e) => { setWritten(true); set({ base_url: e.target.value }); }} /></Field>}
      {data.kind !== "subscription" && <Field label={t("API key")} hint={provider?.has_key ? t("Already saved. Type here only to replace it.") : remote ? t("Optional for local servers.") : undefined}>
        <input id="provider-key" type="password" autoComplete="off" value={data.api_key} onChange={(e) => set({ api_key: e.target.value })} /></Field>}
      <Field label={t("Default model")}>{provider
        ? <ModelInput id="provider-model" provider={provider} value={data.model} onChange={(model) => set({ model })} />
        : <input id="provider-model" value={data.model} onChange={(e) => set({ model: e.target.value })} />}</Field>
      {data.kind === "openai" && <Field label={t("Context in tokens")} hint={t("The same value you load the model with. To work well it needs at least 32,000 tokens.")}>
        <input id="provider-context" type="number" min={4000} step={1000} value={data.context_tokens} onChange={(e) => set({ context_tokens: Number(e.target.value) })} /></Field>}
      <label className="check"><input type="checkbox" checked={data.is_default} onChange={(e) => set({ is_default: e.target.checked })} /> {t("Default for new tasks")}</label>
      <div className="row"><button className="primary" disabled={busy}>{t("Save")}</button>
        {provider && <button type="button" disabled={busy} onClick={() => setRemoving(true)}>{t("Delete")}</button>}</div>
      {removing && <Confirm busy={busy} title={t("Delete this model?")} text={t("{0} and its key are removed from Banco.", provider!.name)} action={t("Delete")} onClose={() => setRemoving(false)}
        onYes={() => run(() => api(`providers/${provider!.id}/`, "DELETE"), t("Model deleted.")).then((ok) => { if (ok) onDone(); })} />}
    </form>
  );
}

export function Providers({ providers, system, onChange, onClose }: { providers: Provider[]; system: System | null; onChange: () => void; onClose: () => void }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const done = () => { setEditing(null); onChange(); };
  return (
    <Dialog title={t("Model connections")} onClose={onClose}>
      <ul className="rows">
        {providers.map((provider) => (
          <li key={provider.id} className="wrap">
            <div className="grow"><b>{nameOf(provider)}</b>{provider.is_default && <em> {t("default")}</em>}
              <small>{KINDS[provider.kind][0]}{provider.base_url && `, ${provider.base_url}`}</small>
              {provider.kind === "subscription" && system && <small className={system.claude.logged_in ? "" : "warn"}>
                {system.claude.logged_in ? t("Connected{0}", system.claude.plan ? t(", {0} plan", system.claude.plan) : "") : t("Not connected: in the Banco folder run ./banco login")}</small>}
            </div>
            <button onClick={() => setEditing(editing === provider.id ? null : provider.id)}>{editing === provider.id ? t("Cancel") : t("Edit")}</button>
            {editing === provider.id && <ProviderForm provider={provider} onDone={done} />}
          </li>
        ))}
      </ul>
      {editing === "new" ? <ProviderForm provider={null} onDone={done} /> : <button onClick={() => setEditing("new")}>{t("Add model")}</button>}
    </Dialog>
  );
}

export function ProjectSettings({ project, onInterpreter = false, onChange, onRemoved, onClose }: { project: Project; /** For who comes to choose where it runs. */ onInterpreter?: boolean; onChange: () => void; onRemoved: () => void; onClose: () => void }) {
  const { busy, run } = useAction();
  const [opened] = useState(() => ({ ...project, checks: project.checks.join("\n") }));
  const [data, setData] = useState(opened);
  // After the dialog, which puts the keyboard in its first field.
  useLayoutEffect(() => { if (onInterpreter) document.getElementById("p-interpreter")?.focus(); }, []);
  const [removing, setRemoving] = useState(false);
  const set = (values: Partial<typeof data>) => setData({ ...data, ...values });
  const save = async () => {
    const changed: Record<string, unknown> = changedFields(opened, data);
    if ("checks" in changed) changed.checks = data.checks.split("\n").filter((line) => line.trim());
    if (await run(() => api(`projects/${project.id}/`, "PATCH", changed), t("Project saved."))) { onChange(); onClose(); }
  };
  return (
    <Dialog title={t("Settings of {0}", project.name)} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <p className="muted"><code>{project.path}</code></p>
        <Field label={t("Base branch")}><input id="p-base" required value={data.base_branch} onChange={(e) => set({ base_branch: e.target.value })} /></Field>
        <Field label={t("Checks, one per line")} hint={t("They run in the task's worktree, with the project's virtualenv if there is one. With a containerized interpreter they run inside it, except docker, kubectl and git commands and those starting with host:")}>
          <textarea id="p-checks" className="mono" rows={5} value={data.checks} onChange={(e) => set({ checks: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={data.auto_checks} onChange={(e) => set({ auto_checks: e.target.checked })} /> {t("Run them automatically when the agent finishes")}</label>
        <Field label={t("Instructions for the agents")} hint={t("They are added to the project's CLAUDE.md.")}><textarea id="p-notes" rows={3} value={data.instructions} onChange={(e) => set({ instructions: e.target.value })} /></Field>
        <Field label={t("Worktree setup")} hint={t("Command run when each task is created. $BANCO_PROJECT is the project folder. .env and node_modules are already brought over automatically.")}><textarea id="p-setup" className="mono" rows={2} value={data.setup_command} onChange={(e) => set({ setup_command: e.target.value })} /></Field>
        <Field label={t("Interpreter")} hint={t("Run, debug, tests, checks and manage.py run here. In a container, the task's code is mounted in the folder given below.")}><InterpreterSelect id="p-interpreter" project={project} value={data.interpreter} onChange={(interpreter) => set({ interpreter })} /></Field>
        {data.interpreter !== LOCAL && <Field label={t("Python in the container")}><input id="p-python" className="mono" value={data.interpreter_python} onChange={(e) => set({ interpreter_python: e.target.value })} /></Field>}
        <Field label={t("Debugger already listening")} hint={t("Only needed to attach to a process started elsewhere, for example 127.0.0.1:5678 where debugpy --listen 0.0.0.0:5678 is running.")}><input id="p-attach" className="mono" value={data.debug_attach} onChange={(e) => set({ debug_attach: e.target.value })} /></Field>
        <Field label={t("Code folder in the container")}><input id="p-root" className="mono" value={data.debug_remote_root} onChange={(e) => set({ debug_remote_root: e.target.value })} /></Field>
        <div className="row"><button className="primary" disabled={busy}>{t("Save")}</button><button type="button" onClick={() => setRemoving(true)}>{t("Remove from Banco")}</button></div>
      </form>
      {removing && <Confirm busy={busy} title={t("Remove the project?")} text={t("The repository on disk stays as it is.")} action={t("Remove")} onClose={() => setRemoving(false)}
        onYes={() => run(() => api(`projects/${project.id}/`, "DELETE"), t("Project removed.")).then((ok) => { if (ok) { onRemoved(); onClose(); } })} />}
    </Dialog>
  );
}
