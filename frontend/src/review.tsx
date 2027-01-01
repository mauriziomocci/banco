import { language, t } from "./i18n";
import { Fragment, type KeyboardEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { type Approval, type Comment, type DiffFile, type Message, type Provider, type Question, type Task, api, choiceOf, useResource } from "./api";
import { reviewerFor } from "./connections";
import type { HalfComment } from "./editor";
import { useFocusBack } from "./branches";
import { Failure } from "./git";
import { FileIcon, Icon, Mark } from "./icons";
import { keys } from "./keys";
import { isUnborn, onNoBranch } from "./leave";
import { Confirm, Copy, Letter, Rich, moment, useAction, useStored } from "./ui";

export const submitKey = (action: () => void) => (event: KeyboardEvent) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); action(); }
};

// --- conversation ---------------------------------------------------------------
function Questions({ approval, decide }: { approval: Approval; decide: (body: object) => void }) {
  const questions = approval.payload.questions as Question[];
  const [answers, setAnswers] = useState<Record<string, string[]>>({});
  const [custom, setCustom] = useState<Record<string, string>>({});
  const toggle = (question: Question, label: string) => setAnswers((old) => {
    const chosen = old[question.question] ?? [];
    const next = chosen.includes(label) ? chosen.filter((item) => item !== label)
      : question.multiSelect ? [...chosen, label] : [label];
    return { ...old, [question.question]: next };
  });
  const value = (question: Question) =>
    [...(answers[question.question] ?? []), custom[question.question]?.trim()].filter(Boolean).join(", ");
  return (
    <>
      {questions.map((question, index) => (
        <fieldset key={question.question}>
          <legend>{question.question}</legend>
          <div className="row">
            {question.options.map((option) => (
              <button key={option.label} title={option.description}
                aria-pressed={(answers[question.question] ?? []).includes(option.label)}
                onClick={() => toggle(question, option.label)}>{option.label}</button>
            ))}
          </div>
          <input id={`custom-${approval.id}-${index}`} aria-label={t("Other answer")} placeholder={t("Other answer")}
            value={custom[question.question] ?? ""}
            onChange={(e) => setCustom({ ...custom, [question.question]: e.target.value })} />
        </fieldset>
      ))}
      <div className="row">
        <button className="primary" disabled={questions.some((question) => !value(question))}
          onClick={() => decide({ allow: true, answers: Object.fromEntries(questions.map((q) => [q.question, value(q)])) })}>
          {t("Reply")}
        </button>
      </div>
    </>
  );
}

/** Where the agent of a task works, in the words used next to its message. */
const place = (task: Task) => task.in_place ? t("Works in the project folder, on {0}", task.branch) : t("Works in a copy of the project");

/** `file_path` reads "file path", `WebFetch` reads "Web Fetch". */
const words = (name: string) => name.replace(/_/g, " ").replace(/([a-z0-9])([A-Z])/g, "$1 $2");

/** What nobody sees in a text: a control, a special space, a sign that turns its direction, a character that says to ignore it. */
const UNSEEN = /\p{C}|[^\P{Z} ]|\p{DI}|\u2800/u;
/** JSON where also the characters that nobody sees are written out. */
const exact = (value: unknown) => JSON.stringify(value).replace(new RegExp(UNSEEN, "gu"), (hidden) => hidden.split("").map((unit) => `\\u${unit.charCodeAt(0).toString(16).padStart(4, "0")}`).join(""));
const isJson = (text: string) => { try { JSON.parse(text); return true; } catch { return false; } };
/** Whether a text can stand without quotes: nothing hidden, and no other value reads the same. */
const isPlain = (text: string) => !/^ | $|^$/.test(text) && !UNSEEN.test(text) && !isJson(text);
/** Whether each line shows all that it holds. A tab is in sight only where a line starts, a space where it does not end. */
const isClear = (text: string) => !text.split("\n").some((line) => line.endsWith(" ") || UNSEEN.test(line.replace(/^\t+(?=.)/, "")));

/** One entry of what a tool receives. Two that differ never look the same: this is what the user grants. */
function entry([key, value]: [string, unknown]): string {
  const name = /^\w+$/.test(key) ? key.replaceAll("_", " ") : exact(key);
  if (typeof value !== "string") return `${name}: ${exact(value)}`;
  // The lines of a long text stay whole, and under their name.
  if (value.includes("\n") && isClear(value)) return [`${name}:`, ...value.split("\n").map((line) => `    ${line}`)].join("\n");
  return `${name}: ${isPlain(value) ? value : exact(value)}`;
}

/** A command stays as it was written while that shows all of it. One that is all between quotes would read as one written out. */
const commandText = (command: string) => isClear(command) && !(command.startsWith('"') && isJson(command)) ? command : exact(command);

