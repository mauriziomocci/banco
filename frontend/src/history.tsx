import { language, t } from "./i18n";
import { useEffect, useState } from "react";
import { type DiffFile, api, useResource } from "./api";
import { FileIcon } from "./icons";
import { DiffText } from "./git";
import { Dialog, useAction } from "./ui";

type Version = { id: string; date: string; label: string };
const when = (value: string) => new Date(value).toLocaleString(language, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

/** The version with every mark of git still there: the two sides of a conflict, to be read again next to what came out of it.
 * A conflict resolved one block at a time leaves versions with fewer marks: the one with most is the start, the newest if there are two. */
async function inConflict(url: string, versions: Version[]): Promise<string> {
  let best = { id: versions[0].id, marks: 0 };
  for (const { id } of versions) {
    const files = await api<DiffFile[]>(`${url}&version=${id}`);
    const marks = files.flatMap((file) => file.lines).filter((line) => line.kind === "del" && /^<{7,} /.test(line.text)).length;
    if (!marks && best.marks) break;
    if (marks > best.marks) best = { id, marks };
  }
  return best.id;
}

export function LocalHistory({ taskId, path, conflict = false, locked, onRestored, onClose }: { taskId: number; path: string; /** Opens on the two versions of a conflict. */ conflict?: boolean; locked: boolean; onRestored: () => Promise<void>; onClose: () => void }) {
  const { busy, run } = useAction();
  const url = `tasks/${taskId}/history/?path=${encodeURIComponent(path)}`;
  const { data, error } = useResource<Version[]>(url, () => false);
  const [picked, setPicked] = useState("");
  const [files, setFiles] = useState<DiffFile[] | null>(null);
  useEffect(() => { if (!picked && data?.length) void run(async () => setPicked(conflict ? await inConflict(url, data) : data[0].id)); }, [data]);
  useEffect(() => { setFiles(null); if (picked) void run(async () => setFiles(await api<DiffFile[]>(`${url}&version=${picked}`))); }, [picked]);
  const restore = () => run(async () => { await api(`tasks/${taskId}/history/`, "POST", { path, version: picked }); await onRestored(); onClose(); }, t("Version restored."));
  return (
    <Dialog title={t("Local history: {0}", path.split("/").pop())} onClose={onClose}>
      {error && <pre className="bad">{error}</pre>}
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
