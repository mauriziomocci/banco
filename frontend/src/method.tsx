import { t } from "./i18n";
import { useEffect, useRef, useState } from "react";
import { type Task, api, useResource } from "./api";
import { Markdown } from "./preview";
import { Confirm, useAction } from "./ui";

// --- Spec Kit ---------------------------------------------------------------------------
type Step = { name: string; ready: boolean; input: "required" | "optional" };
type Spec = { own: boolean; feature: string; features: string[]; constitution: string; documents: string[]; done: number; total: number; steps: Step[] };
const STEPS: Record<string, [string, string, string]> = {
  specify: [t("Specification"), t("What is needed and why, without talking about technology."), t("Describe the feature: who uses it, what it must achieve")],
  clarify: [t("Clarify"), t("The agent asks you about the ambiguous points."), t("What to focus on (optional)")],
  plan: [t("Technical plan"), t("Architecture, data, API contracts."), t("Technical choices and constraints (optional)")],
  tasks: [t("Tasks"), t("The plan becomes an ordered list of work items."), t("Instructions (optional)")],
  analyze: [t("Check consistency"), t("Compare specification, plan and tasks."), t("Instructions (optional)")],
  implement: [t("Implement"), t("The agent carries out the tasks and ticks them off."), t("For example: phase 1 only")],
  converge: [t("Check what's missing"), t("Compares the code with the specification and adds what remains."), t("Instructions (optional)")],
  checklist: [t("Checklist"), t("Check the quality of the requirements."), t("For example: security, API")],
  constitution: [t("Project principles"), t("Rules that apply to every specification."), t("For example: tests before code, no logic in views")],
};
const MAIN = ["specify", "clarify", "plan", "tasks", "analyze", "implement", "converge"];