/** What a tool that is not a command asks to do. Banco's engine names its own tools without the prefix. */
function question(tool: string, payload: Approval["payload"]) {
  const name = tool.replace(/^mcp__banco__/, "");
  if (name === "debug_evaluate") return t("May I evaluate this expression in the program under the debugger?");
  const [sentence, what] = name === "debug_start" ? [t("May I start the debugger on {0}?", "{0}"), String(payload.program)]
    : name === "http_request" ? [t("May I send this request to {0}?", "{0}"), String(payload.url).replace(/^\w+:\/\//, "").split(/[/?#]/)[0]]
    : [t("May I use the tool {0}?", "{0}"), words(name.replace(/^mcp__(.+?)__(.+)$/, "$2 ($1)"))];
  const [before, after] = sentence.split("{0}");
  return <>{before}<code>{what.split("\n")[0]}</code>{after}</>;
}

const filled = (value: unknown): value is string => typeof value === "string" && value !== "";
/** What a card says in words, and the fields that say it. The name of the tool decides, and not its fields:
 * the one of somebody else may have a command too, that runs elsewhere. */
function wordsOf(tool: string, payload: Approval["payload"]): { title: ReactNode; told: string[]; text?: string; files?: [string, string][]; means?: string; why?: string; yes?: string; always?: string; no?: string } {
  if (tool === "project_settings") {
    return { title: t("Do you trust the Claude Code settings of this project?"), told: ["files"], files: Object.entries(payload.files as Record<string, string>),
      means: t("These settings can run commands on this computer without asking you. If you use them, they hold for all the conversations of this project, until one of these files changes. The scripts they start can change without a new question. Without them, this conversation lacks the skills and the MCP servers of the project, and what they forbid to the agent is not forbidden."),
      yes: t("Use them"), no: t("Go on without them") };
  }
  if (tool === "ExitPlanMode" && filled(payload.plan)) {
    // As it was written: a page would leave out what follows the start of a block of code. Without what nobody runs: the spaces that end a line, and the colours of a sign.
    return { title: t("The plan is ready"), told: ["plan"], text: payload.plan.split("\n").map((line) => commandText(line.replace(/ +$|(?<=\p{Extended_Pictographic})\ufe0f/gu, ""))).join("\n"), yes: t("Approve and proceed") };
  }
  if (COMMAND.test(tool.replace(/^mcp__banco__/, "")) && filled(payload.command)) {
    const command = { title: t("May I run this command?"), text: commandText(payload.command), always: t("Allow this command for the whole turn") };
    return filled(payload.description) ? { ...command, told: ["command", "description"], why: payload.description } : { ...command, told: ["command"] };
  }
  // Claude Code asks for a skill only when it brings permissions or hooks of its own.
  return { title: question(tool, payload), told: [], means: tool === "Skill" ? t("After your yes this skill can run commands and use tools without asking you again. Read its file first.") : undefined, always: CHANGE.test(tool) ? t("Allow changes to this file for the whole turn") : t("Allow this same request for the whole turn") };
}

/** The text that a yes allows, one line at a time: what goes on under a line is further in, and does not read as the next one. */
const Lines = ({ text }: { text: string }) => <pre>{text.split("\n").map((line, n) => <span key={n}>{line.split(/(\t)/).map((part, at) => part === "\t" ? <i key={at}>{part}</i> : part)}{!line && <br />}</span>)}</pre>;

/** For so long a new card takes no click: the second of two was for the card before. */
const JUST_CAME = 500;

export function Request({ approval, task }: { approval: Approval; task: Task }) {
  const { busy, run } = useAction();
  const [reason, setReason] = useState("");
  const [ready, setReady] = useState(false);
  useEffect(() => { const timer = window.setTimeout(() => setReady(true), JUST_CAME); return () => clearTimeout(timer); }, []);
  const { payload, tool } = approval;
  const decide = async (body: object) => ready && run(() => api(`approvals/${approval.id}/`, "POST", body));
  const deny = () => decide({ allow: false, message: reason });
  if (tool === "AskUserQuestion" && Array.isArray(payload.questions)) {
    return <section className="request"><h3>{t("A question for you")}</h3><Questions approval={approval} decide={decide} /></section>;
  }
  const { title, told, text, files = [], means, why, yes = t("Allow"), always, no } = wordsOf(tool, payload);
  // A yes allows all that the tool receives, also what the card does not say in words.
  const rest = Object.entries(payload).filter(([key]) => !told.includes(key)).map(entry).join("\n");
  // Where the agent can go on without a yes, that is the answer at hand.
  const refuse = <button className={no && "primary"} disabled={busy} aria-disabled={!ready} onClick={deny}>{no ?? t("Deny")}</button>;
  return (
    <section className="request" aria-labelledby={`request-${approval.id}`}>
      <h3 id={`request-${approval.id}`}>{title}</h3>
      <p className="muted">{t("The agent waits for your answer.")} {place(task)}</p>
      {means && <p>{means}</p>}
      {files.map(([name, written]) => <Fragment key={name}><h4>{commandText(name)}</h4><Lines text={written.split("\n").map(commandText).join("\n")} /></Fragment>)}
      {text && <Lines text={text} />}
      {rest && <Lines text={rest} />}
      {why && <p className="muted">{t("The agent writes: “{0}”", why)}</p>}
      {/* Going on without them takes no reading: it stays in sight, and the yes comes after the last line. */}
      {no && <div className="at-hand">{refuse}</div>}
      <div className="row">
        <button className={no ? undefined : "primary"} disabled={busy} aria-disabled={!ready} onClick={() => decide({ allow: true })}>{yes}</button>
        {always && <button disabled={busy} aria-disabled={!ready} onClick={() => decide({ allow: true, always: true })}>{always}</button>}
        {!no && refuse}
      </div>
      {/* What goes on without them goes on as it was asked: there is nothing else to say. */}
      {!no && <input id={`reason-${approval.id}`} aria-label={t("What to do instead")} placeholder={t("If not: what to do instead")}
        value={reason} onChange={(e) => setReason(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing && !busy && reason.trim()) void deny(); }} />}
    </section>
  );
}

/** The names that the models give to their tools, in words. The others are read as they are.
 * The line is written when the agent asks: it names the operation, and does not say that it was done. */
const COMMAND = /^(Bash|run_command|record_command)$/, CHANGE = /^(Write|write_file|Edit|MultiEdit|NotebookEdit|edit_file)$/, PAGE = /^(browser_open|browser_click)$/;
const OPERATIONS: [RegExp, string][] = [
  [COMMAND, t("Command|noun")], [/^(Read|read_file)$/, t("Reading")], [/^(Write|write_file)$/, t("Writing")], [CHANGE, t("Change|noun")],
  [/^(Grep|Glob|WebSearch|ToolSearch|search|list_files)$/, t("Search|noun")], [/^WebFetch$/, t("Page|noun")], [PAGE, t("Page|noun")],
];
function parts({ text }: Message) {
  const [, name = "", what = ""] = text.match(/^(?:mcp__banco__)?([\w-]+)(?:: ([^]*))?$/) ?? [];
  return { name, what };
}
function Operation({ item }: { item: Message }) {
  const { name, what } = parts(item);
  if (!name) return item.text;
  const word = OPERATIONS.find(([names]) => names.test(name))?.[1] ?? words(name);
  return what ? <>{word} <code>{what}</code></> : word;
}

/** A command as a terminal shows it: the programs, what is between quotes and the variables have a colour. */
function Shell({ text }: { text: string }) {
  let first = true;
  return (
    <span className="cmd"><i>$</i><code>{text.split(/("(?:[^"\\]|\\.)*"?|'[^']*'?|\$\{[^}]*\}|\$\w+|&&|\|\|?|;|\s+)/).filter(Boolean).map((part, n) => {
      if (/^(&&|\|\|?|;)$/.test(part)) { first = true; return part; }
      if (!part.trim()) return part;
      const kind = /^["']/.test(part) ? "text" : part.startsWith("$") ? "var" : first ? "name" : "";
      first = false;
      return kind ? <span key={n} className={`sh-${kind}`}>{part}</span> : part;
    })}</code></span>
  );
}

