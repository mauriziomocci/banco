/** The queries that the Database window writes by itself. */
export type Column = { name: string; type: string; null: boolean; pk: boolean; fk: string };
export type Table = { schema: string; name: string; kind: "table" | "view"; rows: number; columns: Column[]; indexes: { name: string; text: string }[] };
export type Cell = string | number | boolean | null;
export type Result = { statement: string; columns: string[]; rows: Cell[][]; more?: boolean; total?: number; count?: number; ms: number };

const quoted = (name: string) => /^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${name.replaceAll('"', '""')}"`;
const literal = (value: Cell) => value === null ? "NULL" : typeof value === "string" ? `'${value.replaceAll("'", "''")}'` : String(value);
export const full = (table: Table) => table.schema === "main" || table.schema === "public" ? quoted(table.name) : `${quoted(table.schema)}.${quoted(table.name)}`;

/** `show` in databases.py sends the first 5,000 characters of a text, or 200 bytes, and then an ellipsis. */
export const isCut = (value: Cell) => typeof value === "string" && ([...value].length > 5000 || /^\\x[0-9a-f]{400}…$/.test(value));

/** The query that changes one cell, with the value it has now. Null when a value it needs is not here whole. */
export function changeOf(table: Table, row: Cell[], index: number): string | null {
  const keys = table.columns.flatMap((column, at) => column.pk ? [at] : []);
  if ([index, ...keys].some((at) => isCut(row[at]))) return null;
  const where = keys.map((at) => `${quoted(table.columns[at].name)} = ${literal(row[at])}`).join(" AND ");
  return `UPDATE ${full(table)}\nSET ${quoted(table.columns[index].name)} = ${literal(row[index])}\nWHERE ${where};`;
}

/** The query behind the last rows on screen, all of them. Of a statement the server gives back only the start. */
export function rowsOf({ results, sql }: { results: Result[]; sql: string }, paged: boolean): string {
  if (paged) return sql.replace(/\nLIMIT \d+ OFFSET \d+$/, "");
  const last = results.at(-1)!.statement;
  return results.length > 1 && last.length < 300 ? last : sql;
}
