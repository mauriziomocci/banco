import { useEffect, useState } from "react";
import { type DiffFile, type LogRow, type Task, api } from "./api";
import { t } from "./i18n";
import { FileIcon } from "./icons";
import { Letter } from "./ui";

export function DiffText({ file }: { file: DiffFile }) {
  if (file.binary) return <p className="muted">{t("Binary file")}</p>;
  return <pre className="history-diff">{file.lines.map((line, index) => <span key={index} className={line.kind}>{line.kind === "hunk" ? `⋯ ${line.text}` : `${{ add: "+", del: "-", ctx: " " }[line.kind]}${line.text}`}{"\n"}</span>)}{file.truncated && "…"}</pre>;
}

// Git keeps the new files of a stash in a commit of their own, with this name: without it they would not be seen.
const NEW_FILES = "untracked files on ";

/** What is in a stash, read without taking it back. */
export function Stashed({ task, name }: { task: Task; name: string }) {
  const [files, setFiles] = useState<DiffFile[] | null>(null);
  const [problem, setProblem] = useState("");
  const read = async () => {
    const log = `tasks/${task.id}/log/`, rows = (text: string) => api<LogRow[]>(`${log}?${new URLSearchParams({ ref: name, text })}`);
    const [[changed], named] = await Promise.all([rows(""), rows(NEW_FILES)]);
    const added = named.find((row) => row.subject.startsWith(NEW_FILES));
    const parts = await Promise.all([changed, ...added ? [added] : []].map((row) => api<{ files: DiffFile[] }>(`${log}${row.sha}/`)));
    setFiles(parts.flatMap((part) => part.files));
  };
  useEffect(() => { read().catch((reason: Error) => setProblem(reason.message)); }, []);
  if (problem) return <p className="stashed bad" role="alert">{problem}</p>;
  if (!files) return <p className="stashed pulse">{t("One moment…")}</p>;
  return <div className="stashed">{files.map((file) => <details key={file.path} open={files.length === 1}>
    <summary><FileIcon path={file.path} /> <b className={file.status}>{file.path}</b> <Letter status={file.status} /></summary><DiffText file={file} /></details>)}</div>;
}
