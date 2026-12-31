import { language, t } from "./i18n";
import { autocompletion, closeBrackets, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { PostgreSQL, SQLite, sql } from "@codemirror/lang-sql";
import { bracketMatching } from "@codemirror/language";
import { Compartment, EditorState, Prec } from "@codemirror/state";
import { EditorView, drawSelection, highlightActiveLine, keymap, lineNumbers } from "@codemirror/view";
import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { type ApiError, api } from "./api";
import { codeColours } from "./highlight";
import { Icon } from "./icons";
import { keys } from "./keys";
import { Diagram } from "./preview";
import { Lacking } from "./run";
import { type Cell, PENDING_MS, type Result, type Table, changeOf, full, rowsOf } from "./sql";
import { Confirm, Dialog, Field, Notice, store, stored, useAction } from "./ui";

type Connection = { key: string; name: string; engine: "postgres" | "sqlite"; database: string; host: string; port: number; user: string; writable: boolean; production: boolean; origin: "django" | "saved" };
type Answer = { results: Result[]; pending: string; sql: string };
type View = { schema: string; table: string; where: string; order: string; descending: boolean; offset: number };

function Console({ value, dark, tables, engine, onRun, onChange }: { value: { text: string }; dark: boolean; tables: Table[]; engine: string; onRun: (text: string) => void; onChange: (text: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef({ onRun, onChange });
  latest.current = { onRun, onChange };
  const parts = useRef({ language: new Compartment(), theme: new Compartment() });
  const language = () => sql({ dialect: engine === "sqlite" ? SQLite : PostgreSQL, upperCaseKeywords: false,
    schema: Object.fromEntries(tables.map((table) => [table.schema === "main" || table.schema === "public" ? table.name : `${table.schema}.${table.name}`, table.columns.map((column) => column.name)])) });
  const theme = () => EditorView.theme({}, { dark });
  useEffect(() => {
    const run = (editor: EditorView) => {
      const { from, to } = editor.state.selection.main;
      latest.current.onRun(from === to ? editor.state.doc.toString() : editor.state.sliceDoc(from, to));
      return true;
    };
    view.current = new EditorView({ parent: host.current!, state: EditorState.create({ doc: value.text, extensions: [
      lineNumbers(), history(), drawSelection(), bracketMatching(), closeBrackets(), highlightActiveLine(), autocompletion(), EditorView.lineWrapping,
      parts.current.language.of(language()), codeColours, parts.current.theme.of(theme()),
      Prec.highest(keymap.of([{ key: "Mod-Enter", run }])), keymap.of([indentWithTab, ...completionKeymap, ...defaultKeymap, ...historyKeymap]),
      EditorView.updateListener.of((update) => { if (update.docChanged) latest.current.onChange(update.state.doc.toString()); }),
      EditorView.contentAttributes.of({ "aria-label": t("SQL query"), tabindex: "0" }),
    ] }) });
    return () => view.current!.destroy();
  }, []);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.language.reconfigure(language()) }); }, [tables, engine]);
  useEffect(() => { view.current!.dispatch({ effects: parts.current.theme.reconfigure(theme()) }); }, [dark]);
  useEffect(() => { const editor = view.current!; if (editor.state.doc.toString() !== value.text) editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value.text } }); }, [value]);
  return <div className="sql" ref={host} />;
}

function counted({ more, rows, total, ms }: Result) {
  if (!more) return t("{0} rows, {1} ms", rows.length, ms);
  return total! > 0 ? t("First {0} rows of {1}, {2} ms", rows.length, total!.toLocaleString(language), ms) : t("First {0} rows, {1} ms", rows.length, ms);
}

