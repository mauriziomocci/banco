import { t } from "./i18n";
import { useEffect, useMemo, useState } from "react";
import { type DiffFile, type Hit, api } from "./api";
import { FileIcon } from "./icons";
import { DiffText } from "./git";
import { Dialog, Field } from "./ui";

export type Place = { path: string; line: number; column: number; end_line: number; end_column: number; word: string };
export type Refactoring = "rename" | "extract_variable" | "extract_function" | "inline" | "move" | "signature" | "imports";
type Edit = { path: string; start: number; end: number; text: string; sure: boolean; line: number; before: string };
type Found = { edits: Edit[]; stamps: Record<string, string>; files: DiffFile[]; notes: string[] };
type Parameter = { name: string; new?: boolean; value?: string; default?: string };

const TITLES: Record<Refactoring, string> = { rename: t("Rename"), extract_variable: t("Extract variable"), extract_function: t("Extract function"), inline: t("Inline"), move: t("Move to another module"), signature: t("Change signature"), imports: t("Optimize imports") };
const NAMED = new Set<Refactoring>(["rename", "extract_variable", "extract_function"]);
/** What a language can do: the menu offers nothing that would only fail. */
export const refactorings = (path: string): Refactoring[] => /\.py$/.test(path) ? ["rename", "extract_variable", "extract_function", "inline", "move", "signature", "imports"]
  : /\.([mc]?jsx?|tsx?)$/.test(path) ? ["rename", "extract_variable", "extract_function", "inline", "move", "imports"] : ["rename"];
export const SHORTCUTS: Partial<Record<Refactoring | "usages" | "definition", string>> = { rename: "⇧F6", extract_variable: "⌥⌘V", extract_function: "⌥⌘M", inline: "⌥⌘N", move: "F6", signature: "⌘F6", imports: "⌃⌥O", usages: "⌥F7", definition: "⌘B" };
export const refactorTitle = (action: Refactoring) => TITLES[action];

