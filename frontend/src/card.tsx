import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { type Project, type WorkItem, api } from "./api";
import { COLUMNS, PRIORITIES } from "./board";
import { t } from "./i18n";
import { Confirm, Copy, Dialog, Field, Rich, moment, useAction, useStored } from "./ui";

type Text = { title: string; description: string };

/** What is written of an item. It is kept until it is saved, also when its dialog is closed before. */
function Writing({ text, rows, onChange, onSave, children }: { text: Text; rows: number; onChange: (text: Text) => void; onSave: () => void; children: ReactNode }) {
  return (
    <form onSubmit={(event: FormEvent) => { event.preventDefault(); onSave(); }}>
      <Field label={t("Title")}><input required data-first value={text.title} onChange={(event) => onChange({ ...text, title: event.target.value })} /></Field>
      <Field label={t("Description")}><textarea rows={rows} value={text.description} onChange={(event) => onChange({ ...text, description: event.target.value })} /></Field>
      <div className="row">{children}</div>
    </form>
  );
}

/** One line and Enter are enough: the rest can wait. */
export function NewItem({ project, onClose, onDone }: { project: Project; onClose: () => void; onDone: () => void }) {
  const { busy, run } = useAction();
  const empty = { title: "", description: "" };
  const [text, write] = useStored<Text>(`banco-new-item-${project.id}`, empty);
  const save = async () => {
    if (await run(() => api(`projects/${project.id}/backlog/`, "POST", { ...text, state: "todo" }), t("Added in “{0}”.", t("To do")))) { write(empty); onDone(); }
  };
  return <Dialog title={t("New item")} onClose={onClose}><Writing text={text} rows={5} onChange={write} onSave={() => void save()}><button className="primary" disabled={busy}>{t("Create")}</button></Writing></Dialog>;
}

function Choice({ label, value, options, disabled, onChange }: { label: string; value: string; options: [string, string][]; disabled?: boolean; onChange: (value: string) => void }) {
  return <select aria-label={label} disabled={disabled} value={value} onChange={(event) => onChange(event.target.value)}>{options.map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select>;
}

/** An item, open: all of it can be changed here. `gone` when somebody else deleted it. */
export function ItemCard({ project, item, gone, onClose }: { project: Project; item: WorkItem; gone: boolean; onClose: () => void }) {
  const base = `projects/${project.id}/backlog/${item.id}/`;
  const { busy, run } = useAction();
  // On its own: the column does not wait for the priority.
  const ranking = useAction();
  const [draft, write] = useStored<Text | null>(`banco-item-${item.id}`, null);
  // What was being written outlives the item, until who wrote it has seen it.
  const text = gone && draft || item;
  const close = () => { if (gone) write(null); onClose(); };
  const [removing, setRemoving] = useState(false);
  const main = useRef<HTMLDivElement>(null);
  // The button that had the keyboard may be gone with what it did.
  useEffect(() => { if (document.activeElement === document.body) main.current!.querySelector<HTMLElement>("[data-first]")?.focus({ preventScroll: true }); });
  const save = async () => { if (await run(() => api(base, "PATCH", draft))) write(null); };
  const remove = async () => {
    setRemoving(false);
    if (await run(() => api(base, "DELETE"), t("Item deleted."))) { write(null); onClose(); }
  };
  return (
    <Dialog title={item.title} className="work-sheet" onClose={close} head={<><span className="grow" />{!gone && <button className="text" onClick={() => setRemoving(true)}>{t("Delete…")}</button>}</>}>
      <div className="sheet-body">
        <div className="sheet-main" ref={main}>
          {gone && <div className="notice waits" role="status">{t("This item is not on the board any more: somebody deleted it.")}{draft && <> {t("Below is your text, which was not saved: copy it before you close.")}</>}</div>}
          {draft && !gone
            ? <Writing text={draft} rows={9} onChange={write} onSave={() => void save()}><button className="primary" disabled={busy}>{t("Save")}</button><button type="button" onClick={() => write(null)}>{t("Cancel")}</button></Writing>
            : <>
              <div className="headline"><h2 tabIndex={-1} data-first>{text.title}</h2>{gone && draft && <Copy text={`${text.title}\n\n${text.description}`} label={t("Copy your text")} />}{!gone && <button className="text" onClick={() => write({ title: item.title, description: item.description })}>{t("Edit")}</button>}</div>
              <div className="do"><Choice label={t("Column")} options={COLUMNS} disabled={gone} value={item.state} onChange={(state) => void run(() => api(base, "PATCH", { state }))} /></div>
              <section><h3>{t("Description")}</h3>{text.description ? <Rich text={text.description} /> : <p className="muted">{t("None yet.")}</p>}</section></>}
        </div>
        <aside>
          <dl className="facts"><dt>{t("Priority")}</dt><dd><Choice label={t("Priority")} options={PRIORITIES} disabled={gone} value={item.priority} onChange={(priority) => void ranking.run(() => api(base, "PATCH", { priority }))} /></dd></dl>
          <p className="muted">{item.author ? t("Created by {0}, {1}", item.author, moment(item.created_at)) : t("Created {0}", moment(item.created_at))}</p>
        </aside>
      </div>
      {removing && <Confirm title={t("Delete this item?")} text={t("“{0}” is deleted. It cannot be undone.", item.title)} action={t("Delete")} onYes={() => void remove()} onClose={() => setRemoving(false)} />}
    </Dialog>
  );
}