/** Changes first, then commands, then the rest. What the agent asked for: how each one ended is not known here. */
function count(items: Message[]) {
  const names = items.map((item) => parts(item).name), changes = names.filter((name) => CHANGE.test(name)).length, commands = names.filter((name) => COMMAND.test(name)).length;
  const rest = items.length - changes - commands;
  return t("Asked for {0}", [
    changes === 1 ? t("1 change") : changes > 1 && t("{0} changes", changes),
    commands === 1 ? t("1 command") : commands > 1 && t("{0} commands", commands),
    rest === items.length ? t("{0} operations", rest) : rest === 1 ? t("1 other operation") : rest > 1 && t("{0} other operations", rest),
  ].filter(Boolean).join(", "));
}

function Tools({ items, shot }: { items: Message[]; shot?: ReactNode }) {
  return (
    <div className="op">
      <details className="tools">
        <summary><span className={items.length > 1 ? "kinds" : undefined}>{items.length > 1 ? count(items) : <>{items[0].author && `${items[0].author}: `}<Operation item={items[0]} /></>}</span><Icon name="chevron" /></summary>
        <ol className="sheet">{items.map((item) => <li key={item.id}>{item.author && <b>{item.author} </b>}{COMMAND.test(parts(item).name) ? <Shell text={parts(item).what} /> : <Operation item={item} />}</li>)}</ol>
      </details>{shot}
    </div>
  );
}

type Shot = { id: number; title: string; image: boolean; created_at: string };
/** The picture a group of operations took: the last one between its first page and what was said after it.
 * The list is read only when there is a page among the operations: it is long. */
function useShots(task: Task, groups: Message[][]) {
  const pages = groups.some((group) => group.some((item) => item.role === "tool" && PAGE.test(parts(item).name)));
  const { data } = useResource<Shot[]>(pages ? `tasks/${task.id}/evidence/` : null, (e) => e.type === "evidence" && e.task === task.id);
  return (at: number) => {
    const first = groups[at].find((item) => PAGE.test(parts(item).name)), next = groups[at + 1]?.[0];
    const taken = first && data?.filter(({ image, created_at }) => image && created_at >= first.created_at && (!next || created_at < next.created_at)).pop();
    if (!taken) return undefined;
    const url = `/api/tasks/${task.id}/evidence/${taken.id}/`;
    return <a className="thumb" href={url} target="_blank" rel="noreferrer" title={taken.title}><img loading="lazy" src={url} alt={taken.title} /></a>;
  };
}

/** What a request asks to allow starts under the line that says who waits. A request of files asks in its title, further up. */
const ASKED = ":scope:has(> h4) > h3, :scope > p + *";
/** How far down a request is read from: its start, or just enough further to see its buttons too, when they fit with the text that they allow. */
function startOf(request: Element, view: DOMRect) {
  const start = request.getBoundingClientRect().top - view.top - 4, text = request.querySelector(ASKED), buttons = request.querySelector(":scope > .row");
  if (!text || !buttons) return start;
  const end = buttons.getBoundingClientRect().bottom + 4;
  return end - text.getBoundingClientRect().top > view.height ? start : Math.max(start, end - view.bottom);
}