function Grid({ result, view, onOrder, onEdit }: { result: Result; view: View | null; onOrder: (column: string) => void; onEdit?: (row: Cell[], column: number) => void }) {
  if (!result.columns.length) return <p className="empty">{t("{0}, {1} ms", result.count !== undefined && result.count >= 0 ? result.count === 1 ? t("1 row changed") : t("{0} rows changed", result.count) : t("Executed"), result.ms)}</p>;
  return (
    <div className="grid"><table><thead><tr>{result.columns.map((column, index) => <th key={index}>{view ? <button onClick={() => onOrder(column)}>{column}{view.order === column && (view.descending ? " ↓" : " ↑")}</button> : column}</th>)}</tr></thead>
      <tbody>{result.rows.map((row, at) => <tr key={at}>{row.map((value, index) => <td key={index} className={value === null ? "null" : typeof value === "number" ? "number" : ""} title={typeof value === "string" && value.length > 40 ? value : undefined} onDoubleClick={() => onEdit?.(row, index)}>{value === null ? "NULL" : String(value)}</td>)}</tr>)}</tbody></table>
      {!result.rows.length && <p className="empty">{t("No rows")}</p>}</div>
  );
}

const BLANK = { connection: "", name: "", engine: "postgres", host: "localhost", port: 5432, user: "", password: "", database: "" };

/** A change that waits to be saved. `sent` says that saving was asked: without an answer nobody knows if it happened. `lost` says that the query had no answer: it may still run, or have changed nothing. */
type Change = { token: string; query: string; until: number; sent?: boolean; lost?: boolean };

/** A query as it is read before it is saved. An endless one would fill the storage of the page: it says how much is missing. */
const readable = (query: string) => query.length <= 5000 ? query : `${query.slice(0, 5000)}…\n${t("and {0} more characters", (query.length - 5000).toLocaleString(language))}`;

/** The lists that the storage did not take: they last as long as the page. */
const unstored = new Map<string, Change[]>();

/** The queries of this page that have no answer yet. The tab keeps them too: one that is there and not here was asked by the page before. */
const asked = new Set<string>();

/** The changes that wait. The server keeps each for 5 minutes, whatever happens to this window: every other one, open now or later, asks for them too. */
function useChanges(taskId: number) {
  const place = `banco-db-changes-${taskId}`, unanswered = `banco-db-asked-${taskId}`;
  const read = () => (unstored.get(place) ?? JSON.parse(stored(place) || "[]") as Change[]).filter((change) => change.until > Date.now());
  const [changes, setChanges] = useState(read);
  useEffect(() => {
    const reread = (event: Event) => { if (!(event instanceof StorageEvent) || event.key === place) setChanges(read()); };
    window.addEventListener(place, reread); window.addEventListener("storage", reread);
    claim();
    return () => { window.removeEventListener(place, reread); window.removeEventListener("storage", reread); };
  }, [place]);
  // Always from what is stored: another window may have changed it.
  const write = (next: (changes: Change[]) => Change[]) => {
    const all = next(read());
    if (store(place, JSON.stringify(all))) unstored.delete(place); else unstored.set(place, all);
    window.dispatchEvent(new Event(place));
  };
  const add = (token: string, query: string, lost = false) => write((all) => [...all.filter((change) => change.token !== token), { token, query, until: Date.now() + PENDING_MS, lost }]);
  const open = () => JSON.parse(stored(unanswered, true) || "[]") as { token: string; query: string }[];
  const claim = () => open().filter(({ token }) => !asked.has(token)).forEach(({ token, query }) => { answered(token); add(token, query, true); });
  const answered = (token: string) => { asked.delete(token); store(unanswered, JSON.stringify(open().filter((item) => item.token !== token)), true); };
  return {
    changes,
    /** Run a query and keep the change that the server says it left. With `writes` its token is kept before asking: the server has the change also when the answer does not come. */
    run: async <T extends { pending: string }>(token: string, text: string, writes: boolean, ask: () => Promise<T>) => {
      const query = readable(text.trim());
      if (writes) { asked.add(token); store(unanswered, JSON.stringify([...open(), { token, query }]), true); }
      try {
        const found = await ask();
        if (found.pending) add(found.pending, query);
        return found;
      } catch (error) {
        if (writes && !(error as ApiError).status) add(token, query, true);
        throw error;
      } finally { answered(token); }
    },
    send: (token: string) => write((all) => all.map((change) => change.token === token ? { ...change, sent: true } : change)),
    drop: (token: string) => write((all) => all.filter((change) => change.token !== token)),
  };
}