export function RefactorDialog({ taskId, action, place, files, onDone, onClose }: { taskId: number; action: Refactoring; place: Place; files: string[]; onDone: (text: string) => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState(action === "rename" ? place.word : "");
  const [to, setTo] = useState("");
  const [parameters, setParameters] = useState<Parameter[] | null>(null);
  const [found, setFound] = useState<Found | null>(null);
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const url = `tasks/${taskId}/refactor/`;
  const attempt = async (work: () => Promise<void>) => {
    setBusy(true); setProblem("");
    try { await work(); } catch (reason) { setProblem((reason as Error).message); } finally { setBusy(false); }
  };
  const look = () => attempt(async () => {
    const next = await api<Found>(url, "POST", { action, ...place, name: name.trim(), to: to.trim(), parameters });
    setFound(next);
    setChosen(new Set(next.edits.flatMap((edit, index) => edit.sure ? [index] : [])));
  });
  useEffect(() => {
    if (action === "inline" || action === "imports") void look();
    if (action === "signature") void attempt(async () => setParameters((await api<{ parameters: string[] }>(url, "POST", { action: "parameters", ...place })).parameters.map((item) => ({ name: item }))));
  }, []);
  const apply = () => attempt(async () => {
    const { count } = await api<{ count: number }>(url, "POST", { action: "apply", edits: found!.edits.filter((_, index) => chosen.has(index)), stamps: found!.stamps });
    await onDone(`${TITLES[action]}: ${count === 1 ? t("1 file changed") : t("{0} files changed", count)}.`);
  });
  const change = (index: number, values: Partial<Parameter>) => setParameters(parameters!.map((item, at) => at === index ? { ...item, ...values } : item));
  const shift = (index: number, by: number) => { const next = [...parameters!]; const [item] = next.splice(index, 1); next.splice(index + by, 0, item); setParameters(next); };
  const ending = /\.py$/.test(place.path) ? /\.py$/ : /\.([mc]?jsx?|tsx?)$/;
  const set = (indexes: number[], on: boolean) => setChosen((old) => { const next = new Set(old); indexes.forEach((index) => on ? next.add(index) : next.delete(index)); return next; });
  const groups = useMemo(() => {
    const result = new Map<string, number[]>();
    found?.edits.forEach((edit, index) => { const key = `${edit.sure ? "1" : "0"}${edit.path}`; result.set(key, [...(result.get(key) ?? []), index]); });
    return [...result];
  }, [found]);
  const list = (sure: boolean) => groups.filter(([key]) => key.startsWith(sure ? "1" : "0")).map(([key, indexes]) => (
    <details key={key} open={sure || groups.length < 12} className="hits"><summary><input type="checkbox" aria-label={t("All in {0}", key.slice(1))} checked={indexes.every((index) => chosen.has(index))} onChange={(e) => set(indexes, e.target.checked)} onClick={(e) => e.stopPropagation()} /> <FileIcon path={key.slice(1)} /> {key.slice(1)}</summary>
      {indexes.map((index) => <label key={index}><input type="checkbox" checked={chosen.has(index)} onChange={(e) => set([index], e.target.checked)} /><i>{found!.edits[index].line}</i><code>{found!.edits[index].before.trim()}</code></label>)}</details>));
  const loose = found?.edits.some((edit) => !edit.sure);
  const ready = found && chosen.size > 0;
  return (
    <Dialog title={place.word && action !== "imports" && !action.startsWith("extract") ? `${TITLES[action]}: ${place.word}` : TITLES[action]} onClose={onClose}>
      <form className="refactor" onSubmit={(e) => { e.preventDefault(); if (ready) void apply(); else void look(); }}>
        {NAMED.has(action) && <Field label={action === "rename" ? t("New name") : t("Name")}><input id="refactor-name" className="mono" autoFocus required value={name} onFocus={(e) => e.target.select()} onChange={(e) => { setName(e.target.value); setFound(null); }} /></Field>}
        {action === "move" && <Field label={t("Target file")} hint={t("It must already exist. Imports are updated automatically.")}><input id="refactor-to" className="mono" list="refactor-files" autoFocus required value={to} onChange={(e) => { setTo(e.target.value); setFound(null); }} /><datalist id="refactor-files">{files.filter((file) => ending.test(file) && file !== place.path).map((file) => <option key={file} value={file} />)}</datalist></Field>}
        {parameters && <div className="stack">{parameters.map((item, index) => (
          <div className="row" key={index}><input className="mono" aria-label={t("Parameter {0}", index + 1)} required readOnly={!item.new} value={item.name} onChange={(e) => { change(index, { name: e.target.value }); setFound(null); }} />
            {item.new && <><input className="mono" aria-label={t("Value in calls")} placeholder={t("value in calls")} value={item.value ?? ""} onChange={(e) => { change(index, { value: e.target.value }); setFound(null); }} /><input className="mono" aria-label={t("Default")} placeholder={t("default")} value={item.default ?? ""} onChange={(e) => { change(index, { default: e.target.value }); setFound(null); }} /></>}
            <button type="button" disabled={!index} aria-label={t("Move up")} onClick={() => { shift(index, -1); setFound(null); }}>↑</button><button type="button" disabled={index === parameters.length - 1} aria-label={t("Move down")} onClick={() => { shift(index, 1); setFound(null); }}>↓</button>
            <button type="button" onClick={() => { setParameters(parameters.filter((_, at) => at !== index)); setFound(null); }}>{t("Remove")}</button></div>))}
          <div className="row"><button type="button" onClick={() => { setParameters([...parameters, { name: "", new: true }]); setFound(null); }}>{t("Add parameter")}</button></div></div>}
        {problem && <pre className="bad" role="alert">{problem}</pre>}
        {found && <div className="found">
          {action === "rename" ? <>{list(true)}{loose && <><h3>{t("Text matches only, to be checked")}</h3><p className="muted">{t("Strings, comments, templates, or code of unknown type. Select the ones to change.")}</p>{list(false)}</>}</>
            : found.files.map((file) => <div key={file.path}><p><FileIcon path={file.path} /> {file.path}</p><DiffText file={file} /></div>)}
          {found.notes.length > 0 && <div className="warn"><h3>{t("To check by hand")}</h3><ul className="notes">{found.notes.map((note) => <li key={note}>{note}</li>)}</ul></div>}
          {!found.edits.length && <p className="empty">{t("There is nothing to change")}</p>}</div>}
        {found && action === "rename" && /models(\.py|\/)/.test(place.path) && <p className="muted">{t("If it is a Django field or model, run makemigrations afterwards.")}</p>}
        <div className="row"><button className="primary" disabled={busy || (!!found && !ready)}>{busy ? t("One moment…") : found ? action === "rename" ? chosen.size === 1 ? t("Change 1 occurrence") : t("Change {0} occurrences", chosen.size) : t("Apply") : t("Preview")}</button></div>
      </form>
    </Dialog>
  );
}

export type Usages = { word: string; exact: boolean; hits: Hit[] };
export function UsageList({ found, onOpen }: { found: Usages | null; onOpen: (path: string, line: number) => void }) {
  if (!found) return <p className="empty">{t("Searching…")}</p>;
  const groups = new Map<string, Hit[]>();
  found.hits.forEach((hit) => groups.set(hit.path, [...(groups.get(hit.path) ?? []), hit]));
  return (
    <div className="window-body"><p className="muted"><code>{found.word}</code> · {found.hits.length === 1 ? t("1 usage") : t("{0} usages", found.hits.length)}{!found.exact && <> · {t("For this language it is a text search.")}</>}</p>
      {[...groups].map(([path, hits]) => <details key={path} open className="hits"><summary><FileIcon path={path} /> {path}</summary>{hits.map((hit) => <button key={hit.line} onClick={() => onOpen(hit.path, hit.line)}><i>{hit.line}</i>{hit.text.trim()}</button>)}</details>)}</div>
  );
}
