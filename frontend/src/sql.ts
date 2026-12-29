/** The queries that the Database window writes by itself. */
export type Column = { name: string; type: string; null: boolean; pk: boolean; fk: string };
export type Table = { schema: string; name: string; kind: "table" | "view"; rows: number; columns: Column[]; indexes: { name: string; text: string }[] };
export type Engine = "postgres" | "sqlite";
export type Cell = string | number | boolean | null;
export type Result = { statement: string; columns: string[]; rows: Cell[][]; more?: boolean; total?: number; count?: number; ms: number };

const quoted = (name: string) => /^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${name.replaceAll('"', '""')}"`;
export const full = (table: Table) => table.schema === "main" || table.schema === "public" ? quoted(table.name) : `${quoted(table.schema)}.${quoted(table.name)}`;

/** How SQLite keeps what is written in a column of this type. */
const isText = (type: string) => /char|clob|text/i.test(type) && !/int/i.test(type);
const isBare = (type: string) => !type || /blob/i.test(type) && !/int|char|clob|text/i.test(type);

/**
 * A cell as it is written in a query. Null when what is on screen does not say which value it is.
 *
 * Bytes arrive as "\x6162". PostgreSQL reads that text back as bytes, SQLite would store the text: it
 * has its own way to write them. SQLite does not convert, so where it could be either one, a text
 * that looks like bytes or like a number in a column that takes anything, nothing is written.
 */
function literal(value: Cell, type: string, engine: Engine): string | null {
  if (value === null) return "NULL";
  if (typeof value !== "string") return String(value);
  if (isCut(value)) return null;
  if (engine === "sqlite") {
    const bytes = /^\\x((?:[0-9a-f]{2})*)$/.exec(value);
    if (bytes) return isText(type) ? null : `X'${bytes[1]}'`;
    if (isBare(type) && /^-?(\d[\d.]*(e[+-]?\d+)?|inf)$/.test(value)) return null;
  }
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

/** The query behind the last rows on screen, all of them. Of a statement the server gives back only the start. */
export function rowsOf({ results, sql }: { results: Result[]; sql: string }, paged: boolean): string {
  if (paged) return sql.replace(/\nLIMIT \d+ OFFSET \d+$/, "");
  const last = results.at(-1)!.statement;
  return results.length > 1 && last.length < 300 ? last : sql;
}
