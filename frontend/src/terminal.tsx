import { t } from "./i18n";
import { FitAddon } from "@xterm/addon-fit";
import { Terminal as XTerm } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useRef, useState } from "react";
import { type Task, emit, useLive } from "./api";
import { Icon } from "./icons";
import { Tabs } from "./ui";

/** A line to run in the shell with this name. Running it again replaces what is going on there. */
export type ShellCommand = { name: string; text: string };

const bytes = (data: string) => Uint8Array.from(data, (char) => char.charCodeAt(0));

export function Terminals({ task, command, onSent }: { task: Task; command: ShellCommand | null; onSent: () => void }) {
  const [names, setNames] = useState<string[] | null>(null);
  const [active, setActive] = useState("");
  // Asked for here, and not in the news of the server yet: news that left before must not take them away, nor the choice with them.
  const asked = useRef(new Set<string>());
  const list = () => emit({ type: "terminal.list", task: task.id });
  useEffect(() => { asked.current.clear(); list(); }, [task.id]);
  useLive((event) => {
    if (event.type === "reconnected") list();
    if (event.type === "terminals" && event.task === task.id) { event.names!.forEach((name) => asked.current.delete(name)); setNames([...event.names!, ...asked.current]); }
  });
  const show = (name: string) => {
    if (!names?.includes(name)) { asked.current.add(name); setNames((old) => [...(old ?? []), name]); }
    setActive(name);
  };
  const add = () => {
    let number = 1;
    while (names?.includes(t("Terminal {0}", number))) number++;
    show(t("Terminal {0}", number));
  };
  /** One that the server never opened has nobody to say that it is closed. */
  const close = (name: string) => {
    if (asked.current.delete(name)) setNames((old) => old!.filter((item) => item !== name));
    emit({ type: "terminal.close", task: task.id, name });
  };
  const first = useRef(true);
  useEffect(() => {
    if (!names) return;
    if (command) show(command.name);
    else if (!names.length && first.current) add();
    else if (!names.includes(active)) setActive(names.at(-1) ?? "");
    first.current = false;
  }, [names, command]);
  if (!names) return null;
  return (
    <div className="fill terminals">
      <div className="shells">
        <Tabs label={t("Open terminals")} className="shell-tabs" items={names} active={active} closing={t("Close, and stop what is running")} onPick={setActive} onClose={close}>{(name) => name}</Tabs>
        <button className="icon" title={t("New terminal")} aria-label={t("New terminal")} onClick={add}><Icon name="plus" /></button>
      </div>
      {names.includes(active) ? <Shell key={active} task={task} name={active} command={command?.name === active ? command.text : ""} onSent={onSent} /> : <p className="empty">{t("No open terminals")}</p>}
    </div>
  );
}

function Shell({ task, name, command, onSent }: { task: Task; name: string; command: string; onSent: () => void }) {
  const host = useRef<HTMLDivElement>(null);
  const terminal = useRef<XTerm>(null);
  const [ready, setReady] = useState(false);
  const send = (type: string, values: object = {}) => emit({ type: `terminal.${type}`, task: task.id, name, ...values });
  useEffect(() => {
    if (!ready || !command) return;
    // Ctrl+C ends the previous run in this shell, Ctrl+U clears a half-typed line.
    send("input", { data: "\u0003" });
    window.setTimeout(() => send("input", { data: `\u0015${command}\r` }), 350);
    onSent();
  }, [ready, command]);
  useEffect(() => {
    const xterm = new XTerm({ fontFamily: '"JetBrains Mono Variable", monospace', fontSize: 13, cursorBlink: true, theme: { background: "#101114", foreground: "#eeeef0" } });
    const fit = new FitAddon();
    xterm.loadAddon(fit);
    xterm.open(host.current!);
    terminal.current = xterm;
    xterm.onData((data) => send("input", { data }));
    xterm.onResize(({ rows, cols }) => send("resize", { rows, columns: cols }));
    const observer = new ResizeObserver(() => fit.fit());
    observer.observe(host.current!);
    send("open");
    // A terminal opened to run something does not take the keyboard from who is writing.
    if (!command) xterm.focus();
    return () => { observer.disconnect(); xterm.dispose(); };
  }, []);
  useLive((event) => {
    const xterm = terminal.current;
    if (event.type === "reconnected") send("open");
    if (!xterm || event.task !== task.id || event.name !== name) return;
    if (event.type === "terminal_replay") {
      xterm.reset();
      xterm.write(bytes(event.data!));
      send("resize", { rows: xterm.rows, columns: xterm.cols });
      setReady(true);
    } else if (event.type === "terminal") xterm.write(bytes(event.data!));
  });
  return <div className="shell" ref={host} />;
}