/** One change that waits, with the buttons that close that one and no other. */
function Waiting({ change, url, data, onSend, onDrop }: { change: Change; url: string; data: RefObject<HTMLDivElement | null>; onSend: () => void; onDrop: () => void }) {
  const { busy, run } = useAction(); // Its locks do not wait for the reading of the tables.
  const settle = (action: "commit" | "rollback") => run(async () => {
    if (action === "commit") onSend(); // Before asking: the page may go away before the answer.
    try {
      await api(url, "POST", { action, token: change.token });
    } catch (error) {
      if ((error as ApiError).status !== 409) throw error; // It may be still open: it can be asked again.
      onDrop();
      // As it was before this click: a change that nobody had asked to save gives its own reason.
      throw change.sent ? new Error(t("This change was already closed, and it may have been saved: look at the data before you make it again.")) : error;
    }
    onDrop();
  }, action === "commit" ? t("Changes saved to the database.") : t("Changes discarded."));
  // The server gives up too: whoever comes first, the change is undone and it is said.
  useEffect(() => {
    const left = change.until - Date.now();
    if (busy || left <= 0) return;
    const timer = setTimeout(() => void settle("rollback"), left);
    return () => clearTimeout(timer);
  }, [busy, change.until]);
  // Closed under the keyboard, it leaves it on the data: there nothing can be pressed twice by mistake.
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => () => { if (box.current!.contains(document.activeElement)) data.current?.focus({ preventScroll: true }); }, []);
  // Not "disabled": the keyboard would leave them.
  const press = (action: "commit" | "rollback") => ({ "aria-disabled": busy, onClick: busy ? undefined : () => void settle(action) });
  return <div className="notice pending" role="alert" ref={box}><div className="grow">{change.lost && !change.sent ? t("No answer came for this query, and it may still be running. If it changes data, save it now: in 5 minutes it is rolled back automatically.") : change.sent && !busy ? t("This change may have been saved already: no answer came. Press “Save to database” again to know.") : t("The changes are not saved yet. They are rolled back automatically in 5 minutes.")}<code tabIndex={0}>{change.query}</code></div>
    <button {...press("rollback")}>{t("Discard")}</button><button className="primary" {...press("commit")}>{t("Save to database")}</button></div>;
}

