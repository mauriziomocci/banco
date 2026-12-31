import { useEffect, useState } from "react";
import { type DiffFile, type LogRow, type Task, api } from "./api";
import { t } from "./i18n";
import { FileIcon } from "./icons";
import { Letter } from "./ui";

export function DiffText({ file }: { file: DiffFile }) {
  if (file.binary) return <p className="muted">{t("Binary file")}</p>;
  return <pre className="history-diff">{file.lines.map((line, index) => <span key={index} className={line.kind}>{line.kind === "hunk" ? `⋯ ${line.text}` : `${{ add: "+", del: "-", ctx: " " }[line.kind]}${line.text}`}{"\n"}</span>)}{file.truncated && "…"}</pre>;
}

/** What is in a stash, its new files too, read without taking it back. */
export function Stashed({ task, name }: { task: Task; name: string }) {
  const [files, setFiles] = useState<DiffFile[] | null>(null);
  const [problem, setProblem] = useState("");
  const read = async () => {
    const log = `tasks/${task.id}/log/`, [{ sha }] = await api<LogRow[]>(`${log}?${new URLSearchParams({ ref: name })}`);
    setFiles((await api<{ files: DiffFile[] }>(`${log}${sha}/`)).files);
  };
  useEffect(() => { read().catch((reason: Error) => setProblem(reason.message)); }, []);
  if (problem) return <p className="stashed bad" role="alert">{problem}</p>;
  if (!files) return <p className="stashed pulse">{t("One moment…")}</p>;
  return <div className="stashed">{files.map((file) => <details key={file.path} open={files.length === 1}>
    <summary><FileIcon path={file.path} /> <b className={file.status}>{file.path}</b> <Letter status={file.status} /></summary><DiffText file={file} /></details>)}</div>;
}
