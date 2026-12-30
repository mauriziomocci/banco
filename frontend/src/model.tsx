import { useRef, useState } from "react";
import { type Provider, type Task, choiceOf, nameOf } from "./api";
import { NONE, remembered } from "./connections";
import { t } from "./i18n";
import { Icon } from "./icons";
import { ContextMenu, type MenuItem } from "./menubar";
import { ModelInput, useModels } from "./settings";
import { Dialog, Field, useStored } from "./ui";

const LEVELS: Record<string, string> = { low: t("Low"), medium: t("Medium"), high: t("High"), xhigh: t("Extra high"), max: t("Maximum") };
type Choice = { provider?: number; model?: string; effort?: string };

/** Who answers in this conversation, and how hard it thinks: one button and its menu. */
export function ModelMenu({ task, providers, busy, onSave, onConnections }: {
  task: Task; providers: Provider[]; busy: boolean; onSave: (choice: Choice) => void; onConnections: () => void;
}) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const [asked, setAsked] = useState(0);
  const [typed, setTyped] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const [, setLast] = useStored("banco-connection", NONE);
  const provider = providers.find((item) => item.id === task.provider);
  const { models, error } = useModels(provider, asked);
  const find = (id: string) => models?.find((item) => item.id === id);
  const usual = provider?.model ?? "";
  const nameOfUsual = find(usual)?.name ?? usual;
  const chosen = find(task.model || usual);
  const label = [chosen?.name || task.model || usual || t("Default model"), LEVELS[task.effort]].filter(Boolean).join(" · ");
  const note = (text: string, id: string): MenuItem => ({ label: text, off: true, note: id, run: () => undefined });
  // A level goes along with the new model only when that one has it.
  const use = (model: string) => { setLast(remembered(providers, task.provider, model)); onSave({ model, ...task.effort && !find(model || usual)?.efforts.includes(task.effort) ? { effort: "" } : {} }); };
  const named = models?.filter((item) => item.id && item.id !== usual && (item.name !== nameOfUsual || item.id === task.model)) ?? [];
  const levels = chosen?.efforts.filter((level) => level in LEVELS) ?? [];
  const others = providers.filter((item) => item !== provider);
  const items: MenuItem[] = [
    { label: nameOfUsual ? t("{0} (default)", nameOfUsual) : t("Default model"), on: !task.model, run: () => use("") },
    ...named.map((item) => ({ label: item.name, on: item.id === task.model, run: () => use(item.id) })),
    ...error ? [note(error, "model-list")] : models ? [] : [note(t("Reading the models…"), "model-list")],
    { label: t("Other model…"), run: () => setTyped(task.model) },
    ...levels.length ? ["-" as const, note(t("Effort: the higher it is, the longer the model thinks and the more it uses."), "model-effort"), { label: t("Default effort"), on: !task.effort, run: () => onSave({ effort: "" }) },
      ...levels.map((level) => ({ label: LEVELS[level], on: level === task.effort, run: () => onSave({ effort: level }) }))] : [],
    ...others.length ? ["-" as const, note(busy ? t("The connection changes when the work is over.") : t("With another connection, the new model gets a handoff of this conversation."), "model-change"),
      ...others.map((item) => ({ label: choiceOf(item), off: busy, told: "model-change", run: () => { setLast(remembered(providers, item.id, "")); onSave({ provider: item.id, model: "" }); } }))] : [],
    "-", { label: t("Model connections…"), run: onConnections },
  ];
  return (
    <>
      <button id="task-model" ref={button} aria-haspopup="menu" aria-expanded={!!at} title={provider && `${label}, ${nameOf(provider)}`} onClick={() => { const { left, top } = button.current!.getBoundingClientRect(); setAt({ x: left, y: top }); setAsked(asked + 1); }}><span>{label}</span><Icon name="chevron" /></button>
      {at && <ContextMenu at={at} items={items} onClose={() => setAt(null)} />}
      {typed !== null && <Dialog title={t("Other model")} onClose={() => setTyped(null)}>
        <form onSubmit={(e) => { e.preventDefault(); setTyped(null); use(typed.trim()); }}>
          <Field label={t("Name of the model")}><ModelInput id="other-model" provider={provider} value={typed} onChange={setTyped} /></Field>
          <div className="row"><button className="primary">{t("Use")}</button></div>
        </form>
      </Dialog>}
    </>
  );
}
