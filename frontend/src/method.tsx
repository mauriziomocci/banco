import { useEffect, useRef, useState } from "react";
import { type Task, api, useResource } from "./api";
import { Markdown } from "./preview";
import { Confirm, useAction } from "./ui";

// --- Spec Kit ---------------------------------------------------------------------------
type Step = { name: string; ready: boolean; input: "required" | "optional" };
type Spec = { own: boolean; feature: string; features: string[]; constitution: string; documents: string[]; done: number; total: number; steps: Step[] };
const STEPS: Record<string, [string, string, string]> = {
  specify: ["Specifica", "Cosa serve e perché, senza parlare di tecnologia.", "Descrivi la funzione: chi la usa, cosa deve ottenere"],
  clarify: ["Chiarisci", "L'agente ti fa domande sui punti ambigui.", "Su cosa concentrarsi (facoltativo)"],
  plan: ["Piano tecnico", "Architettura, dati, contratti delle API.", "Scelte tecniche e vincoli (facoltativo)"],
  tasks: ["Attività", "Il piano diventa un elenco di lavori ordinati.", "Indicazioni (facoltativo)"],
  analyze: ["Controlla la coerenza", "Confronta specifica, piano e attività.", "Indicazioni (facoltativo)"],
  implement: ["Realizza", "L'agente esegue le attività e le spunta.", "Per esempio: solo la fase 1"],
  converge: ["Verifica cosa manca", "Confronta il codice con la specifica e aggiunge ciò che resta.", "Indicazioni (facoltativo)"],
  checklist: ["Lista di controllo", "Verifica la qualità dei requisiti.", "Per esempio: sicurezza, API"],
  constitution: ["Principi del progetto", "Regole che valgono per ogni specifica.", "Per esempio: test prima del codice, niente logica nelle view"],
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
        <b>{label}</b><small>{hint}</small>{made[name] && has(made[name]) ? <span className="ok">Fatto</span> : name === "implement" && data.total > 0 ? <span className={data.done === data.total ? "ok" : ""}>{data.done} di {data.total}</span> : name === next && !working ? <span className="next">Prossimo</span> : null}</button>
        {open && <form onSubmit={(e) => { e.preventDefault(); void start(name); }}><textarea id={`spec-${name}`} autoFocus rows={name === "specify" ? 5 : 2} aria-label={label} placeholder={placeholder} value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row"><button className="primary" disabled={busy || working || (info.input === "required" && !text.trim())}>{working ? "L'agente è al lavoro" : "Esegui"}</button></div></form>}</li>);
  };
  return (
    <div className="stack spec">
      {task.in_place && <p className="muted">Stai lavorando nella tua cartella, sul branch attuale. Per una funzione nuova conviene <button className="link" onClick={onNew}>un task con il suo branch</button>.</p>}
      {data.features.length > 1 && <select id="spec-feature" aria-label="Specifica" value={data.feature} disabled={busy || working} onChange={(e) => void run(async () => { await api(url, "POST", { feature: e.target.value }); await reload(); })}>{!data.feature && <option value="">Scegli una specifica</option>}{data.features.map((name) => <option key={name} value={name}>{name.replace("specs/", "")}</option>)}</select>}
      <ol className="steps">{MAIN.map(row)}</ol>
      <details><summary>Altri passi</summary><ol className="steps">{["checklist", "constitution"].map(row)}</ol></details>
      {(data.documents.length > 0 || data.constitution) && <><h3>Documenti</h3><ul className="docs">{[...(data.constitution ? [data.constitution] : []), ...data.documents].map((path) => <li key={path}><button className="link" onClick={() => onOpen(path)}>{path.replace(`${data.feature}/`, "")}</button></li>)}</ul></>}
      <p className="muted">{data.own ? "Uso lo Spec Kit di questo progetto." : "Spec Kit di GitHub, incluso in Banco: gli script non finiscono nel repository, i documenti sì."}</p>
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
  if (!task.plan_state) return <p className="empty">Per avere prima un piano, crea un task e scegli «Prima un piano».</p>;
  if (!task.plan) return <p className="empty">{working ? "L'agente legge il codice e prepara il piano. Se ha dubbi te li chiede nella finestra Agente." : "Il piano non è ancora arrivato: chiedilo nella finestra Agente."}</p>;
  const url = `tasks/${task.id}/plan/`;
  const open = task.plan_state === "draft" && !working;
  const save = () => run(async () => { await api(url, "PUT", { plan: draft }); setEditing(false); }, "Piano salvato.");
  const approve = () => run(async () => { if (draft !== task.plan) await api(url, "PUT", { plan: draft }); await api(url, "POST"); setEditing(false); }, "Piano approvato: l'agente inizia.");
  const send = () => run(async () => {
    const lines = notes.map((note) => `- ${note.quote ? `On "${note.quote}": ` : ""}${note.text}`).join("\n");
    await api(`tasks/${task.id}/messages/`, "POST", { text: `Rivedi il piano con questi commenti, poi salvalo di nuovo:\n${lines}` });
    setNotes([]);
  }, "Commenti inviati.");
  return (
    <div className="stack plan">
      <div className="row"><span className={`grow ${task.plan_state === "approved" ? "ok" : ""}`}>{working && task.plan_state !== "approved" ? "L'agente lo sta rivedendo" : task.plan_state === "approved" ? "Approvato" : "Da approvare"}</span>
        {open && (editing ? <><button disabled={busy} onClick={() => void save()}>Salva</button><button onClick={() => { setDraft(task.plan); setEditing(false); }}>Annulla</button></> : <button onClick={() => setEditing(true)}>Modifica</button>)}
        {open && <button className="primary" disabled={busy || notes.length > 0 || !draft.trim()} title={notes.length ? "Prima invia o togli i commenti" : ""} onClick={() => void approve()}>Approva e inizia</button>}</div>
      {editing ? <textarea id="plan-text" className="mono" aria-label="Testo del piano" value={draft} onChange={(e) => setDraft(e.target.value)} />
        : <div ref={page} onMouseUp={() => { const chosen = getSelection()?.toString().trim() ?? ""; if (open && chosen) setQuote(chosen.replace(/\s+/g, " ").slice(0, 200)); }}><Markdown text={task.plan} taskId={task.id} path="PLAN.md" dark={dark} onOpen={onOpen} /></div>}
      {open && !editing && <NoteForm quote={quote} onQuote={setQuote} onAdd={(note) => { setNotes([...notes, note]); setQuote(""); }} />}
      {notes.map((note, index) => <div key={index} className="note">{note.quote && <blockquote>{note.quote}</blockquote>}<p className="plain">{note.text}</p><button className="link" onClick={() => setNotes(notes.filter((_, i) => i !== index))}>Togli</button></div>)}
      {notes.length > 0 && <button disabled={busy} onClick={() => void send()}>Invia {notes.length === 1 ? "il commento" : `${notes.length} commenti`} all'agente</button>}
    </div>
  );
}

function NoteForm({ quote, onQuote, onAdd }: { quote: string; onQuote: (text: string) => void; onAdd: (note: Note) => void }) {
  const [text, setText] = useState("");
  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); if (text.trim()) { onAdd({ quote, text }); setText(""); } }}>
      {quote && <blockquote>{quote} <button type="button" className="link" onClick={() => onQuote("")}>Togli</button></blockquote>}
      <div className="row"><input id="plan-note" className="grow" aria-label="Commento al piano" placeholder={quote ? "Cosa cambiare in questo punto" : "Commenta il piano, oppure seleziona prima un punto"} value={text} onChange={(e) => setText(e.target.value)} /><button disabled={!text.trim()}>Aggiungi</button></div></form>
  );
}

