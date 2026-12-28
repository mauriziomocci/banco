import { t } from "./i18n";
import { useCallback, useEffect, useRef, useState } from "react";

export type Provider = {
  id: number; name: string; kind: "subscription" | "anthropic" | "openai" | "anthropic_compatible";
  base_url: string; model: string; context_tokens: number; is_default: boolean; has_key: boolean;
};
export type RunConfig = { name: string; type: "python" | "shell"; command: string; interpreter: string };
export type Interpreter = { id: string; name: string };
export type Project = {
  id: number; name: string; path: string; base_branch: string; checks: string[];
  auto_checks: boolean; instructions: string; setup_command: string; run_configs: RunConfig[];
  interpreter: string; interpreter_python: string;
  debug_attach: string; debug_remote_root: string;
};
export type WorkState = "backlog" | "todo" | "doing" | "blocked" | "review" | "done";
/** A card. The column of one that has a line in tasks.md is null: it is in the line. */
export type WorkItem = {
  id: number; epic: string; number: string; title: string; description: string; state: WorkState | null; priority: string; task: number | null; attached: boolean;
  author: string; comments: number; created_at: string;
};
export type WorkComment = { id: number; author: string; body: string; mine: boolean; created_at: string };
/** A line of tasks.md. `raw` is the whole line as it was read, to know later whether it is still the same. */
export type EpicLine = { line: number; raw: string; number: string; title: string; details: string; state: WorkState; done: boolean; proven: boolean; evidence: number[]; waits: string[]; card: number | null };
export type EpicGroup = { line: number; title: string; story: string; priority: string; items: EpicLine[] };
/** An epic in one copy. Its column is null once the board shows its items. */
export type Epic = {
  path: string; title: string; task: number | null; copy: string; busy: boolean; conflict: boolean; error: string; state: WorkState | null; groups: EpicGroup[];
};
export type AgentSpec = { name: string; description: string; source: "banco" | "user" | "project" };
export type TaskItem = { id: number; project: number; title: string; state: string; in_place: boolean; lead: number | null; parent: number | null; archived: boolean };
/** The connection every Banco starts with, under the name of its first version too: nobody typed it. */
const FIRST = /^(Claude subscription|Abbonamento Claude)$/;
/** Its version is in the name. When nothing is chosen `id` and `name` are empty: the settings of Claude Code decide. */
export type Model = { id: string; name: string; efforts: string[] };
export const nameOf = (item: Pick<Provider, "name">) => FIRST.test(item.name) ? t("Claude subscription") : item.name;
/** The folder of the project is not a task somebody named: its title follows the language. */
export const titleOf = (item: Pick<TaskItem, "title" | "in_place">) => item.in_place ? t("Project folder") : item.title;
export type Message = { id: number; role: "user" | "assistant" | "tool" | "system"; author: string; text: string; checkpoint: string; created_at: string };
export type AgentRun = {
  id: number; name: string; description: string; activity: string; status: string; can_stop: boolean;
};
export type Question = {
  question: string; header?: string; multiSelect?: boolean;
  options: { label: string; description?: string }[];
};
export type Approval = { id: number; tool: string; payload: Record<string, unknown> };
export type Comment = {
  id: number; path: string; line: number; side: "new" | "old"; line_text: string; body: string; author: string;
  state: "draft" | "sent" | "resolved";
};
export type Check = {
  id: number; command: string; status: "running" | "passed" | "failed"; output: string;
  exit_code: number | null; seconds: number;
};
export type Gate = {
  checks: { state: string; failed: number; total: number }; open_comments: number;
  changed: boolean; tree: string; committed: boolean; can_undo: boolean; can_push: boolean;
  ready: boolean;
};
export type Task = {
  id: number; project: number; provider: number; model: string; effort: string; title: string; branch: string;
  base_commit: string; in_place: boolean; repository: { operation: string; conflicts: string[]; remote: boolean; upstream: boolean; ahead: number; behind: number } | null;
  worktree: string; status: "idle" | "queued" | "working" | "failed"; error: string;
  permission_mode: string; team: string[]; commit_message: string; commit_sha: string;
  pushed_sha: string; breakpoints: Record<string, number[]>; messages: Message[];
  agents: AgentRun[]; approvals: Approval[]; comments: Comment[]; checks: Check[]; gate: Gate;
  plan: string; plan_state: "" | "writing" | "draft" | "approved";
  queued: number; reviewing: boolean; request_url: string; /** Whether the merge request can be opened from here. */ gitlab: boolean;
};
export type DiffLine = { kind: "hunk" | "add" | "del" | "ctx"; old: number | null; new: number | null; text: string };
export type DiffFile = {
  path: string; old_path: string; status: string; binary: boolean; added: number; removed: number;
  truncated: boolean; lines: DiffLine[];
};
type Branch = { name: string; upstream: string; track: string; date: string };
export type Repository = { current: string; local: Branch[]; remote: Branch[]; stashes: { ref: string; text: string; date: string }[] };
export type LogRow = { sha: string; merge: boolean; author: string; date: string; refs: string[]; subject: string };
export type BlameLine = { sha: string; author: string; time: string; summary: string };
export type SourceFile = {
  path: string; content: string; uses: { line: number; path: string }[]; used_by: string[];
};
export type Variable = { name: string; value: string; type: string; ref: number };
export type DebugView = {
  state: "off" | "starting" | "running" | "stopped" | "ended"; reason?: string; error?: string;
  output?: string; variables: Variable[];
  frames: { id: number; name: string; line: number; path: string; file: string }[];
};
export type DockerView = {
  available: boolean; error: string; compose: string; dockerfile: boolean; running: string; log: string;
  services: { name: string; state: string; health: string; status: string; ports: number[] }[];
  container: { name: string; state: string; ports: number[] } | null;
};
export type Hit = { path: string; line: number; text: string };
export type Endpoint = { route: string; name: string; view: string; path: string; line: number; methods: string[] };
export type DjangoInfo = { django: boolean; endpoints: Endpoint[]; commands: { name: string; app: string }[] };
export type HttpAnswer = { status: number; reason: string; ms: number; headers: Record<string, string>; body: string };
export type System = {
  host: string; claude: { logged_in: boolean; plan?: string }; ide: boolean;
};

