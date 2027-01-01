import { t } from "./i18n";
import { useLayoutEffect, useState, type ReactNode } from "react";
import { api, useResource, type Interpreter, type Project, type RunConfig } from "./api";
import { Icon } from "./icons";
import { keys } from "./keys";
import { Dialog, explains, Field, Problem, useAction } from "./ui";
import { type Edited, withChanges } from "./saving";

export const LOCAL = "local";

/** The interpreter names, plus the one in use when it is an image nobody lists. */
export function InterpreterSelect({ id, project, value, inherit = false, onChange }: { id: string; project: Project; value: string; inherit?: boolean; onChange: (value: string) => void }) {
  const { data } = useResource<Interpreter[]>(`projects/${project.id}/interpreters/`, () => false);
  const image = value.startsWith("image:");
  const known = data ?? [{ id: LOCAL, name: t("This machine") }];
  return (
    <>
      <select id={id} value={image ? "image:" : value} onChange={(e) => onChange(e.target.value)}>
        {inherit && <option value="">{t("Same as project")}</option>}
        {known.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        {value && !image && !known.some((item) => item.id === value) && <option value={value}>{value.replace("compose:", t("Compose, service "))}</option>}
        <option value="image:">{t("Docker image…")}</option>
      </select>
      {image && <input id={`${id}-image`} className="mono" required aria-label={t("Docker image")} placeholder="ticketing-api:dev" value={value.slice(6)} onChange={(e) => onChange(`image:${e.target.value.trim()}`)} />}
    </>
  );
}

/** The button that leads to a container of the project, when the text says to choose one. */
function ToContainer({ projectId, text, main, onChoose }: { projectId: number; text: string; main: boolean; onChoose: () => void }) {
  const { data } = useResource<Interpreter[]>(`projects/${projectId}/interpreters/`, () => false);
  const services = data?.filter((item) => item.id.startsWith("compose:")).map((item) => `\`${item.id.slice(8)}\``);
  // As the text lists them: a service can have the name of a package that is missing.
  return services?.length && text.includes(`: ${services.join(", ")}.`) ? <button className={main ? "primary" : ""} onClick={onChoose}>{t("Choose where it runs")}</button> : null;
}

/** Why the project does not answer, and the way on: the main button only where it has a `foot`. The places are read again when the reason changes. `children` are the other buttons. */
export function Lacking({ projectId, text, onChoose, foot = "", children }: { projectId: number; text: string; onChoose: () => void; foot?: string; children?: ReactNode }) {
  return <>
    {text && <Problem text={text} />}
    <div className={`row ${foot}`}>{explains(text) && <ToContainer key={text} projectId={projectId} text={text} main={!!foot} onChoose={onChoose} />}{children}</div>
  </>;
}

/** The project lacks something to run: what, and the two ways to have it. */
export function CannotStart({ onClose, ...lacking }: { projectId: number; text: string; onChoose: () => void; onClose: () => void }) {
  return <Dialog title={t("The project cannot start yet")} onClose={onClose}><Lacking {...lacking} foot="foot" /></Dialog>;
}

/** Python always; other commands when the first word tells that it is Node or Java. The server checks again. */
export const debuggable = (config?: RunConfig) => !config || config.type === "python" || /^(host:\s*)?(\S*\/)?(node|npm|npx|yarn|pnpm|tsx|ts-node|vite|next|jest|java|mvnw?|gradlew?)(\s|$)/.test(config.command);

const NEW: RunConfig = { name: "", type: "python", command: "", interpreter: "" };

export function RunConfigs({ project, selected, onPlace, onSaved, onClose }: { project: Project; selected: string; /** For who comes to choose where it runs. */ onPlace: boolean; onSaved: (name: string) => void; onClose: () => void }) {
  const { busy, run } = useAction();
  // After the dialog, which puts the keyboard in its first field.
  useLayoutEffect(() => { if (onPlace) document.getElementById("c-where")?.focus(); }, []);
  const [opened] = useState(project.run_configs);
  const [items, setItems] = useState<Edited<RunConfig>[]>(() => opened.length ? opened.map((config, was) => ({ ...config, was })) : [{ ...NEW, name: t("Launch") }]);
  const [index, setIndex] = useState(Math.max(project.run_configs.findIndex((item) => item.name === selected), 0));
  const item = items[index];
  const set = (values: Partial<RunConfig>) => setItems(items.map((old, at) => at === index ? { ...old, ...values } : old));
  const add = (value: Edited<RunConfig>) => { setItems([...items, { ...value, was: undefined }]); setIndex(items.length); };
  const save = async () => {
    // Another window may have changed the list: what was done here goes on top of the list as it is now.
    const write = async () => {
      const { run_configs: now } = await api<Project>(`projects/${project.id}/`);
      await api(`projects/${project.id}/`, "PATCH", { run_configs: withChanges(opened, items, now) });
    };
    if (await run(write)) onSaved(item?.name ?? "");
  };
  return (
    <Dialog title={t("Run configurations")} onClose={onClose}>
      <form className="configs" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="list">{items.map((config, at) => <button key={at} type="button" aria-current={at === index || undefined} onClick={() => setIndex(at)}>{config.name || t("Unnamed")}</button>)}
          <button type="button" className="text" onClick={() => add({ ...NEW, name: t("New") })}>{t("Add")}</button></div>
        {item ? <div className="stack">
          <Field label={t("Name")}><input id="c-name" required maxLength={80} value={item.name} onChange={(e) => set({ name: e.target.value })} /></Field>
          <Field label={t("Type")}><select id="c-type" value={item.type} onChange={(e) => set({ type: e.target.value as RunConfig["type"] })}><option value="python">{t("Python, with debugging")}</option><option value="shell">{t("Command (npm, Maven, Docker…), with debugging for Node and Java")}</option></select></Field>
          <Field label={t("Command")} hint={item.type === "python" ? t("What you would type after python.") : t("To run it on this machine even with a containerized interpreter, start with host:")}><input id="c-command" className="mono" required placeholder={item.type === "python" ? "manage.py runserver --noreload 0.0.0.0:8000" : t("npm run dev")} value={item.command} onChange={(e) => set({ command: e.target.value })} /></Field>
          <Field label={t("Runs on")}><InterpreterSelect id="c-where" inherit project={project} value={item.interpreter} onChange={(interpreter) => set({ interpreter })} /></Field>
          <div className="row"><button type="button" onClick={() => add({ ...item, name: t("{0} (copy)", item.name) })}>{t("Duplicate")}</button><button type="button" onClick={() => { setItems(items.filter((_, at) => at !== index)); setIndex(Math.max(index - 1, 0)); }}>{t("Delete")}</button></div>
        </div> : <p className="empty">{t("No configurations")}</p>}
        <div className="row foot"><button className="primary" disabled={busy}>{t("Save")}</button></div>
      </form>
    </Dialog>
  );
}

/** What runs, and its two buttons. While something is being debugged, the way to stop it takes the place of the way to start it. */
export function RunControls({ project, config, busy, debugging, onPick, onEdit, onStart, onDebug, onStop }: {
  project: Project; config?: RunConfig; busy: boolean; debugging: boolean; onPick: (name: string) => void; onEdit: () => void; onStart: () => void; onDebug: () => void; onStop: () => void;
}) {
  return <>
    <select id="run-config" aria-label={t("Run configuration")} title={config?.command} value={config?.name ?? ""} onChange={(e) => e.target.value === "\n" ? onEdit() : onPick(e.target.value)}>
      {!config && <option value="">{t("No configurations")}</option>}{project.run_configs.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}<option value={"\n"}>{t("Edit configurations…")}</option></select>
    {/* Not "disabled": the keyboard would leave it, and not come back after a dialog. */}<button className="icon go" title={t("Run ({0})", keys("⇧F10"))} aria-label={t("Run")} aria-disabled={busy} onClick={busy ? undefined : onStart}><Icon name="play" /></button>
    {debugging ? <button className="icon halt" title={t("Stop ({0})", keys("⌘F2"))} aria-label={t("Stop")} onClick={onStop}><Icon name="stop" /></button>
      : <button className="icon go" title={debuggable(config) ? t("Debug ({0})", keys("⇧F9")) : t("Debugging is available for Python, Node and Java")} aria-label={t("Debug")} disabled={!debuggable(config)} aria-disabled={busy} onClick={busy ? undefined : onDebug}><Icon name="bug" /></button>}
  </>;
}
