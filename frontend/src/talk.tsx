import { useState } from "react";
import { type AgentSpec, type Provider, type Task, type TaskItem, api, titleOf } from "./api";
import { t } from "./i18n";
import { Icon } from "./icons";
import { ContextMenu, type MenuItem } from "./menubar";
import { Plan, SpecKit } from "./method";
import { ModelMenu } from "./model";
import { Agents, Conversation } from "./review";
import { type Right, TITLES } from "./strip";
import { Window, useAction } from "./ui";

export const MODES: Record<string, string> = { acceptEdits: t("Edits the files"), default: t("Always asks"), plan: t("Prepares only the plan") };
export const MODE_NOTES: Record<string, string> = { acceptEdits: t("Edits the files without asking, and asks before commands"), default: t("Asks before changes and commands"), plan: t("Reads and prepares a plan, and changes nothing") };

const ACTIONS: [string, string][] = [
  [t("Explain this"), t("Explain to me how {file} works: purpose, flow and delicate points. Do not change anything.")],
  [t("Write tests"), t("Write the missing tests for {file}, including edge cases and errors. Run them.")],
  [t("Document"), t("Write the documentation of {file} in docs/, in Markdown, with real usage examples and a Mermaid diagram where it helps.")],
  [t("Draw the architecture"), t("Create docs/architecture.md with Mermaid diagrams of the project's real architecture: components, request flow and data model. Derive them from the code, without making anything up.")],
  [t("Update the README"), t("Update the README: installation, configuration, commands and environment variables. Check every command against the code.")],
  [t("Set up Docker"), t("Create or improve the Dockerfile and compose.yaml: multi-stage build, non-root user, healthcheck and dependencies between services.")],
  [t("Set up Kubernetes"), t("Create the Kubernetes manifests in k8s/: Deployment with probes, resources and securityContext, Service, ConfigMap and, where needed, Ingress. No plain-text secrets. Do not apply them to the cluster.")],
];

type Props = {
  task: Task; tasks: TaskItem[]; providers: Provider[]; agents: AgentSpec[]; dark: boolean; shown: Right; onShow: (next: Right | null) => void;
  /** Whether it takes the place of the editor; undefined when there is no editor to take the place of. */
  wide?: boolean; onWide: (wide: boolean) => void;
  draft: string; setDraft: (text: string | ((old: string) => string)) => void; file: string;
  files: string[]; onAsk: (text: string) => void; onOpen: (path: string, line?: number) => void; onPick: (id: number) => void; onNew: () => void; onConnections: () => void;
};

/** What the agent is doing apart from talking: a click opens its window. */
function Aside({ task, onShow }: Pick<Props, "task" | "onShow">) {
  const active = task.agents.filter((agent) => agent.status === "running").length;
  if (task.plan_state === "draft") return <button className="text" onClick={() => onShow("plan")}>{t("Plan to approve")}</button>;
  return active > 0 && <button className="text" onClick={() => onShow("team")}>{active === 1 ? t("1 subagent at work") : t("{0} subagents at work", active)}</button>;
}

/** The conversation, with its title above and everything it needs around the text one writes. The plan, the subagents and Spec Kit take its place. */
export function Talk(props: Props) {
  const { task, tasks, providers, agents, dark, shown, onShow, wide, onWide, draft, setDraft, file, files, onAsk, onOpen, onPick, onNew, onConnections } = props;
  const { busy, run } = useAction();
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const hide = () => onShow(null);
  if (shown !== "agent") {
    const head = <><button className="icon back" title={t("Back to the conversation")} aria-label={t("Back to the conversation")} onClick={() => onShow("agent")}><Icon name="chevron" /></button><h2>{TITLES[shown]}</h2></>;
    return (
      <Window title={TITLES[shown]} className="right" head={head} onHide={hide}><div className="window-body">
        {shown === "spec" ? <SpecKit task={task} onOpen={onOpen} onNew={onNew} /> : shown === "plan" ? <Plan key={task.plan_state} task={task} dark={dark} onOpen={onOpen} /> : <Agents task={task} available={agents} />}
      </div></Window>);
  }
  const update = (body: object) => run(() => api(`tasks/${task.id}/`, "PATCH", body));
  const others: MenuItem[] = (["plan", "team", "spec"] as const).map((key) => ({ label: TITLES[key], ...key === "spec" && { keys: "⌘4" }, run: () => onShow(key) }));
  const head = <select id="task" aria-label={t("Task")} title={titleOf(task)} value={task.id} onChange={(e) => onPick(Number(e.target.value))}>{tasks.map((item) => <option key={item.id} value={item.id}>{titleOf(item)}</option>)}</select>;
  const extra = <>
    <button className="icon" title={t("New task")} aria-label={t("New task")} onClick={onNew}><Icon name="plus" /></button>
    <button className="icon" aria-haspopup="menu" aria-expanded={!!at} title={t("Plan, subagents and Spec Kit")} aria-label={t("Plan, subagents and Spec Kit")} onClick={(event) => { const { left, bottom } = event.currentTarget.getBoundingClientRect(); setAt({ x: left, y: bottom }); }}><Icon name="dots" /></button>
    {wide !== undefined && <button className="icon expand" title={wide ? t("Move back to the side") : t("Expand")} aria-label={t("Expand the conversation")} aria-pressed={wide} onClick={() => onWide(!wide)}><Icon name="expand" /></button>}</>;
  return (
    <Window title={TITLES.agent} className="right" head={head} extra={extra} onHide={hide}>
      <Conversation task={task} files={files} onOpen={onOpen} text={draft} setText={setDraft} aside={<Aside task={task} onShow={onShow} />} quick={
        <select id="quick-actions" aria-label={t("Quick actions")} title={t("Quick actions")} value="" onChange={(e) => onAsk(e.target.value.replaceAll("{file}", file || t("the project")))}><option value="">+</option>{ACTIONS.map(([label, text]) => <option key={label} value={text}>{label}</option>)}</select>} controls={<>
        <ModelMenu key={task.provider} task={task} providers={providers} busy={busy || task.status === "working" || task.status === "queued"} onSave={update} onConnections={onConnections} />
        <select id="task-mode" aria-label={t("Permissions")} title={MODE_NOTES[task.permission_mode]} value={task.permission_mode} disabled={busy} onChange={(e) => update({ permission_mode: e.target.value })}>{Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></>} />
      {at && <ContextMenu at={at} onClose={() => setAt(null)} items={others} />}
    </Window>
  );
}