/** The conversation follows whoever is at its end. Who reads above stays there, and is told that something came. */
function useFollow(task: Task) {
  const talk = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const seen = useRef(0);
  const [fresh, setFresh] = useState(false);
  const shown = useRef<Element>(undefined);
  const goDown = () => {
    const box = talk.current?.parentElement;
    if (!box) return;
    const view = box.getBoundingClientRect(), asked = box.querySelector(".request") ?? undefined;
    // Who has read a long request down to its buttons is not taken back to its start.
    const read = asked && asked === shown.current && (asked.querySelector(ASKED) ?? asked).getBoundingClientRect().top < view.top;
    shown.current = asked;
    box.scrollTop = box.scrollHeight;
    // What is asked is read from its start: the buttons alone do not say what they allow.
    if (asked && !read) box.scrollTop += Math.min(0, startOf(asked, view));
    setFresh(false);
  };
  useEffect(() => {
    const box = talk.current!.parentElement!;
    // At the buttons of a request one is at the end: only the field for the reason is below.
    const look = () => { shown.current = box.querySelector(".request") ?? undefined; atEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80; if (atEnd.current) setFresh(false); };
    box.addEventListener("scroll", look);
    return () => box.removeEventListener("scroll", look);
  }, []);
  useEffect(() => {
    const arrived = task.messages.slice(seen.current);
    const mine = arrived.some((message) => message.role === "user");
    seen.current = task.messages.length;
    if (atEnd.current || mine) goDown(); else if (arrived.length || task.approvals.length) setFresh(true);
  }, [task.messages.length, task.approvals[0]?.id]);
  useEffect(() => {
    const watch = new ResizeObserver(() => { if (atEnd.current) goDown(); });
    watch.observe(talk.current!);
    watch.observe(talk.current!.parentElement!);
    return () => watch.disconnect();
  }, []);
  return { talk, fresh, goDown };
}

/** The messages as the page shows them: what the agent did between two answers is one line. */
function grouped(messages: Message[]) {
  const groups: Message[][] = [];
  for (const message of messages) {
    const last = groups[groups.length - 1];
    if (message.role === "tool" && last?.[0].role === "tool") last.push(message);
    else groups.push([message]);
  }
  return groups;
}

/** Whether this is the last answer of a turn that is over. */
function isLast(groups: Message[][], at: number, working: boolean) {
  const speaks = ([item]: Message[]) => item.role === "assistant" && !item.author, later = groups.slice(at + 1), next = later.findIndex(([item]) => item.role === "user");
  return speaks(groups[at]) && (next >= 0 || !working) && !later.slice(0, next < 0 ? undefined : next).some(speaks);
}

export function Conversation({ task, files, onOpen, text, setText, aside, quick, controls }: {
  task: Task; files: string[]; onOpen: (path: string, line?: number) => void; text: string; setText: (text: string | ((old: string) => string)) => void; aside: ReactNode; quick: ReactNode; controls: ReactNode;
}) {
  const { busy, run } = useAction();
  const [undoing, setUndoing] = useState<Message | null>(null);
  const { talk, fresh, goDown } = useFollow(task);
  const groups = grouped(task.messages);
  const working = task.status === "working" || task.status === "queued";
  const shot = useShots(task, groups);
  const known = useMemo(() => new Set(files), [files]);
  const opener = (name: string) => {
    const [, path, line] = name.match(/^(.+?)(?::(\d+))?$/) ?? [];
    return known.has(path) ? () => onOpen(path, line ? Number(line) : undefined) : undefined;
  };
  const send = async () => {
    if (busy || !text.trim()) return;
    setText(""); // At once: what is written meanwhile is the next message.
    if (!await run(() => api(`tasks/${task.id}/messages/`, "POST", { text }))) setText((later) => later ? `${text}\n\n${later}` : text);
  };
  return (
    <>
      {/* Always here: a reader of the screen hears only what changes in a place that it already knows. */}
      <p className="said" role="status">{task.approvals.length > 0 && <span key={task.approvals[0].id}>{t("The agent waits for your answer.")}</span>}</p>
      {/* The box where one writes is out of what scrolls: nothing that has the focus can end under it. */}
      <div className="window-body" tabIndex={0} role="region" aria-label={t("Messages")}><div className="talk" ref={talk}>
      {!task.messages.length && <p className="start"><Mark />{t("What shall we do?")}</p>}
      {groups.map((group, at) => group[0].role === "tool" ? <Tools key={group[0].id} items={group} shot={shot(at)} /> : (
        <article key={group[0].id} className={group[0].role}>
          <h3 className={group[0].role === "user" || !group[0].author ? "said" : ""}>{group[0].role === "user" ? t("You") : group[0].author || t("Agent")}</h3>
          {group[0].role === "user" ? <p className="plain">{group[0].text}</p> : <Rich text={group[0].text} opener={opener} />}
          {isLast(groups, at, working) && <div className="after"><Copy text={group[0].text} label={t("Copy the answer")} /><time dateTime={group[0].created_at}>{moment(group[0].created_at)}</time></div>}
          {group[0].checkpoint && !working && <button className="link" onClick={() => setUndoing(group[0])}>{t("Restore to before")}</button>}
        </article>
      ))}
      {/* One at a time, as in the backlog: a yes is for what was read. */}
      {task.approvals.slice(0, 1).map((approval) => <Request key={approval.id} approval={approval} task={task} />)}
      {task.error && <pre className="bad">{task.error}</pre>}
      {working && !task.approvals.length && (
        <p className="pulse"><i className="spin" />{task.status === "queued" ? t("Waiting for a free session") : t("Working")}
          {task.queued > 0 && task.status === "working" && t(", {0} queued", task.queued)}</p>
      )}
      </div></div>
      <div className="composer">
        {fresh && <button className="fresh" onClick={goDown}>{t("New messages")}</button>}
        {!working && task.queued > 0 && <p className="warn">{task.queued === 1 ? t("One message is still waiting: it goes before the next one you send.") : t("{0} messages are still waiting: they go before the next one you send.", task.queued)}</p>}
        <div className="box">
        <p className="place"><Icon name="files" /><span className="grow">{place(task)}</span>{aside}</p>
        <textarea id="message" aria-label={t("New instruction")} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={submitKey(send)}
          placeholder={working ? t("It will be read at the end of the current turn") : t("Say what to do. {0} to send", keys("⌘↩"))} />
        <div className="row">{quick}{controls}
          {working && <button className="stop" disabled={busy} onClick={() => run(() => api(`tasks/${task.id}/stop/`, "POST"))}>{t("Stop")}</button>}
          <button className="primary send" title={`${working ? t("Add to queue") : t("Send")} (${keys("⌘↩")})`} aria-label={working ? t("Add to queue") : t("Send")} disabled={busy || !text.trim()} onClick={send}><Icon name="send" /></button>
        </div></div>
      </div>
      {undoing && <Confirm title={t("Go back to before this point?")} action={t("Restore files")} onClose={() => setUndoing(null)}
        text={t("Every file goes back to how it was before this message, also what you changed by hand since then. The conversation and the commits stay, and you can undo this restore too.")}
        onYes={() => { const { id } = undoing; setUndoing(null); void run(() => api(`tasks/${task.id}/messages/${id}/restore/`, "POST"), t("Files restored.")); }} />}
    </>
  );
}

