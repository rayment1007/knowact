import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, getErrorMessage, sourceItemsApi, type SourceItem } from "@/api";
import { ErrorState, LoadingState } from "@/components/feedback";
import { useCachedQuery } from "@/hooks/useCachedQuery";
import { formatTimestamp } from "@/utils/workspaceDates";
import { buttonClass, inputClass, Pagination, primaryClass, WorkspaceDialog } from "./WorkspacePrimitives";

function NoteEditor({ source, onClose }: { source: SourceItem; onClose: () => void }) {
  const [base] = useState(source.revision ?? 1);
  const [title, setTitle] = useState(source.title);
  const [content, setContent] = useState(source.content);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || conflict) return;
    setBusy(true);
    try { await sourceItemsApi.edit(source.id, base, title, content); onClose(); }
    catch (err) {
      setError(getErrorMessage(err));
      setConflict(err instanceof ApiError && err.status === 409);
    } finally { setBusy(false); }
  }
  return <WorkspaceDialog title={`Edit note · revision ${base}`} busy={busy} onClose={onClose}>
    <form className="space-y-4" onSubmit={save}>
      <label className="block text-sm">Title<input autoFocus required maxLength={512} className={inputClass} value={title} onChange={e => setTitle(e.target.value)} /></label>
      <label className="block text-sm">Note text<textarea required rows={9} className={inputClass} value={content} onChange={e => setContent(e.target.value)} /></label>
      {error && <ErrorState variant="alert" message={error} />}
      {conflict && <a className="text-sm text-blue-700 underline" href={`/workspace/sources?item=source:${source.id}`} target="_blank" rel="noreferrer">Open latest note in another tab</a>}
      <div><button className={primaryClass} disabled={busy || conflict || !title.trim() || !content.trim()}>Save note</button></div>
    </form>
  </WorkspaceDialog>;
}

function History({ id, open }: { id: string; open: (revision: number) => void }) {
  const [page, setPage] = useState(1);
  const offset = (page - 1) * 10;
  const query = useCachedQuery(`/source-items/${id}/revisions?offset=${offset}&limit=10`, () => sourceItemsApi.history(id, offset));
  if (query.error) return <ErrorState message="Could not load note history." onRetry={query.retry} />;
  if (!query.data) return <LoadingState label="Loading note history…" />;
  return <div>{query.data.items.map(row => <button className="block py-1 text-left text-sm text-blue-700 underline" key={row.revision} onClick={() => open(row.revision)}>Revision {row.revision} · {row.title} · {formatTimestamp(row.created_at)}</button>)}
    {query.data.total > 10 && <Pagination total={query.data.total} page={page} size={10} onPage={setPage} />}
  </div>;
}

export function SavedEdition({ id, revision, close }: { id: string; revision: number; close: () => void }) {
  const query = useCachedQuery(`/source-items/${id}/revisions/${revision}`, () => sourceItemsApi.edition(id, revision));
  return <article className="space-y-3 p-5"><button className={buttonClass} onClick={close}>Back to current note</button>
    <p className="text-xs text-slate-500">Saved note · Revision {revision}</p>
    {query.error ? <ErrorState message="This note revision is unavailable." onRetry={query.retry} /> : query.data ? <>
      <h2 className="text-lg font-semibold">{query.data.title}</h2><p className="whitespace-pre-wrap break-words">{query.data.content}</p>
    </> : <LoadingState label="Loading saved revision…" />}</article>;
}

export function ManualNoteControls({ source }: { source: SourceItem }) {
  const [editing, setEditing] = useState(false);
  const [history, setHistory] = useState(false);
  const [, setParams] = useSearchParams();
  return <section className="space-y-2">
    <div className="flex flex-wrap items-center gap-2"><span className="text-xs text-slate-500">Revision {source.revision}</span>
      <button className={buttonClass} onClick={() => setEditing(true)}>Edit note</button>
      <button className={buttonClass} aria-expanded={history} onClick={() => setHistory(!history)}>Version history</button></div>
    {history && <History id={source.id} open={revision => setParams(prev => { const next = new URLSearchParams(prev); next.set("revision", String(revision)); return next; })} />}
    {editing && <NoteEditor source={source} onClose={() => setEditing(false)} />}
  </section>;
}
