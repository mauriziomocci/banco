import { language, t } from "./i18n";
import { useEffect, useState } from "react";
import { type DiffFile, api, useResource } from "./api";
import { FileIcon } from "./icons";
import { DiffText } from "./changes";
import { Dialog, useAction } from "./ui";

export type Version = { id: string; date: string; label: string };
const when = (value: string) => new Date(value).toLocaleString(language, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export function LocalHistory({ taskId, path, locked, onRestored, onClose }: { taskId: number; path: string; locked: boolean; onRestored: () => Promise<void>; onClose: () => void }) {
  const { busy, run } = useAction();
  const url = `tasks/${taskId}/history/?path=${encodeURIComponent(path)}`;
  const { data, error } = useResource<Version[]>(url, () => false);
  const [picked, setPicked] = useState("");
  const [files, setFiles] = useState<DiffFile[] | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => { if (!picked && data?.length) setPicked(data[0].id); }, [data]);
  // The last version picked wins, however late the others answer.
  useEffect(() => {
    let left = false;
    setFiles(null); setProblem("");
    if (picked) api<DiffFile[]>(`${url}&version=${picked}`).then((found) => { if (!left) setFiles(found); }, (reason: Error) => { if (!left) setProblem(reason.message); });
    return () => { left = true; };
  }, [picked]);
  const restore = () => run(async () => { await api(`tasks/${taskId}/history/`, "POST", { path, version: picked }); await onRestored(); onClose(); }, t("Version restored."));
  return (
    <Dialog title={t("Local history: {0}", path.split("/").pop())} onClose={onClose}>
      {(error || problem) && <pre className="bad">{error || problem}</pre>}
      {data && !data.length ? <p className="empty">{t("No versions. Banco keeps one before every change, for 60 days.")}</p> : <div className="versions">
        <ul className="folders">{data?.map((item) => <li key={item.id}><button className="name" aria-current={item.id === picked || undefined} onClick={() => setPicked(item.id)}><time>{when(item.date)}</time><span>{item.label}</span></button></li>)}</ul>
        <div><p className="muted">{t("From that version to today")}</p>{files?.map((file) => file.lines.length ? <DiffText key={file.path} file={file} /> : <p key={file.path} className="empty">{t("Same as now")}</p>)}</div></div>}
      {picked && <div className="row"><button className="primary" disabled={busy || locked} onClick={() => void restore()}>{t("Restore this version")}</button></div>}
    </Dialog>
  );
}

export function Deleted({ taskId, onPick, onClose }: { taskId: number; onPick: (path: string) => void; onClose: () => void }) {
  const { data } = useResource<{ path: string; date: string; label: string }[]>(`tasks/${taskId}/history/`, () => false);
  return (
    <Dialog title={t("Recently deleted files")} onClose={onClose}>
      <ul className="folders">{data?.map((item) => <li key={item.path}><button className="name" onClick={() => onPick(item.path)}><FileIcon path={item.path} /><span>{item.path}</span></button><time className="muted">{when(item.date)}</time></li>)}{data && !data.length && <li className="empty">{t("No files deleted by Banco")}</li>}</ul>
    </Dialog>
  );
}
