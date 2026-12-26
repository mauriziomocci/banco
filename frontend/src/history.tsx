import { useEffect, useState } from "react";
import { type DiffFile, api, useResource } from "./api";
import { FileIcon } from "./icons";
import { DiffText } from "./git";
import { Dialog, useAction } from "./ui";

type Version = { id: string; date: string; label: string };
const when = (value: string) => new Date(value).toLocaleString("it-IT", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export function LocalHistory({ taskId, path, locked, onRestored, onClose }: { taskId: number; path: string; locked: boolean; onRestored: () => Promise<void>; onClose: () => void }) {
  const { busy, run } = useAction();
  const url = `tasks/${taskId}/history/?path=${encodeURIComponent(path)}`;
  const { data, error } = useResource<Version[]>(url, () => false);
  const [picked, setPicked] = useState("");
  const [files, setFiles] = useState<DiffFile[] | null>(null);
  useEffect(() => { if (!picked && data?.length) setPicked(data[0].id); }, [data]);
  useEffect(() => { setFiles(null); if (picked) void run(async () => setFiles(await api<DiffFile[]>(`${url}&version=${picked}`))); }, [picked]);
  const restore = () => run(async () => { await api(`tasks/${taskId}/history/`, "POST", { path, version: picked }); await onRestored(); onClose(); }, "Versione ripristinata.");
  return (
    <Dialog title={`Storia locale: ${path.split("/").pop()}`} onClose={onClose}>
      {error && <pre className="bad">{error}</pre>}
      {data && !data.length ? <p className="empty">Nessuna versione. Banco ne conserva una prima di ogni modifica, per 60 giorni.</p> : <div className="versions">
        <ul className="folders">{data?.map((item) => <li key={item.id}><button className="name" aria-current={item.id === picked || undefined} onClick={() => setPicked(item.id)}><time>{when(item.date)}</time><span>{item.label}</span></button></li>)}</ul>
        <div><p className="muted">Da quella versione a oggi</p>{files?.map((file) => file.lines.length ? <DiffText key={file.path} file={file} /> : <p key={file.path} className="empty">Uguale a com'è ora</p>)}</div></div>}
      {picked && <div className="row"><button className="primary" disabled={busy || locked} onClick={() => void restore()}>Ripristina questa versione</button></div>}
    </Dialog>
  );
}

export function Deleted({ taskId, onPick, onClose }: { taskId: number; onPick: (path: string) => void; onClose: () => void }) {
  const { data } = useResource<{ path: string; date: string; label: string }[]>(`tasks/${taskId}/history/`, () => false);
  return (
    <Dialog title="File eliminati di recente" onClose={onClose}>
      <ul className="folders">{data?.map((item) => <li key={item.path}><button className="name" onClick={() => onPick(item.path)}><FileIcon path={item.path} /><span>{item.path}</span></button><time className="muted">{when(item.date)}</time></li>)}{data && !data.length && <li className="empty">Nessun file eliminato da Banco</li>}</ul>
    </Dialog>
  );
}