let token = "";
export const setToken = (value: string) => { token = value; };

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

function readable(data: unknown): string {
  if (data && typeof data === "object") {
    if ("detail" in data) return String(data.detail);
    return Object.values(data).flat().map(String).join(" ");
  }
  return t("The server returned an error.");
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/${path}`, {
      method,
      headers: { "X-CSRFToken": token, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(t("The server is not responding."), 0);
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 403 && path !== "auth/") window.dispatchEvent(new Event("banco:logout"));
    throw new ApiError(readable(data), response.status);
  }
  return data as T;
}

// --- live events --------------------------------------------------------------
export type LiveEvent = { type: string; task?: number; data?: string; text?: string; name?: string; names?: string[] };
const listeners = new Set<(event: LiveEvent) => void>();
let socket: WebSocket | null = null;
let closing = false;

export function connect(onStatus: (online: boolean) => void) {
  closing = false;
  let retry: number;
  const open = () => {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}/ws/`);
    socket.onopen = () => {
      onStatus(true);
      listeners.forEach((listener) => listener({ type: "reconnected" }));
    };
    socket.onmessage = (message) => {
      const event = JSON.parse(message.data) as LiveEvent;
      listeners.forEach((listener) => listener(event));
    };
    socket.onclose = ({ code }) => {
      if (closing) return;
      // The session ended in another window: to try again would be of no use.
      if (code === 4401) { window.dispatchEvent(new Event("banco:logout")); return; }
      onStatus(false);
      retry = window.setTimeout(open, 1500);
    };
  };
  open();
  return () => { closing = true; clearTimeout(retry); socket?.close(); };
}

export const emit = (event: Record<string, unknown>) => {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(event));
};

export function useLive(handler: (event: LiveEvent) => void) {
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    const listener = (event: LiveEvent) => latest.current(event);
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  }, []);
}

/** Load a resource and reload it, at most every 150 ms, when a matching event arrives. */
export function useResource<T>(path: string | null, matches: (event: LiveEvent) => boolean) {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string }>(
    { path: null, data: null, error: "" });
  const timer = useRef<number>(undefined);
  const running = useRef<Promise<void> | null>(null);
  const again = useRef(false);

  // Who asks while it is reading waits for the reading that comes after: this one may have the state of before.
  const reload = useCallback(async () => {
    if (!path) return;
    if (running.current) { again.current = true; return running.current; }
    return running.current = read(path);
  }, [path]);
  const read = async (path: string) => {
    try {
      const data = await api<T>(path);
      setState({ path, data, error: "" });
    } catch (error) {
      setState((old) => ({ path, data: old.path === path ? old.data : null, error: (error as Error).message }));
    } finally {
      running.current = null;
    }
    if (again.current) { again.current = false; await latest.current(); }
  };
  const latest = useRef(reload);
  latest.current = reload;

  useEffect(() => { void reload(); }, [reload]);
  useLive((event) => {
    if (event.type !== "reconnected" && !matches(event)) return;
    clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void latest.current(), 150);
  });
  const current = state.path === path;
  return { data: current ? state.data : null, error: current ? state.error : "", reload };
}
