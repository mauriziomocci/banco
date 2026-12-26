import { autocompletion, closeBrackets, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { PostgreSQL, SQLite, sql } from "@codemirror/lang-sql";
import { bracketMatching, defaultHighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorState, Prec } from "@codemirror/state";
import { oneDarkHighlightStyle } from "@codemirror/theme-one-dark";
import { EditorView, drawSelection, highlightActiveLine, keymap, lineNumbers } from "@codemirror/view";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { Icon } from "./icons";
import { keys } from "./keys";
import { Diagram } from "./preview";
import { Confirm, Dialog, Field, useAction } from "./ui";

type Connection = { key: string; name: string; engine: "postgres" | "sqlite"; database: string; host: string; port: number; user: string; writable: boolean; production: boolean; origin: "django" | "saved" };
type Column = { name: string; type: string; null: boolean; pk: boolean; fk: string };
type Table = { schema: string; name: string; kind: "table" | "view"; rows: number; columns: Column[]; indexes: { name: string; text: string }[] };
type Cell = string | number | boolean | null;
type Result = { statement: string; columns: string[]; rows: Cell[][]; more?: boolean; total?: number; count?: number; ms: number };
type Answer = { results: Result[]; pending: string; sql?: string };
type View = { schema: string; table: string; where: string; order: string; descending: boolean; offset: number };

const quoted = (name: string) => /^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${name.replaceAll('"', '""')}"`;
const literal = (value: Cell) => value === null ? "NULL" : typeof value === "string" ? `'${value.replaceAll("'", "''")}'` : String(value);
const full = (table: Table) => table.schema === "main" || table.schema === "public" ? quoted(table.name) : `${quoted(table.schema)}.${quoted(table.name)}`;

function Console({ value, dark, tables, engine, onRun, onChange }: { value: { text: string }; dark: boolean; tables: Table[]; engine: string; onRun: (text: string) => void; onChange: (text: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef({ onRun, onChange });
  latest.current = { onRun, onChange };
  const parts = useRef({ language: new Compartment(), theme: new Compartment() });
  const language = () => sql({ dialect: engine === "sqlite" ? SQLite : PostgreSQL, upperCaseKeywords: false,
    schema: Object.fromEntries(tables.map((table) => [table.schema === "main" || table.schema === "public" ? table.name : `${table.schema}.${table.name}`, table.columns.map((column) => column.name)])) });
  const theme = () => [syntaxHighlighting(dark ? oneDarkHighlightStyle : defaultHighlightStyle), EditorView.theme({}, { dark })];
  useEffect(() => {
    const run = (editor: EditorView) => {
      const { from, to } = editor.state.selection.main;
      latest.current.onRun(from === to ? editor.state.doc.toString() : editor.state.sliceDoc(from, to));
      return true;
    };
    view.current = new EditorView({ parent: host.current!, state: EditorState.create({ doc: value.text, extensions: [
      lineNumbers(), history(), drawSelection(), bracketMatching(), closeBrackets(), highlightActiveLine(), autocompletion(), EditorView.lineWrapping,
      parts.current.language.of(language()), parts.current.theme.of(theme()),
      Prec.highest(keymap.of([{ key: "Mod-Enter", run }])), keymap.of([indentWithTab, ...completionKeymap, ...defaultKeymap, ...historyKeymap]),
      EditorView.updateListener.of((update) => { if (update.docChanged) latest.current.onChange(update.state.doc.toString()); }),
      EditorView.contentAttributes.of({ "aria-label": "Query SQL" }),
    ] }) });
    return () => view.current!.destroy();
  }, []);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.language.reconfigure(language()) }); }, [tables, engine]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.theme.reconfigure(theme()) }); }, [dark]);
  useEffect(() => { const editor = view.current!; if (editor.state.doc.toString() !== value.text) editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value.text } }); }, [value]);
  return <div className="sql" ref={host} />;
}

function Grid({ result, view, onOrder, onEdit }: { result: Result; view: View | null; onOrder: (column: string) => void; onEdit?: (row: Cell[], column: number) => void }) {
  if (!result.columns.length) return <p className="empty">{result.count !== undefined && result.count >= 0 ? result.count === 1 ? "1 riga modificata" : `${result.count} righe modificate` : "Eseguita"}, {result.ms} ms</p>;
  return (
    <div className="grid"><table><thead><tr>{result.columns.map((column, index) => <th key={index}>{view ? <button onClick={() => onOrder(column)}>{column}{view.order === column && (view.descending ? " ↓" : " ↑")}</button> : column}</th>)}</tr></thead>
      <tbody>{result.rows.map((row, at) => <tr key={at}>{row.map((value, index) => <td key={index} className={value === null ? "null" : typeof value === "number" ? "number" : ""} title={typeof value === "string" && value.length > 40 ? value : undefined} onDoubleClick={() => onEdit?.(row, index)}>{value === null ? "NULL" : String(value)}</td>)}</tr>)}</tbody></table>
      {!result.rows.length && <p className="empty">Nessuna riga</p>}</div>
  );
}