// --- agents ------------------------------------------------------------------------
const AGENT_STATE: Record<string, string> = { running: t("Active"), completed: t("Completed"), failed: t("Error"), stopped: t("Stopped") };

export function Agents({ task, available }: { task: Task; available: { name: string; description: string; source: string }[] }) {
  const { busy, run } = useAction();
  const setTeam = (team: string[]) => run(() => api(`tasks/${task.id}/`, "PATCH", { team }));
  return (
    <div className="stack">
      <h3>{t("Team for the next turns")}</h3>
      <div className="team">
        {available.map((agent) => (
          <label key={agent.name}>
            <input type="checkbox" checked={task.team.includes(agent.name)} disabled={busy}
              onChange={(e) => setTeam(e.target.checked ? [...task.team, agent.name] : task.team.filter((n) => n !== agent.name))} />
            <span><b>{agent.name}</b>{agent.source !== "banco" && <em> {agent.source === "user" ? t("yours") : t("from the project")}</em>}
              <small>{agent.description}</small></span>
          </label>
        ))}
      </div>
      <h3>{t("Activity")}</h3>
      {!task.agents.length && <p>{t("No subagents yet. The coordinator starts them when needed.")}</p>}
      <ul className="rows">
        {[...task.agents].reverse().map((agent) => (
          <li key={agent.id}>
            <div className="grow"><b>{agent.name}</b><small>{agent.description}</small>
              {agent.status === "running" && agent.activity && <code>{agent.activity}</code>}</div>
            <span className={`state ${agent.status}`}>{AGENT_STATE[agent.status]}</span>
            {agent.can_stop && <button disabled={busy} onClick={() => run(() => api(`tasks/${task.id}/agents/${agent.id}/stop/`, "POST"))}>{t("Stop")}</button>}
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- notes on lines ------------------------------------------------------------------
export function Note({ comment, task }: { comment: Comment; task: Task }) {
  const { busy, run } = useAction();
  const url = `tasks/${task.id}/comments/${comment.id}/`;
  return (
    <div className="note">
      <p className="plain">{comment.author && <b>{comment.author}: </b>}{comment.body}</p>
      <div className="row"><span className="grow">{comment.state === "draft" ? t("Not sent yet") : t("Sent to the agent")}</span>
        <button className="link" disabled={busy} onClick={() => run(() => api(url, comment.state === "draft" ? "DELETE" : "PATCH"))}>
          {comment.state === "draft" ? t("Delete") : t("Mark as resolved")}</button></div>
    </div>
  );
}

export function Draft({ task, path, draft, onChange, onClose }: { task: Task; path: string; draft: HalfComment; onChange: (body: string) => void; onClose: (added?: number) => void }) {
  const { busy, run } = useAction();
  const { body } = draft;
  const save = async () => {
    let added = 0;
    const send = async () => { ({ id: added } = await api<Comment>(`tasks/${task.id}/comments/`, "POST", { path, ...draft })); };
    if (body.trim() && await run(send)) onClose(added);
  };
  return (
    <div className="note">
      <textarea rows={2} aria-label={t("Comment on the line")} placeholder={t("What needs to change here?")} value={body} onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Escape" && !body.trim()) onClose(); submitKey(save)(e); }} />
      <div className="row"><button className="primary" disabled={busy || !body.trim()} onClick={save}>{t("Add comment")}</button><button onClick={() => onClose()}>{t("Cancel")}</button></div>
    </div>
  );
}

// --- commit window -------------------------------------------------------------------------
const CHECK_TEXT: Record<string, string> = {
  none: t("No checks configured"), missing: t("Checks to run"), running: t("Checks running"), stale: t("Checks to run again"), passed: t("All checks passed"),
};
export const checkText = ({ state, failed }: Task["gate"]["checks"]) => CHECK_TEXT[state] ?? (failed === 1 ? t("1 check failed") : t("{0} checks failed", failed));

/** What the number on the icon counts: in a copy it is the whole task, commits included. */
export const changedText = (count: number, inPlace: boolean) => inPlace
  ? count === 1 ? t("1 changed file") : t("{0} changed files", count)
  : count === 1 ? t("1 changed file in the task") : t("{0} changed files in the task", count);

/** A name or a folder that may go on a new line, but only between its words. */
const breaking = (text: string) => text.split(/(?<=[_/-])/).map((word, at) => <Fragment key={at}>{at > 0 && <wbr />}{word}</Fragment>);

/** What goes in the commit and what it says, kept while the window is closed. */
function useDraft(task: Task, files: DiffFile[]) {
  const [ticks, setTicks] = useStored<Record<string, boolean>>(`banco-ticks-${task.id}`, {});
  const proposal = task.commit_message;
  const [draft, setDraft] = useStored(`banco-commit-${task.id}`, { proposal, text: proposal });
  const written = !!draft.text.trim() && draft.text !== draft.proposal;
  // A new file may be private: it waits for a tick.
  const ticked = (file: DiffFile) => !task.in_place || (ticks[file.path] ?? file.status !== "added");
  return {
    ticked, chosen: files.filter(ticked),
    // Forgets the files no longer listed: one that comes back there is new again.
    settle: () => setTicks((old) => Object.fromEntries(files.map((file) => [file.path, old[file.path] ?? file.status !== "added"]))),
    // What was committed is no longer a text to keep.
    restart: () => setDraft({ proposal, text: task.in_place ? "" : proposal }),
    tick: (some: DiffFile[], on: boolean) => setTicks((old) => ({ ...old, ...Object.fromEntries(some.map((file) => [file.path, on])) })),
    // A new proposal takes the place of the one before, never of what the user wrote.
    message: written || draft.proposal === proposal ? draft.text : proposal,
    setMessage: (text: string) => setDraft({ proposal: written ? draft.proposal : proposal, text }),
    newer: written && draft.proposal !== proposal && draft.text !== proposal ? proposal : "",
    take: () => setDraft({ proposal, text: proposal }),
  };
}

/** Whoever forgets a file finds out here, not from a colleague. */
const named = (files: DiffFile[], phrase: (names: string) => string) => {
  const names = files.slice(0, 3).map((file) => file.path.split("/").pop()).join(", ");
  return files.length ? ` ${phrase(files.length > 3 ? t("{0} and {1} more", names, files.length - 3) : names)}` : "";
};

/** Checks that stop nothing: all passed, or none to run. */
const clear = ({ checks }: Task["gate"]) => checks.state === "passed" || checks.state === "none";

/** Why there is no commit yet, one reason at a time. The server decides: this says it in words. */
function whyNot({ gate, in_place, status }: Task, unsaved: string, some: boolean, message: string, unread: boolean) {
  if (unsaved) return unsaved;
  if (!gate.ready) {
    // In the folder of the project checks and comments warn: only an agent at work stops a commit.
    const idle = status !== "working" && status !== "queued";
    if (!in_place && idle && gate.open_comments) return gate.open_comments === 1 ? t("Resolve the open comment") : t("Resolve the {0} open comments", gate.open_comments);
    if (!in_place && idle && !clear(gate)) return t("The checks must pass first");
    return t("The agent is working");
  }
  // Nothing is listed when the changes could not be read: there is nothing to tick.
  if (!some) return unread ? t("The changes cannot be read: see above") : t("Tick at least one file");
  return message.trim() ? "" : t("Write the message");
}

// taste-exempt: one form, where what is ticked, written and missing decides every line and every button; splitting it is a rework of its own, not part of a fix.
export function Commit({ task, base, files, reading, problem, onRefresh, providers, unsaved, onOpen, onChecks, onMerge }: {
  task: Task; base: string; files: DiffFile[]; /** The list is not yet that of the files as they are. */ reading: boolean; /** Why the changes could not be read. */ problem: string; /** Ends when the task and its changes are those of now. */ onRefresh: () => Promise<void>; providers: Provider[]; unsaved: string; onOpen: (path: string) => void; onChecks: () => void; onMerge: () => Promise<void>;
}) {
  const { busy, run } = useAction();
  const { gate } = task;
  const [last, setLast] = useStored("banco-reviewer", 0);
  // Who is picked here is kept apart: only what comes from memory avoids the author.
  const [picked, setPicked] = useState(0);
  const [amend, setAmend] = useState(false);
  const [undoing, setUndoing] = useState("");
  const [retrying, setRetrying] = useState(false);
  const [committed, setCommitted] = useState(false);
  // What was pressed may be gone: the keyboard goes to the first thing of the list or, after a commit, to what takes it back.
  const hold = useFocusBack(busy || retrying ? "busy" : "", committed && gate.can_undo ? "#uncommit" : ".commit :is(summary,input,button):not(:disabled)");
  /** A command ends when the window shows what it did. */
  const act = (action: () => Promise<unknown>, done?: string, commits = false) => {
    hold();
    setCommitted(commits);
    return run(async () => { try { await action(); } finally { await onRefresh(); } }, done);
  };
  const retry = async () => { hold(); setCommitted(false); setRetrying(true); await onRefresh(); setRetrying(false); };
  const pick = task.in_place;
  const { ticked, chosen: chosenFiles, tick, settle, restart, message, setMessage, newer, take } = useDraft(task, files);
  const added = pick ? files.filter((file) => file.status === "added") : [];
  // Git closes a merge with the files it brought, ticked or not.
  const operation = task.repository?.operation;
  // A merge closes with a commit of its own, and before the first one there is none to add to.
  const amendable = !operation && !isUnborn(task);
  const commit = (push: boolean) => act(async () => {
    const paths = operation || chosenFiles.length < files.length ? chosenFiles.flatMap((file) => [...new Set([file.path, file.old_path])]) : undefined;
    await api(`tasks/${task.id}/commit/`, "POST", { message, tree: gate.tree, amend: amend && amendable, paths });
    setAmend(false);
    restart();
    if (task.in_place) settle();
    if (push) await api(`tasks/${task.id}/push/`, "POST", {});
  }, (push ? t("Commit created and pushed.") : t("Commit created.")) + (operation ? "" : named(files.filter((file) => !ticked(file)), (names) => t("Left out: {0}.", names))), true);
  const call = (action: string, body?: object, done?: string) => act(() => api(`tasks/${task.id}/${action}/`, "POST", body ?? {}), done);
  const working = task.status === "working" || task.status === "queued";
  const drafts = task.comments.filter((c) => c.state === "draft").length;
  const chosen = reviewerFor(providers, task.provider, last, picked);
  const some = chosenFiles.length > 0 || !!operation;
  // One answer for the two buttons and for the key.
  const missing = whyNot(task, unsaved, some, message, !!problem && !files.length);
  const committable = !busy && !missing;
  // What is committed in a copy still has to reach the branch of the project.
  const kept = !pick && gate.committed;
  const checked = clear(gate);
  const mergeable = kept && checked && !gate.open_comments && !task.request_url;
  // One filled button: the next step of what is ticked.
  const next = drafts ? "comments" : gate.changed && some ? "commit" : gate.can_push ? "push" : "merge";
  const checksLine = <li className={checked ? "" : "warn"}><button className="link" onClick={onChecks}>{checkText(gate.checks)}</button></li>;
  const commentsLine = <li className={gate.open_comments ? "warn" : ""}>{gate.open_comments ? gate.open_comments === 1 ? t("1 open comment") : t("{0} open comments", gate.open_comments) : t("No open comments")}</li>;
  const row = (file: DiffFile) => {
    const notes = task.comments.filter((c) => c.path === file.path && c.state !== "resolved").length;
    return (
      <li key={file.path}>{pick && <label className="tick"><input type="checkbox" aria-label={t("Include {0}", file.path)} checked={ticked(file)} onChange={(e) => tick([file], e.target.checked)} /></label>}<button onClick={() => onOpen(file.path)} title={file.path}>
        <FileIcon path={file.path} /><span className="titled"><span className={`name ${file.status}`}>{breaking(file.path.split("/").pop()!)}</span>
        <span className="where">{breaking(file.path.split("/").slice(0, -1).join("/"))}</span></span>
        {notes > 0 && <span className="badge">{notes}</span>}<Letter status={file.status} /><span className="count">+{file.added} −{file.removed}</span></button>{pick && <button className="icon" title={t("Discard changes")} aria-label={t("Discard changes to {0}", file.path)} disabled={busy || working} onClick={() => setUndoing(file.path)}><Icon name="undo" /></button>}</li>
    );
  };
  const list = <>
    {problem && <Failure text={retrying ? t("Reading the changes…") : problem} onRetry={() => { if (!retrying) void retry(); }} />}
    {(files.length > 0 || !problem) && <ul className="changes">
      {files.filter((file) => !added.includes(file)).map(row)}
      {added.length > 0 && <li className="new"><label className="tick"><input type="checkbox" checked={added.every(ticked)} onChange={(e) => tick(added, e.target.checked)} /><span>{t("All new files ({0})", added.length)}{operation && `. ${t("Those of the {0} go in anyway", operation)}`}</span></label></li>}
      {added.map(row)}
      {/* One line for both, so that the change from one to the other is announced. */}
      {!files.length && <li className="empty"><span role="status">{reading ? t("Reading the changes…") : t("No changes")}</span></li>}
    </ul>}
  </>;
  return (
    <div className="window-body commit">
      {kept && files.length ? <details><summary>{t("Files of the task")}</summary>{list}</details> : list}
      {drafts > 0 && <button className="primary" disabled={busy} onClick={() => call("comments/send")}>{drafts === 1 ? t("Send the comment to the agent") : t("Send {0} comments to the agent", drafts)}</button>}
      {gate.changed && <div className="row review">
        <select id="reviewer" aria-label={t("Reviewer")} value={chosen} onChange={(e) => { setPicked(Number(e.target.value)); setLast(Number(e.target.value)); }}>{providers.map((p) => <option key={p.id} value={p.id}>{choiceOf(p)}</option>)}</select>
        <button disabled={busy || working || task.reviewing} onClick={() => call("review", { provider: chosen })}>{task.reviewing ? t("Review in progress…") : t("Request review")}</button>
      </div>}
      {gate.changed ? <>
        <textarea id="commit" className="mono" rows={5} aria-label={t("Commit message")} placeholder={t("Say what changes: the commit needs it")} value={message} onChange={(e) => setMessage(e.target.value)} onKeyDown={submitKey(() => { if (committable) void commit(false); })} />
        {newer && <div className="row"><button title={newer} onClick={take}>{t("Use the proposed message")}</button></div>}
        <ul className="gates">
          {checksLine}{commentsLine}
        </ul>
        <button className={next === "commit" ? "primary" : ""} title={t("Commit ({0})", keys("⌘↩"))} aria-describedby={missing ? "commit-why" : undefined} disabled={!committable} onClick={() => void commit(false)}>{t("Commit")}</button>
        {missing && <p id="commit-why" className={unsaved ? "warn" : "muted"}>{missing}</p>}
        {task.in_place && <div className="row"><button aria-describedby={missing ? "commit-why" : undefined} disabled={!committable || !task.repository?.remote} onClick={() => void commit(true)}>{t("Commit and push")}</button>
          {amendable && <label className="check"><input type="checkbox" checked={amend} onChange={(e) => setAmend(e.target.checked)} /> {t("Amend last commit")}</label>}</div>}
      </> : <>
        <p className="empty">{kept ? <>{t("The commit is in the copy of the task.")} {gate.can_undo ? t("It is not in {0} yet.", base) : onNoBranch(task) ? t("It cannot be undone from here: the copy is on no branch, the commit is already elsewhere too, or Banco did not make it.") : t("It can no longer be undone from here: it is already in {0}, on the remote or in another branch, or Banco did not make it.", base)}</> : gate.committed ? t("Committed to {0}", task.branch) : t("Commit becomes available when there is a change.")}</p>
        {kept && (!checked || gate.open_comments > 0) && <ul className="gates">{!checked && checksLine}{gate.open_comments > 0 && commentsLine}</ul>}
      </>}
      <div className="row">
        {gate.can_push && <button className={next === "push" ? "primary" : ""} disabled={busy} onClick={() => call("push", undefined, t("Branch pushed to the remote.") + named(pick ? files : [], (names) => t("Not committed: {0}.", names)))}>{t("Push")}</button>}
        {mergeable && <button className={next === "merge" ? "primary" : ""} disabled={busy} onClick={() => void run(onMerge)}>{t("Merge into…")}</button>}
        {gate.can_undo && <button id="uncommit" disabled={busy} onClick={() => call("uncommit", undefined, t("Commit undone, changes kept."))}>{t("Undo commit")}</button>}
        {undoing && <Confirm title={t("Discard the changes?")} text={t("{0} goes back to how it was in the last commit. If it is a new file, it is deleted.", undoing)} action={t("Discard changes")} onClose={() => setUndoing("")}
          onYes={() => { const file = files.find((item) => item.path === undoing)!; setUndoing(""); void call("git", { action: "rollback", paths: [...new Set([file.path, file.old_path])] }); }} />}
        {task.request_url && <a href={task.request_url} target="_blank" rel="noreferrer">{t("Open merge request")}</a>}
      </div>
    </div>
  );
}

// --- checks ---------------------------------------------------------------------------
const CHECK_STATE = { running: t("Running"), passed: t("Passed"), failed: t("Failed") };

export function Checks({ task, onSettings }: { task: Task; onSettings: () => void }) {
  const { busy, run } = useAction();
  const { state } = task.gate.checks;
  const working = task.status === "working" || task.status === "queued";
  return (
    <div className="stack">
      {state === "none" && <p>{t("The project has no checks. Without them, the commit relies only on your reading of the diff.")}</p>}
      {state === "missing" && <p>{t("Checks not run yet on this task.")}</p>}
      {state === "stale" && <p className="warn">{t("The code has changed since the last run: run them again before committing.")}</p>}
      <ul className="rows">
        {task.checks.map((check) => (
          <li key={check.id} className="wrap">
            <span className={`state ${check.status}`}>{CHECK_STATE[check.status]}</span>
            <code className="grow">{check.command}</code>
            {check.status !== "running" && <span className="muted">{check.seconds.toLocaleString(language)} s</span>}
            {check.status === "failed" && (
              <button className="primary" disabled={busy || working} onClick={() => run(() => api(`tasks/${task.id}/checks/${check.id}/fix/`, "POST"), t("Error sent to the agent."))}>
                {t("Send the error to the agent")}
              </button>
            )}
            {check.output && <details open={check.status === "failed"}><summary>{t("Output")}</summary><pre className={check.status === "failed" ? "bad" : ""}>{check.output}</pre></details>}
          </li>
        ))}
      </ul>
      <div className="row">
        {state !== "none" && <button disabled={busy || working || state === "running"} onClick={() => run(() => api(`tasks/${task.id}/checks/run/`, "POST"))}>{t("Run all")}</button>}
        <button onClick={onSettings}>{t("Edit checks")}</button>
      </div>
    </div>
  );
}