// --- evidence --------------------------------------------------------------------------------
type Item = { id: number; kind: string; title: string; text: string; passed: boolean | null; author: string; moment: "before" | "now" | "between"; image: boolean };
const KIND: Record<string, string> = { command: "Comando", http: "Richiesta", page: "Pagina", debug: "Debug", query: "Query" };
const MOMENT = { before: "Prima della modifica", now: "Codice attuale", between: "Codice superato" };

export function EvidenceList({ task }: { task: Task }) {
  const { busy, run } = useAction();
  const { data, error } = useResource<Item[]>(`tasks/${task.id}/evidence/`, (e) => (e.type === "evidence" || e.type === "task") && e.task === task.id);
  const [removing, setRemoving] = useState<Item | null>(null);
  if (error) return <pre className="bad">{error}</pre>;
  if (!data) return null;
  if (!data.length) return <p className="empty">Nessuna prova. L'agente salva qui comandi, richieste, schermate e punti di debug che ha eseguito davvero; puoi aggiungere le tue dal client HTTP.</p>;
  return (
    <ul className="rows evidence">
      {[...data].reverse().map((item) => (
        <li key={item.id} className="wrap"><span className="kind-name">{KIND[item.kind]}</span><b className="grow">{item.title}</b>
          {item.passed !== null && <span className={`state ${item.passed ? "passed" : "failed"}`}>{item.passed ? "Riuscito" : "Fallito"}</span>}<span className={item.moment === "between" ? "warn" : "muted"}>{MOMENT[item.moment]}</span>
          <button className="link" disabled={busy} onClick={() => setRemoving(item)}>Elimina</button>
          <details><summary>Dettagli</summary>{item.image && <a href={`/api/tasks/${task.id}/evidence/${item.id}/`} target="_blank" rel="noreferrer"><img loading="lazy" src={`/api/tasks/${task.id}/evidence/${item.id}/`} alt={item.title} /></a>}<pre>{item.text}</pre></details></li>))}
      {removing && <Confirm title="Eliminare questa prova?" text={removing.title} action="Elimina" onClose={() => setRemoving(null)} onYes={() => { const { id } = removing; setRemoving(null); void run(() => api(`tasks/${task.id}/evidence/${id}/`, "DELETE")); }} />}
    </ul>
  );
}
