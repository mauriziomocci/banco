/** The queries that the Database window writes by itself. */
export type Column = { name: string; type: string; null: boolean; pk: boolean; fk: string };
export type Table = { schema: string; name: string; kind: "table" | "view"; rows: number; columns: Column[]; indexes: { name: string; text: string }[] };
/** How long the server keeps a change that waits: PENDING_SECONDS in databases.py. */
export const PENDING_MS = 300_000;

export type Engine = "postgres" | "sqlite";
export type Cell = string | number | boolean | null;
export type Result = { statement: string; columns: string[]; rows: Cell[][]; more?: boolean; total?: number; count?: number; ms: number };

const quoted = (name: string) => /^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${name.replaceAll('"', '""')}"`;
export const full = (table: Table) => table.schema === "main" || table.schema === "public" ? quoted(table.name) : `${quoted(table.schema)}.${quoted(table.name)}`;

/** How SQLite keeps what is written in a column of this type. */
const isText = (type: string) => /char|clob|text/i.test(type) && !/int/i.test(type);
const isBare = (type: string) => !type || /blob/i.test(type) && !/int|char|clob|text/i.test(type);

/**
 * Whether what is on screen may be one value or another. Any column of SQLite may hold bytes, or a
 * text that looks like them. One of text turns numbers into text, one of numbers turns text into
 * numbers, though not "inf"; the others keep both as they are.
 */
const isUnclear = (value: string, type: string) => /^\\x([0-9a-f]{2})*$/.test(value)
  || !isText(type) && /^-?inf$/.test(value)
  || isBare(type) && /^-?\d[\d.]*(e[+-]?\d+)?$/.test(value);

/**
 * A cell as it is written in a query. Null when what is on screen does not say which value it is.
 *
 * Bytes arrive as "\x6162": PostgreSQL reads that text back as bytes, SQLite would store the text.
 */
function literal(value: Cell, type: string, engine: Engine): string | null {
  if (value === null) return "NULL";
  if (typeof value !== "string") return String(value);
  if (isCut(value) || engine === "sqlite" && isUnclear(value, type)) return null;
  return `'${value.replaceAll("'", "''")}'`;
}

/** `show` in databases.py sends the first 5,000 characters of a text, or 200 bytes, and then an ellipsis. */
export const isCut = (value: Cell) => typeof value === "string" && ([...value].length > 5000 || /^\\x[0-9a-f]{400}…$/.test(value));

/** The query that changes one cell, with the value it has now. Null when a value it needs is not here as it is. */
export function changeOf(table: Table, row: Cell[], index: number, engine: Engine): string | null {
  const written = table.columns.map((column, at) => ({ pk: column.pk, name: quoted(column.name), value: literal(row[at], column.type, engine) }));
  const keys = written.filter((column) => column.pk), changed = written[index];
  if ([changed, ...keys].some((column) => column.value === null)) return null;
  return `UPDATE ${full(table)}\nSET ${changed.name} = ${changed.value}\nWHERE ${keys.map((key) => `${key.name} = ${key.value}`).join(" AND ")};`;
}

/** What gives the last rows on screen, all of them: a table is read a page at a time. */
export const rowsOf = (sql: string, paged: boolean) => paged ? sql.replace(/\nLIMIT \d+ OFFSET \d+$/, "") : sql;