const BLANK = { connection: "", name: "", engine: "postgres", host: "localhost", port: 5432, user: "", password: "", database: "" };

export function DatabaseWindow({ taskId, dark, onAsk }: { taskId: number; dark: boolean; onAsk: (text: string) => void }) {
  const { busy, run } = useAction();
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [problem, setProblem] = useState("");
  const [key, setKey] = useState(() => localStorage.getItem(`banco-db-${taskId}`) ?? "");
  const [tables, setTables] = useState<Table[]>([]);
  const [filter, setFilter] = useState("");
  const [text, setText] = useState(() => ({ text: localStorage.getItem(`banco-sql-${taskId}`) ?? "" }));
  const current = useRef(text.text);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [view, setView] = useState<View | null>(null);
  const [form, setForm] = useState<typeof BLANK | null>(null);
  const [confirming, setConfirming] = useState<"write" | "remove" | null>(null);
  const [typed, setTyped] = useState("");
  const [diagram, setDiagram] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const url = `tasks/${taskId}/databases/`;
  const send = <T,>(action: string, values: object = {}) => api<T>(url, "POST", { action, connection: key, ...values });
  const active = connections?.find((item) => item.key === key);
  const take = (data: { connections: Connection[]; problem: string }) => {
    setConnections(data.connections); setProblem(data.problem);
    if (!data.connections.some((item) => item.key === key)) setKey(data.connections[0]?.key ?? "");
  };
  useEffect(() => { void run(async () => take(await api(url))); }, [taskId]);
  const loadSchema = () => run(async () => setTables(await send<Table[]>("schema")));
  useEffect(() => { setTables([]); setView(null); if (!key || !connections) return; localStorage.setItem(`banco-db-${taskId}`, key); void loadSchema(); }, [key, connections === null]);
  const write = (value: string) => { current.current = value; localStorage.setItem(`banco-sql-${taskId}`, value); };
  const settle = async (name: "commit" | "rollback") => { await run(() => api(url, "POST", { action: name, token: answer!.pending }), name === "commit" ? "Modifiche salvate nel database." : "Modifiche annullate."); setAnswer((old) => old && { ...old, pending: "" }); };
  const execute = (query: string) => {
    if (answer?.pending) return;
    const id = crypto.randomUUID();
    setView(null); setToken(id);
    void run(async () => setAnswer(await send<Answer>("run", { sql: query, token: id }))).finally(() => setToken(""));
  };
  const show = (next: View) => { if (answer?.pending) return; setView(next); void run(async () => { const found = await send<Answer>("table", next); setAnswer(found); }); };
  const save = () => run(async () => { take(await api(url, "POST", { action: "save", ...form })); setForm(null); }, "Connessione salvata.");
  const setWritable = (writable: boolean) => run(async () => { take(await send("write", { writable, confirm: typed })); setConfirming(null); setTyped(""); });
  const table = view && tables.find((item) => item.schema === view.schema && item.name === view.table);
  // A changed cell becomes a query to look at, not a silent write.
  const edit = (row: Cell[], index: number) => {
    const primary = table?.columns.filter((column) => column.pk) ?? [];
    if (!table || !primary.length) return;
    const where = primary.map((column) => `${quoted(column.name)} = ${literal(row[table.columns.findIndex((item) => item.name === column.name)])}`).join(" AND ");
    setText({ text: `UPDATE ${full(table)}\nSET ${quoted(table.columns[index].name)} = ${literal(row[index])}\nWHERE ${where};` });
  };
  const exportCsv = () => run(async () => {
    const { csv } = await send<{ csv: string }>("csv", { sql: view ? answer!.sql!.replace(/\nLIMIT \d+ OFFSET \d+$/, "") : answer!.results.at(-1)!.statement.length < 300 ? answer!.results.at(-1)!.statement : current.current });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([`\ufeff${csv}`], { type: "text/csv" }));
    link.download = `${view?.table ?? "query"}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  });
  const shown = tables.filter((item) => `${item.schema}.${item.name}`.toLowerCase().includes(filter.toLowerCase()));
  const draw = () => {
    const chosen = shown.filter((item) => item.kind === "table").slice(0, 40);
    const id = (name: string) => name.replace(/\W/g, "_");
    const names = new Set(chosen.map((item) => `${item.schema}.${item.name}`));
    setDiagram(["erDiagram", ...chosen.map((item) => `  ${id(item.name)} {\n${item.columns.map((column) => `    ${column.type.replace(/\W+/g, "_").replace(/_$/, "")} ${id(column.name)}${column.pk ? " PK" : column.fk ? " FK" : ""}`).join("\n")}\n  }`),
      ...chosen.flatMap((item) => item.columns.filter((column) => column.fk && names.has(column.fk.split(".").slice(0, 2).join("."))).map((column) => `  ${id(column.fk.split(".")[1])} ||--o{ ${id(item.name)} : ${id(column.name)}`))].join("\n"));
  };
  const describe = () => `Schema del database ${active!.name} (${active!.engine}):\n${shown.slice(0, 60).map((item) => `- ${full(item)}(${item.columns.map((column) => `${column.name} ${column.type}${column.pk ? " pk" : ""}${column.fk ? ` -> ${column.fk}` : ""}`).join(", ")})`).join("\n")}\n\n`;
  const schemas = useMemo(() => [...new Set(shown.map((item) => item.schema))], [shown]);
  return (
    <div className="database">
      <div className="db-side">
        <div className="row"><select id="db-connection" className="grow" aria-label="Connessione" value={key} onChange={(e) => setKey(e.target.value)}>{!connections?.length && <option value="">Nessuna connessione</option>}{connections?.map((item) => <option key={item.key} value={item.key}>{item.name}</option>)}</select>
          <button className="icon" title="Aggiungi connessione" aria-label="Aggiungi connessione" onClick={() => setForm(BLANK)}><Icon name="plus" /></button><button className="icon" title="Aggiorna lo schema" aria-label="Aggiorna lo schema" disabled={busy || !key} onClick={() => void loadSchema()}><Icon name="refresh" /></button></div>
        {active && <div className="row db-state">{active.production && <span className="production">Produzione</span>}<label className="check"><input id="db-write" type="checkbox" checked={active.writable} onChange={(e) => e.target.checked ? active.production ? setConfirming("write") : void setWritable(true) : void setWritable(false)} /> Scrittura</label>
          {active.origin === "saved" && <><button className="link" onClick={() => setForm({ ...BLANK, ...active, connection: active.key })}>Modifica</button><button className="link" onClick={() => setConfirming("remove")}>Elimina</button></>}</div>}
        {problem && <details className="warn"><summary>I database di Django non si leggono</summary><pre className="bad">{problem}</pre></details>}
        <input id="db-filter" aria-label="Filtra le tabelle" placeholder="Filtra le tabelle" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <div className="db-tables">{schemas.map((name) => <div key={name}>{schemas.length > 1 && <b>{name}</b>}{shown.filter((item) => item.schema === name).map((item) => (
          <details key={item.name}><summary onDoubleClick={() => show({ schema: item.schema, table: item.name, where: "", order: "", descending: false, offset: 0 })}><span className={item.kind === "view" ? "muted" : ""}>{item.name}</span>{item.rows > 0 && <small>{item.rows.toLocaleString("it-IT")}</small>}
            <button className="link" onClick={(e) => { e.preventDefault(); show({ schema: item.schema, table: item.name, where: "", order: "", descending: false, offset: 0 }); }}>Dati</button></summary>
            <ul>{item.columns.map((column) => <li key={column.name} title={column.fk ? `Riferimento a ${column.fk}` : undefined}>{column.pk ? <b>{column.name}</b> : column.name} <small>{column.type}{column.null ? "" : " not null"}{column.fk && ` → ${column.fk.split(".").slice(1).join(".")}`}</small></li>)}{item.indexes.map((index) => <li key={index.name} title={index.text}><small>indice {index.name}</small></li>)}</ul></details>))}</div>)}
          {key && !busy && !shown.length && <p className="empty">Nessuna tabella</p>}</div>
        <div className="row"><button disabled={!shown.length} onClick={draw}>Diagramma</button><button disabled={!shown.length} title="Prepara una richiesta con lo schema, senza dati" onClick={() => onAsk(describe())}>All'agente</button></div>
      </div>
      <div className="db-main">
        <Console value={text} dark={dark} tables={tables} engine={active?.engine ?? "postgres"} onRun={execute} onChange={write} />
        <div className="row db-tools"><button className="primary" disabled={busy || !key || !!answer?.pending} onClick={() => execute(current.current)} title={`${keys("⌘↩")}. Con una selezione esegue solo quella`}>Esegui</button>
          <button disabled={busy || !key || !!answer?.pending} onClick={() => execute(`EXPLAIN ${active?.engine === "sqlite" ? "QUERY PLAN " : "(ANALYZE, BUFFERS) "}${current.current}`)}>Explain</button>
          {token && <button onClick={() => void api(url, "POST", { action: "cancel", token })}>Interrompi</button>}
          {view && <form className="row grow" onSubmit={(e) => { e.preventDefault(); show({ ...view, offset: 0 }); }}><code>{view.table}</code><input id="db-where" className="mono grow" aria-label="Condizione" placeholder="WHERE, per esempio id > 100" value={view.where} onChange={(e) => setView({ ...view, where: e.target.value })} />
            <button type="button" disabled={busy || !view.offset} onClick={() => show({ ...view, offset: Math.max(view.offset - 200, 0) })}>Precedenti</button><button type="button" disabled={busy || (answer?.results[0]?.rows.length ?? 0) < 200} onClick={() => show({ ...view, offset: view.offset + 200 })}>Successive</button></form>}
          {answer && !!answer.results.at(-1)?.columns.length && <button disabled={busy} onClick={() => void exportCsv()}>CSV</button>}</div>
        {answer?.pending && <div className="notice pending"><span className="grow">Le modifiche non sono ancora salvate. Tra 5 minuti si annullano da sole.</span><button onClick={() => void settle("rollback")}>Annulla</button><button className="primary" onClick={() => void settle("commit")}>Salva nel database</button></div>}
        <div className="db-results">{answer?.results.map((result, index) => <section key={index}>{(answer.results.length > 1 || !view) && <p className="muted"><code>{result.statement.split("\n")[0].slice(0, 120)}</code> {result.columns.length > 0 && `${result.more ? "prime " : ""}${result.rows.length} righe${result.more && result.total! > 0 ? ` di ${result.total!.toLocaleString("it-IT")}` : ""}, ${result.ms} ms`}</p>}
          <Grid result={result} view={view} onOrder={(column) => view && show({ ...view, order: column, descending: view.order === column && !view.descending, offset: 0 })} onEdit={view ? edit : undefined} /></section>)}</div>
      </div>
      {form && <Dialog title={form.connection ? "Modifica connessione" : "Nuova connessione"} onClose={() => setForm(null)}><form onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <Field label="Nome"><input id="db-name" required autoFocus value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="Tipo"><select id="db-engine" value={form.engine} onChange={(e) => setForm({ ...form, engine: e.target.value })}><option value="postgres">PostgreSQL</option><option value="sqlite">SQLite</option></select></Field>
        {form.engine === "postgres" && <><div className="cols"><Field label="Host"><input id="db-host" className="mono" value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} /></Field><Field label="Porta"><input id="db-port" type="number" value={form.port} onChange={(e) => setForm({ ...form, port: Number(e.target.value) })} /></Field></div>
          <div className="cols"><Field label="Utente"><input id="db-user" autoComplete="off" value={form.user} onChange={(e) => setForm({ ...form, user: e.target.value })} /></Field><Field label="Password" hint={form.connection ? "Lasciala vuota per non cambiarla. Se cambi server va riscritta." : "Resta in un file leggibile solo da te."}><input id="db-password" type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></Field></div></>}
        <Field label={form.engine === "sqlite" ? "File" : "Database"} hint={form.engine === "sqlite" ? "Percorso nel progetto, oppure completo." : undefined}><input id="db-database" className="mono" required value={form.database} onChange={(e) => setForm({ ...form, database: e.target.value })} /></Field>
        <div className="row"><button className="primary" disabled={busy}>Salva</button></div></form></Dialog>}
      {confirming === "write" && <Dialog title="Scrivere in produzione?" onClose={() => setConfirming(null)}><form onSubmit={(e) => { e.preventDefault(); void setWritable(true); }}><p><span className="production">{active!.name}</span> sembra un database di produzione. Ogni modifica dovrà comunque essere confermata.</p><Field label={`Per continuare scrivi ${active!.name}`}><input id="db-confirm" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} /></Field><div className="row"><button className="danger" disabled={typed !== active!.name}>Permetti la scrittura</button></div></form></Dialog>}
      {confirming === "remove" && <Confirm title="Eliminare la connessione?" text={`${active!.name} viene tolta da Banco. Il database resta com'è.`} action="Elimina" onClose={() => setConfirming(null)} onYes={() => { setConfirming(null); void run(async () => take(await send("remove"))); }} />}
      {diagram && <Dialog title="Diagramma del database" onClose={() => setDiagram(null)}><div className="er"><Diagram source={diagram} dark={dark} /></div>{shown.length > 40 && <p className="muted">Prime 40 tabelle: usa il filtro per scegliere le altre.</p>}<div className="row"><button onClick={() => void navigator.clipboard.writeText(`\`\`\`mermaid\n${diagram}\n\`\`\`\n`)}>Copia per Markdown</button></div></Dialog>}
    </div>
  );
}