export function SpecKit({ task, onOpen, onNew }: { task: Task; onOpen: (path: string) => void; onNew: () => void }) {
  const { busy, run } = useAction();
  const url = `tasks/${task.id}/spec/`;
  const { data, error, reload } = useResource<Spec>(url, (e) => e.type === "task" && e.task === task.id);
  const [step, setStep] = useState("");
  const [text, setText] = useState("");
  const working = task.status === "working" || task.status === "queued";
  if (error) return <pre className="bad">{error}</pre>;
  if (!data) return null;
  const has = (name: string) => data.documents.some((path) => path === `${data.feature}/${name}`);
  const made: Record<string, string> = { specify: "spec.md", plan: "plan.md", tasks: "tasks.md" };
  // The next step to take is the first main one whose document is missing.
  const next = !has("spec.md") ? "specify" : !has("plan.md") ? "plan" : !has("tasks.md") ? "tasks" : data.done < data.total ? "implement" : "converge";
  const start = (name: string) => run(async () => { await api(url, "POST", { step: name, text }); setStep(""); setText(""); await reload(); });
  const row = (name: string) => {
    const [label, hint, placeholder] = STEPS[name], info = data.steps.find((item) => item.name === name)!;
    const open = step === name;
    return (
      <li key={name} className={open ? "open" : ""}><button className="step" aria-expanded={open} disabled={!info.ready} onClick={() => { setStep(open ? "" : name); setText(""); }}>
        <b>{label}</b><small>{hint}</small>{made[name] && has(made[name]) ? <span className="ok">{t("Done")}</span> : name === "implement" && data.total > 0 ? <span className={data.done === data.total ? "ok" : ""}>{t("{0} of {1}", data.done, data.total)}</span> : name === next && !working ? <span className="next">{t("Up next")}</span> : null}</button>
        {open && <form onSubmit={(e) => { e.preventDefault(); void start(name); }}><textarea id={`spec-${name}`} autoFocus rows={name === "specify" ? 5 : 2} aria-label={label} placeholder={placeholder} value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row"><button className="primary" disabled={busy || working || (info.input === "required" && !text.trim())}>{working ? t("The agent is working") : t("Run")}</button></div></form>}</li>);
  };
  return (
    <div className="stack spec">
      {task.in_place && <p className="muted">{t("You are working in your own folder, on the current branch. A new feature is better off in a task, with its own branch.")} <button className="link" onClick={onNew}>{t("New task…")}</button></p>}
      {data.features.length > 1 && <select id="spec-feature" aria-label={t("Specification")} value={data.feature} disabled={busy || working} onChange={(e) => void run(async () => { await api(url, "POST", { feature: e.target.value }); await reload(); })}>{!data.feature && <option value="">{t("Choose a specification")}</option>}{data.features.map((name) => <option key={name} value={name}>{name.replace("specs/", "")}</option>)}</select>}
      <ol className="steps">{MAIN.map(row)}</ol>
      <details><summary>{t("More steps")}</summary><ol className="steps">{["checklist", "constitution"].map(row)}</ol></details>
      {(data.documents.length > 0 || data.constitution) && <><h3>{t("Documents")}</h3><ul className="docs">{[...(data.constitution ? [data.constitution] : []), ...data.documents].map((path) => <li key={path}><button className="link" onClick={() => onOpen(path)}>{path.replace(`${data.feature}/`, "")}</button></li>)}</ul></>}
      <p className="muted">{data.own ? t("Using this project's Spec Kit.") : t("GitHub Spec Kit, included in Banco: the scripts don't end up in the repository, the documents do.")}</p>
    </div>
  );
}

// --- plan ---------------------------------------------------------------------------------
type Note = { quote: string; text: string };

export function Plan({ task, dark, onOpen }: { task: Task; dark: boolean; onOpen: (path: string) => void }) {
  const { busy, run } = useAction();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(task.plan);
  const [notes, setNotes] = useState<Note[]>([]);
  const [quote, setQuote] = useState("");
  const page = useRef<HTMLDivElement>(null);
  const working = task.status === "working" || task.status === "queued";
  useEffect(() => { setDraft(task.plan); }, [task.plan]);
  if (!task.plan_state) return <p className="empty">{t("To get a plan first, create a task and choose “Plan first”.")}</p>;
  if (!task.plan) return <p className="empty">{working ? t("The agent reads the code and prepares the plan. If it has doubts, it asks you in the Agent window.") : t("The plan hasn't arrived yet: ask for it in the Agent window.")}</p>;
  const url = `tasks/${task.id}/plan/`;
  const open = task.plan_state === "draft" && !working;
  const save = () => run(async () => { await api(url, "PUT", { plan: draft }); setEditing(false); }, t("Plan saved."));
  const approve = () => run(async () => { if (draft !== task.plan) await api(url, "PUT", { plan: draft }); await api(url, "POST"); setEditing(false); }, t("Plan approved: the agent is starting."));
  const send = () => run(async () => {
    const lines = notes.map((note) => `- ${note.quote ? `On "${note.quote}": ` : ""}${note.text}`).join("\n");
    await api(`tasks/${task.id}/messages/`, "POST", { text: t("Revise the plan with these comments, then save it again:\n{0}", lines) });
    setNotes([]);
  }, t("Comments sent."));
  return (
    <div className="stack plan">
      <div className="row"><span className={`grow ${task.plan_state === "approved" ? "ok" : ""}`}>{working && task.plan_state !== "approved" ? t("The agent is revising it") : task.plan_state === "approved" ? t("Approved") : t("To approve")}</span>
        {open && (editing ? <><button disabled={busy} onClick={() => void save()}>{t("Save")}</button><button onClick={() => { setDraft(task.plan); setEditing(false); }}>{t("Cancel")}</button></> : <button onClick={() => setEditing(true)}>{t("Edit")}</button>)}
        {open && <button className="primary" disabled={busy || notes.length > 0 || !draft.trim()} title={notes.length ? t("Send or remove the comments first") : ""} onClick={() => void approve()}>{t("Approve and start")}</button>}</div>
      {editing ? <textarea id="plan-text" className="mono" aria-label={t("Plan text")} value={draft} onChange={(e) => setDraft(e.target.value)} />
        : <div ref={page} onMouseUp={() => { const chosen = getSelection()?.toString().trim() ?? ""; if (open && chosen) setQuote(chosen.replace(/\s+/g, " ").slice(0, 200)); }}><Markdown text={task.plan} taskId={task.id} path="PLAN.md" dark={dark} onOpen={onOpen} /></div>}
      {open && !editing && <NoteForm quote={quote} onQuote={setQuote} onAdd={(note) => { setNotes([...notes, note]); setQuote(""); }} />}
      {notes.map((note, index) => <div key={index} className="note">{note.quote && <blockquote>{note.quote}</blockquote>}<p className="plain">{note.text}</p><button className="link" onClick={() => setNotes(notes.filter((_, i) => i !== index))}>{t("Remove")}</button></div>)}
      {notes.length > 0 && <button disabled={busy} onClick={() => void send()}>{notes.length === 1 ? t("Send the comment to the agent") : t("Send {0} comments to the agent", notes.length)}</button>}
    </div>
  );
}

function NoteForm({ quote, onQuote, onAdd }: { quote: string; onQuote: (text: string) => void; onAdd: (note: Note) => void }) {
  const [text, setText] = useState("");
  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); if (text.trim()) { onAdd({ quote, text }); setText(""); } }}>
      {quote && <blockquote>{quote} <button type="button" className="link" onClick={() => onQuote("")}>{t("Remove")}</button></blockquote>}
      <div className="row"><input id="plan-note" className="grow" aria-label={t("Comment on the plan")} placeholder={quote ? t("What to change at this point") : t("Comment on the plan, or select a passage first")} value={text} onChange={(e) => setText(e.target.value)} /><button disabled={!text.trim()}>{t("Add")}</button></div></form>
  );
}

