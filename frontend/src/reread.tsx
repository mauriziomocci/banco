import { t } from "./i18n";
import { useEffect, useState } from "react";
import { type DiffFile, type SourceFile, type Task, api } from "./api";
import { oursOf, theirsOf } from "./boxes";
import { type Reread, reread } from "./conflicts";
import { LocalHistory, type Version } from "./history";
import { Dialog, useAction } from "./ui";

/** One request for each: a file without marks, like one deleted on one side, would read them all. */
const LOOKED_AT = 40;

type Found = { version: string; conflicts: Reread[] };

/** The version with every mark of git still there. A conflict resolved one block at a time leaves versions with fewer marks:
 * the one with most is the start, the newest if there are two. An m is what git left when it stopped: before it, there are
 * the conflicts of other times. */
async function readAgain(taskId: number, path: string): Promise<Found> {
  const at = `?path=${encodeURIComponent(path)}`;
  const versions = await api<Version[]>(`tasks/${taskId}/history/${at}`);
  let best: Found = { version: "", conflicts: [] };
  const file = await api<SourceFile>(`tasks/${taskId}/file/${at}`).catch(() => null);
  if (!file) return best;
  const now = file.content.replaceAll("\r\n", "\n").split("\n");
  for (const { id } of versions.slice(0, LOOKED_AT)) {
    const [change] = await api<DiffFile[]>(`tasks/${taskId}/history/${at}&version=${id}`);
    const conflicts = !change || change.truncated ? [] : reread(change.lines, now);
    if (!conflicts.length && best.version) break;
    if (conflicts.length > best.conflicts.length) best = { version: id, conflicts };
    if (id.startsWith("m")) break;
  }
  return best;
}

type Props = { task: Task; path: string; locked: boolean; onRestored: () => Promise<void>; onClose: () => void };

/** A resolved file, before closing the merge: the two versions, and between them what is in the file. */
export function ReadAgain({ task, path, locked, onRestored, onClose }: Props) {
  const { busy, run } = useAction();
  const [found, setFound] = useState<Found | null>(null);
  const [problem, setProblem] = useState("");
  const [asked, setAsked] = useState(0);
  const [everything, setEverything] = useState(false);
  useEffect(() => { setProblem(""); readAgain(task.id, path).then(setFound, (reason: Error) => setProblem(reason.message)); }, [asked]);
  // A deleted file, or one that is not text, has no marks to put side by side.
  if (everything || (found && !found.conflicts.length)) return <LocalHistory taskId={task.id} path={path} locked={locked} onRestored={onRestored} onClose={onClose} />;
  const doing = { operation: task.repository!.operation, branch: task.branch };
  const ours = oursOf(doing);
  const reopen = () => run(async () => { await api(`tasks/${task.id}/history/`, "POST", { path, version: found!.version }); await onRestored(); onClose(); }, t("Conflict open again."));
  return (
    <Dialog title={t("What was chosen in {0}", path.split("/").pop())} onClose={onClose}>
      {problem && <div className="notice bad" role="alert"><span className="grow">{problem}</span><button onClick={() => setAsked(asked + 1)}>{t("Try again")}</button></div>}
      {!found && !problem && <p className="muted" role="status">{t("Reading the versions…")}</p>}
      {found?.conflicts.map((conflict, index) => {
        const theirs = theirsOf(doing, conflict.name);
        const came = { ours: t("the version of {0}", ours), theirs: t("the version of {0}", theirs), both: t("both versions, one after the other"), "": t("neither: written by hand or by the agent") }[conflict.came];
        const part = (kind: string, title: string, lines: string[]) => <div className={kind}><h4>{title}</h4>{lines.length ? <pre>{lines.join("\n")}</pre> : <p className="muted">{t("No lines")}</p>}</div>;
        return (
          <section key={index} className="chosen" aria-label={t("Conflict {0} of {1}", index + 1, found.conflicts.length)}>
            <h3>{t("Conflict {0} of {1}", index + 1, found.conflicts.length)}<span className="muted">{t("In the file: {0}", came)}</span></h3>
            <div className="sides">{part("ours", ours, conflict.ours)}{part("now", t("Now in the file"), conflict.now)}{part("theirs", theirs, conflict.theirs)}</div>
          </section>);
      })}
      {found && <div className="row"><button disabled={busy || locked} onClick={() => void reopen()}>{t("Open the conflict again")}</button><button className="text" onClick={() => setEverything(true)}>{t("All the versions of the file")}</button></div>}
    </Dialog>
  );
}