export function DatabaseWindow({ taskId, projectId, interpreter, dark, onChoose, onAsk, onMigrate }: { taskId: number; projectId: number; interpreter: string; onChoose: () => void; dark: boolean; onAsk: (text: string) => void; onMigrate: () => void }) {
  const { busy, run } = useAction();
  const notify = useContext(Notice);
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [problem, setProblem] = useState("");
  const [reading, setReading] = useState(false);
  const [key, setKey] = useState(() => stored(`banco-db-${taskId}`));
  const [tables, setTables] = useState<Table[] | null>(null);
  const [filter, setFilter] = useState("");
  const [text, setText] = useState(() => ({ text: stored(`banco-sql-${taskId}`) }));
  const current = useRef(text.text);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const waiting = useChanges(taskId);
  const pending = !!waiting.changes.length;
  const [view, setView] = useState<View | null>(null);
  const [where, setWhere] = useState(""); // What is being written: the rows have that of the view.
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
  const data = useRef<HTMLDivElement>(null);
  const turn = useRef(0);
  /** Not one of the commands, which do not start together: the last reading that was asked for wins. */
  const read = async () => {
    const mine = ++turn.current, last = () => mine === turn.current;
    setReading(true);
    try {
      const found = await api<Parameters<typeof take>[0]>(url);
      if (last()) take(found);
    } catch (error) {
      if (last()) notify((error as Error).message, true);
    }
    if (last()) setReading(false);
  };
  useEffect(() => { void read(); }, [taskId, interpreter]);
  const loadSchema = () => run(async () => setTables(await send<Table[]>("schema")));
  // Rows, and what can be done with them, belong to one place: they go away with it.
  const leave = () => { setTables(null); setView(null); setAnswer(null); };
  useEffect(() => { leave(); if (!key || !connections) return; store(`banco-db-${taskId}`, key); void loadSchema(); }, [key, connections === null]);
  const write = (value: string) => { current.current = value; store(`banco-sql-${taskId}`, value); };
  const execute = (query: string) => {
    if (pending) return;
    const id = crypto.randomUUID();
    setToken(id);
    const ask = () => send<Omit<Answer, "sql">>("run", { sql: query, token: id });
    // Another tab may have turned writing on: whether a change waits, only the server knows.
    void run(async () => { const found = await waiting.run(id, query, !!active?.writable, ask); setView(null); setAnswer({ ...found, sql: query }); }).finally(() => setToken(""));
  };
  const show = (next: View, opened = false) => { if (pending) return; void run(async () => { setAnswer(await send<Answer>("table", next)); setView(next); if (opened) setWhere(""); }); };
  const open = (item: Table) => show({ schema: item.schema, table: item.name, where: "", order: "", descending: false, offset: 0 }, true);
  const save = () => run(async () => { take(await api(url, "POST", { action: "save", ...form })); setForm(null); if (key && form!.connection === key) { leave(); setTables(await send<Table[]>("schema")); } }, t("Connection saved."));
  const setWritable = (writable: boolean) => run(async () => { take(await send("write", { writable, confirm: typed })); setConfirming(null); setTyped(""); });
  const table = view && tables?.find((item) => item.schema === view.schema && item.name === view.table);
  // A changed cell becomes a query to look at, not a silent write.
  const edit = (row: Cell[], index: number) => {
    if (!table?.columns.some((column) => column.pk)) return;
    const query = changeOf(table, row, index, active!.engine);
    if (query) setText({ text: query });
    else notify(t("This value, or the key of its row, is not shown here exactly as it is: it is too long, or it may be binary. A query made from it would ruin it. Write the change by hand."), true);
  };
  const exportCsv = () => run(async () => {
    const { csv } = await send<{ csv: string }>("csv", { sql: rowsOf(answer!.sql, !!view) });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([`\ufeff${csv}`], { type: "text/csv" }));
    link.download = `${view?.table ?? "query"}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  });
  const shown = (tables ?? []).filter((item) => `${item.schema}.${item.name}`.toLowerCase().includes(filter.toLowerCase()));
  const draw = () => {
    const chosen = shown.filter((item) => item.kind === "table").slice(0, 40);
    const id = (name: string) => name.replace(/\W/g, "_");
    const names = new Set(chosen.map((item) => `${item.schema}.${item.name}`));
    setDiagram(["erDiagram", ...chosen.map((item) => `  ${id(item.name)} {\n${item.columns.map((column) => `    ${column.type.replace(/\W+/g, "_").replace(/_$/, "")} ${id(column.name)}${column.pk ? " PK" : column.fk ? " FK" : ""}`).join("\n")}\n  }`),
      ...chosen.flatMap((item) => item.columns.filter((column) => column.fk && names.has(column.fk.split(".").slice(0, 2).join("."))).map((column) => `  ${id(column.fk.split(".")[1])} ||--o{ ${id(item.name)} : ${id(column.name)}`))].join("\n"));
  };
  const describe = () => t("Schema of database {0} ({1}):\n{2}\n\n", active!.name, active!.engine, shown.slice(0, 60).map((item) => `- ${full(item)}(${item.columns.map((column) => `${column.name} ${column.type}${column.pk ? " pk" : ""}${column.fk ? ` -> ${column.fk}` : ""}`).join(", ")})`).join("\n"));
  const schemas = useMemo(() => [...new Set(shown.map((item) => item.schema))], [shown]);
  return (
    <>{/* Out of what scrolls: until it is closed it stays in sight. */}
    {pending && <div className="db-waiting">{waiting.changes.map((change) => <Waiting key={change.token} change={change} url={url} data={data} onSend={() => waiting.send(change.token)} onDrop={() => waiting.drop(change.token)} />)}</div>}
    <div className="database">
      <div className="db-side">
        <div className="row"><select id="db-connection" className="grow" aria-label={t("Connection")} disabled={busy} value={key} onChange={(e) => setKey(e.target.value)}>{!connections?.length && <option value="">{t("No connections")}</option>}{connections?.map((item) => <option key={item.key} value={item.key}>{item.name}</option>)}</select>
          <button className="icon" title={t("Add connection")} aria-label={t("Add connection")} onClick={() => setForm(BLANK)}><Icon name="plus" /></button><button className="icon" title={t("Refresh schema")} aria-label={t("Refresh schema")} disabled={busy || !key} onClick={() => void loadSchema()}><Icon name="refresh" /></button></div>
        {active && <div className="row db-state">{active.production && <span className="production">{t("Production")}</span>}<label className="check"><input id="db-write" type="checkbox" checked={active.writable} onChange={(e) => e.target.checked ? active.production ? setConfirming("write") : void setWritable(true) : void setWritable(false)} /> {t("Write")}</label>
          {active.origin === "saved" && <><button className="link" onClick={() => setForm({ ...BLANK, ...active, connection: active.key })}>{t("Edit")}</button><button className="link" onClick={() => setConfirming("remove")}>{t("Delete")}</button></>}</div>}
        {(reading || problem) && <p className="muted" role="status" hidden={!reading}>{t("Reading the project's databases…")}</p>}
        {problem && <details className="warn" hidden={reading}><summary>{t("Django databases cannot be read")}</summary><Lacking projectId={projectId} text={problem} onChoose={onChoose}><button onClick={() => void read()}>{t("Retry")}</button></Lacking></details>}
        <input id="db-filter" aria-label={t("Filter tables")} placeholder={t("Filter tables")} value={filter} onChange={(e) => setFilter(e.target.value)} />
        <div className="db-tables">{schemas.map((name) => <div key={name}>{schemas.length > 1 && <b>{name}</b>}{shown.filter((item) => item.schema === name).map((item) => (
          <div key={item.name} className="db-table"><details><summary onDoubleClick={() => open(item)}><span className={item.kind === "view" ? "muted" : ""}>{item.name}</span>{item.rows > 0 && <small>{item.rows.toLocaleString(language)}</small>}</summary>
            <ul>{item.columns.map((column) => <li key={column.name} title={column.fk ? t("Reference to {0}", column.fk) : undefined}>{column.pk ? <b>{column.name}</b> : column.name} <small>{column.type}{column.null ? "" : t(" not null")}{column.fk && ` → ${column.fk.split(".").slice(1).join(".")}`}</small></li>)}{item.indexes.map((index) => <li key={index.name} title={index.text}><small>{t("index {0}", index.name)}</small></li>)}</ul></details>
            <button className="link" onClick={() => open(item)}>{t("Data")}</button></div>))}</div>)}
          {key && !busy && !shown.length && (!tables ? <div className="empty stack"><p>{t("The tables were not read.")}</p><button onClick={() => void loadSchema()}>{t("Retry")}</button></div> : filter ? <p className="empty">{t("No tables with “{0}”", filter)}</p>
            : <div className="empty stack"><p>{t("{0} has no tables yet.", active?.name ?? "")}</p>{active?.origin === "django" && <button onClick={onMigrate}>{t("Run the migrations…")}</button>}</div>)}</div>
        <div className="row"><button disabled={!shown.length} onClick={draw}>{t("Diagram")}</button><button disabled={!shown.length} title={t("Prepare a request with the schema, without data")} onClick={() => onAsk(describe())}>{t("To agent")}</button></div>
      </div>
      <div className="db-main">
        <Console value={text} dark={dark} tables={tables ?? []} engine={active?.engine ?? "postgres"} onRun={execute} onChange={write} />
        <div className="row db-tools"><button className="primary" disabled={busy || !key || pending} onClick={() => execute(current.current)} title={t("{0}. With a selection, runs only the selection", keys("⌘↩"))}>{t("Run")}</button>
          <button disabled={busy || !key || pending} onClick={() => execute(`EXPLAIN ${active?.engine === "sqlite" ? "QUERY PLAN " : "(ANALYZE, BUFFERS) "}${current.current}`)}>{t("Explain")}</button>
          {token && <button onClick={() => void api(url, "POST", { action: "cancel", token })}>{t("Interrupt")}</button>}
          {view && <form className="row grow" onSubmit={(e) => { e.preventDefault(); show({ ...view, where, offset: 0 }); }}><code>{view.table}</code><input id="db-where" className="mono grow" aria-label={t("Condition")} placeholder={t("WHERE, for example id > 100")} value={where} onChange={(e) => setWhere(e.target.value)} />
            <button type="button" disabled={busy || !view.offset} onClick={() => show({ ...view, offset: Math.max(view.offset - 200, 0) })}>{t("Previous")}</button><button type="button" disabled={busy || (answer?.results[0]?.rows.length ?? 0) < 200} onClick={() => show({ ...view, offset: view.offset + 200 })}>{t("Next")}</button></form>}
          {answer && !!answer.results.at(-1)?.columns.length && <button disabled={busy || pending} onClick={() => void exportCsv()}>{t("CSV")}</button>}</div>
        <div ref={data} className="db-results" role="region" aria-label={t("Data")} tabIndex={0}>{answer?.results.map((result, index) => <section key={index}>{(answer.results.length > 1 || !view) && <p className="muted"><code>{result.statement.split("\n")[0].slice(0, 120)}</code> {result.columns.length > 0 && counted(result)}</p>}
          <Grid result={result} view={view} onOrder={(column) => view && show({ ...view, order: column, descending: view.order === column && !view.descending, offset: 0 })} onEdit={view ? edit : undefined} /></section>)}</div>
      </div>
      {form && <Dialog title={form.connection ? t("Edit connection") : t("New connection")} onClose={() => setForm(null)}><form onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <Field label={t("Name")}><input id="db-name" required autoFocus value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label={t("Type")}><select id="db-engine" value={form.engine} onChange={(e) => setForm({ ...form, engine: e.target.value })}><option value="postgres">{t("PostgreSQL")}</option><option value="sqlite">{t("SQLite")}</option></select></Field>
        {form.engine === "postgres" && <><div className="cols"><Field label={t("Host")}><input id="db-host" className="mono" value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} /></Field><Field label={t("Port")}><input id="db-port" type="number" value={form.port} onChange={(e) => setForm({ ...form, port: Number(e.target.value) })} /></Field></div>
          <div className="cols"><Field label={t("User")}><input id="db-user" autoComplete="off" value={form.user} onChange={(e) => setForm({ ...form, user: e.target.value })} /></Field><Field label={t("Password")} hint={form.connection ? t("Leave it empty to keep it. If you change server, you must type it again.") : t("Stored in a file only you can read.")}><input id="db-password" type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></Field></div></>}
        <Field label={form.engine === "sqlite" ? t("File") : t("Database")} hint={form.engine === "sqlite" ? t("Path inside the project, or a full path.") : undefined}><input id="db-database" className="mono" required value={form.database} onChange={(e) => setForm({ ...form, database: e.target.value })} /></Field>
        <div className="row"><button className="primary" disabled={busy}>{t("Save")}</button></div></form></Dialog>}
      {confirming === "write" && <Dialog title={t("Write to production?")} onClose={() => setConfirming(null)}><form onSubmit={(e) => { e.preventDefault(); void setWritable(true); }}><p><span className="production">{active!.name}</span> {t("looks like a production database. Every change will still have to be confirmed.")}</p><Field label={t("Type {0} to continue", active!.name)}><input id="db-confirm" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} /></Field><div className="row"><button className="danger" disabled={typed !== active!.name}>{t("Allow writing")}</button></div></form></Dialog>}
      {confirming === "remove" && <Confirm title={t("Delete the connection?")} text={t("{0} is removed from Banco. The database stays as it is.", active!.name)} action={t("Delete")} onClose={() => setConfirming(null)} onYes={() => { setConfirming(null); void run(async () => take(await send("remove"))); }} />}
      {diagram && <Dialog title={t("Database diagram")} onClose={() => setDiagram(null)}><div className="er"><Diagram source={diagram} dark={dark} /></div>{shown.length > 40 && <p className="muted">{t("First 40 tables: use the filter to pick others.")}</p>}<div className="row"><button onClick={() => void navigator.clipboard.writeText(`\`\`\`mermaid\n${diagram}\n\`\`\`\n`)}>{t("Copy for Markdown")}</button></div></Dialog>}
    </div></>
  );
}