// --- evidence --------------------------------------------------------------------------------
type Item = { id: number; kind: string; title: string; text: string; passed: boolean | null; author: string; moment: "before" | "now" | "between"; image: boolean };
const KIND: Record<string, string> = { command: t("Command"), http: t("Request"), page: t("Page"), debug: t("Debug"), query: t("Query") };
const MOMENT = { before: t("Before the change"), now: t("Current code"), between: t("Outdated code") };

/** All the evidence of a conversation, or `only` the ones of an item, that says `none` when there are none. */
export function EvidenceList({ task, only, none }: { task: { id: number }; only?: number[]; none?: string }) {
  const { busy, run } = useAction();
  const { data, error } = useResource<Item[]>(`tasks/${task.id}/evidence/`, (e) => (e.type === "evidence" || e.type === "task") && e.task === task.id);
  const [removing, setRemoving] = useState<Item | null>(null);
  if (error) return <pre className="bad">{error}</pre>;
  if (!data) return null;
  const list = only ? data.filter((item) => only.includes(item.id)) : data;
  if (!list.length) return <p className={none ? "muted" : "empty"}>{none ?? t("No evidence. The agent saves here the commands, requests, screenshots and debug points it actually ran; you can add your own from the HTTP client.")}</p>;
  return (
    <ul className="rows evidence">
      {[...list].reverse().map((item) => (
        <li key={item.id} className="wrap"><span className="kind-name">{KIND[item.kind]}</span><b className="grow">{item.title}</b>
          {item.passed !== null && <span className={`state ${item.passed ? "passed" : "failed"}`}>{item.passed ? t("Succeeded") : t("Unsuccessful")}</span>}<span className={item.moment === "between" ? "warn" : "muted"}>{MOMENT[item.moment]}</span>
          <button className="link" disabled={busy} onClick={() => setRemoving(item)}>{t("Delete")}</button>
          <details><summary>{t("Details")}</summary>{item.image && <a href={`/api/tasks/${task.id}/evidence/${item.id}/`} target="_blank" rel="noreferrer"><img loading="lazy" src={`/api/tasks/${task.id}/evidence/${item.id}/`} alt={item.title} /></a>}<pre>{item.text}</pre></details></li>))}
      {removing && <Confirm title={t("Delete this evidence?")} text={removing.title} action={t("Delete")} onClose={() => setRemoving(null)} onYes={() => { const { id } = removing; setRemoving(null); void run(() => api(`tasks/${task.id}/evidence/${id}/`, "DELETE")); }} />}
    </ul>
  );
}
