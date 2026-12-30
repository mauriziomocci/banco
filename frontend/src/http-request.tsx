import { type KeyboardEvent, type ReactNode, useRef, useState } from "react";
import { t } from "./i18n";
import { Icon } from "./icons";
import { type Body, type Pair, type PostmanRequest, addressOf, isOn, withAddress } from "./postman";
import { headerRows, sendsBody } from "./postman-send";
import { Field } from "./ui";

const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
type Change = (request: PostmanRequest) => void;

function switched({ disabled: _, ...row }: Pair, on: boolean): Pair {
  return on ? row : { ...row, disabled: true };
}

/** A name and a value on each row, and one more to write in. `fixed` keeps the names, which come from the address. */
function Pairs({ rows, fresh = "", fixed, onChange }: { rows: Pair[]; /** What the last row, still empty, is. */ fresh?: string; fixed?: boolean; onChange: (rows: Pair[]) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const put = (index: number, ...found: Pair[]) => onChange(rows.toSpliced(index, 1, ...found));
  /** The keyboard stays in the list: on the row that took the place, or on the one still empty. */
  const drop = (index: number) => { put(index); setTimeout(() => box.current?.children[index]?.querySelector<HTMLElement>("input.mono")?.focus()); };
  /** Enter goes to the next field: while the rows are being written, a request must not leave. */
  const next = (event: KeyboardEvent) => {
    if (event.key !== "Enter" || event.metaKey || event.ctrlKey || !(event.target instanceof HTMLInputElement)) return;
    event.preventDefault();
    const fields = [...box.current!.querySelectorAll<HTMLElement>("input.mono")];
    fields[fields.indexOf(event.target) + 1]?.focus();
  };
  const shown = fixed ? rows : [...rows, { key: "", value: "" }];
  return <div className="pairs" ref={box} onKeyDown={next}>{shown.map((row, index) => {
    const isNew = index === rows.length;
    return (
      <div className="pair" key={index} role="group" aria-label={isNew ? fresh : row.key}>
        {isNew || fixed ? <span /> : <label><input type="checkbox" aria-label={t("Send {0}", row.key)} checked={isOn(row)} onChange={(e) => put(index, switched(row, e.target.checked))} /></label>}
        <input className="mono" aria-label={t("Name")} placeholder={t("Name")} readOnly={fixed} value={row.key} onChange={(e) => put(index, { ...row, key: e.target.value })}
          onPaste={(e) => { const found = headerRows(e.clipboardData.getData("text")); if (!fixed && found.length > 1) { e.preventDefault(); put(index, ...found); } }} />
        <input className="mono value" aria-label={t("Value")} placeholder={t("Value")} autoComplete="off" value={row.value ?? ""} onChange={(e) => put(index, { ...row, value: e.target.value })} />
        {isNew || fixed ? <span /> : <button type="button" className="icon" title={t("Remove")} aria-label={t("Remove {0}", row.key)} onClick={() => drop(index)}><Icon name="close" /></button>}
      </div>);
  })}</div>;
}

/** What it holds decides whether it starts open. From then on only the user opens and closes it. */
function Part({ title, more, open, children }: { title: string; more: string; open: boolean; children: ReactNode }) {
  const [shown, setShown] = useState(open);
  return <details className="part" open={shown} onToggle={(e) => setShown(e.currentTarget.open)}><summary>{title}{more && <span className="muted">{more}</span>}</summary><div className="stack">{children}</div></details>;
}

const counted = (rows: Pair[]) => { const on = rows.filter(isOn).length; return !rows.length ? "" : on === rows.length ? String(on) : t("{0} of {1}", on, rows.length); };

const BODIES: Record<string, string> = { "": t("None|body"), json: "JSON", text: t("Text"), urlencoded: t("Form") };
const kindOf = (body: Body | undefined) => !body ? "" : body.mode === "raw" ? body.options?.raw?.language ?? "text" : body.mode;

/** Going from JSON to a form and back finds what was written there. */
const ofKind = (body: Body | undefined, kind: string): Body | undefined => !kind ? undefined : kind === "urlencoded" ? { ...body, mode: kind } : { ...body, mode: "raw", options: { raw: { language: kind } } };

function BodyPart({ body, onChange }: { body: Body | undefined; onChange: (body: Body | undefined) => void }) {
  const kind = kindOf(body);
  return (
    <Part title={t("Body")} more={body ? BODIES[kind] : t("none|body")} open>
      <Field label={t("Type")}><select id="http-body-kind" value={kind} onChange={(e) => onChange(ofKind(body, e.target.value))}>{Object.entries(BODIES).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></Field>
      {body?.mode === "raw" && <textarea id="http-body" className="mono" rows={6} spellCheck={false} aria-label={t("Body")} placeholder={kind === "json" ? t("{\"field\": \"value\"}") : ""} value={body.raw ?? ""} onChange={(e) => onChange({ ...body, raw: e.target.value })} />}
      {body?.mode === "urlencoded" && <Pairs rows={body.urlencoded ?? []} fresh={t("New field")} onChange={(urlencoded) => onChange({ ...body, urlencoded })} />}
    </Part>);
}

/** The request, from the address down. */
export function RequestForm({ request, action, onChange, onSend }: { request: PostmanRequest; action: ReactNode; onChange: Change; onSend: () => void }) {
  const { method, url, header = [] } = request, { query = [], variable = [] } = url;
  return (
    <form className="stack http-ask" onSubmit={(e) => { e.preventDefault(); onSend(); }}>
      <div className="row"><select id="http-method" aria-label={t("Method")} value={method} onChange={(e) => onChange({ ...request, method: e.target.value })}>{METHODS.map((name) => <option key={name}>{name}</option>)}</select>
        <input id="http-url" className="grow mono" aria-label={t("Address")} spellCheck={false} autoComplete="off" value={addressOf(url)} onChange={(e) => onChange({ ...request, url: withAddress(url, e.target.value) })} />{action}</div>
      {/* An address that asks for other values opens it again: the request does not leave without them. */}
      <Part key={variable.map(({ key }) => key).join("/")} title={t("Parameters")} more={counted([...variable, ...query])} open={variable.length + query.length > 0}>
        {variable.length > 0 && <Pairs fixed rows={variable} onChange={(variable) => onChange({ ...request, url: { ...url, variable } })} />}
        <Pairs rows={query} fresh={t("New parameter")} onChange={(query) => onChange({ ...request, url: { ...url, query } })} />
      </Part>
      <Part title={t("Headers")} more={counted(header)} open={header.length > 0}><Pairs rows={header} fresh={t("New header")} onChange={(header) => onChange({ ...request, header })} /></Part>
      {sendsBody(method) && <BodyPart body={request.body} onChange={(body) => onChange({ ...request, body })} />}
    </form>);
}
