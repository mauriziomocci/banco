import { useEffect, useRef, useState } from "react";
import { type Provider, type Task, api, nameOf } from "./api";
import { t } from "./i18n";
import { ContextMenu, type MenuItem } from "./menubar";
import { ModelInput } from "./settings";
import { Dialog, Field } from "./ui";

/** Who answers in this conversation: one button, the models of its connection and the other connections. */
export function ModelMenu({ task, providers, busy, onSave, onConnections }: {
  task: Task; providers: Provider[]; busy: boolean; onSave: (choice: { provider?: number; model: string }) => void; onConnections: () => void;
}) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const [models, setModels] = useState<string[] | null>(null);
  const [error, setError] = useState("");
  const button = useRef<HTMLButtonElement>(null);
  const provider = providers.find((item) => item.id === task.provider);
  const chosen = task.model || provider?.model || "";
  const label = chosen || t("Default model");
  const open = !!at;
  useEffect(() => {
    if (!open || !provider) return;
    let live = true;
    setModels(null); setError("");
    api<string[]>(`providers/${provider.id}/models/`).then((found) => { if (live) setModels(found); }, (reason: Error) => { if (live) setError(reason.message); });
    return () => { live = false; };
  }, [open, provider?.id]);
  const note = (text: string): MenuItem => ({ label: text, off: true, note: true, run: () => undefined });
  const others = providers.filter((item) => item !== provider);
  const items: MenuItem[] = [
    { label: provider?.model ? t("{0} (default)", provider.model) : t("Default model"), on: !task.model, run: () => onSave({ model: "" }) },
    ...error ? [note(error)] : !models ? [note(t("Reading the models…"))] : models.filter((name) => name !== provider?.model).map((name) => ({ label: name, on: name === task.model, run: () => onSave({ model: name }) })),
    { label: t("Other model…"), run: () => setTyped(task.model) },
    ...others.length ? ["-" as const, ...others.map((item) => ({ label: nameOf(item), off: busy, run: () => onSave({ provider: item.id, model: "" }) })),
      note(busy ? t("The connection changes when the work is over.") : t("With another connection, the new model does not remember the conversation."))] : [],
    "-", { label: t("Model connections…"), run: onConnections },
  ];
  return (
    <>
      <button id="task-model" ref={button} aria-haspopup="menu" aria-expanded={open} title={provider && `${label}, ${nameOf(provider)}`} onClick={() => { const { left, top } = button.current!.getBoundingClientRect(); setAt({ x: left, y: top }); }}>{label}</button>
      {at && <ContextMenu at={at} items={items} onClose={() => setAt(null)} />}
      {typed !== null && <Dialog title={t("Other model")} onClose={() => setTyped(null)}>
        <form onSubmit={(e) => { e.preventDefault(); setTyped(null); onSave({ model: typed.trim() }); }}>
          <Field label={t("Name of the model")}><ModelInput id="other-model" provider={provider} value={typed} onChange={setTyped} /></Field>
          <div className="row"><button className="primary">{t("Use")}</button></div>
        </form>
      </Dialog>}
    </>
  );
}
