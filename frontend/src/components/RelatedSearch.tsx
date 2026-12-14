import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { workspaceApi, type SearchKind, type WorkspaceResult } from "@/api/workspace";

export default function RelatedSearch({ query, kind }: { query: string; kind: SearchKind }) {
  const [items, setItems] = useState<WorkspaceResult[]>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function run(refresh: boolean) {
    if (controller.current) return;
    const request = new AbortController();
    controller.current = request;
    setBusy(true);
    setMessage("");
    try {
      if (refresh) {
        const batch = await workspaceApi.refreshSearchIndex(request.signal);
        if (request.signal.aborted) return;
        setMessage(batch.has_more
          ? `Indexed ${batch.indexed} passages. Refresh again to index the next batch.`
          : "Your search index is up to date.");
      }
      const found = await workspaceApi.related(query, kind, request.signal);
      if (!request.signal.aborted) setItems(found);
    } catch {
      if (!request.signal.aborted) {
        setItems(undefined);
        setMessage("Related results are unavailable. You can still use the keyword results below.");
      }
    } finally {
      if (!request.signal.aborted) setBusy(false);
      controller.current = null;
    }
  }

  return <details className="mb-5 rounded-xl border border-slate-200 bg-white p-4 text-sm">
    <summary className="cursor-pointer font-medium text-slate-800">Search by meaning</summary>
    <p className="mt-3 text-slate-600">Find related passages in indexed sources and accepted knowledge. Refreshing the index sends eligible passages to your configured embedding provider.</p>
    <div className="mt-3 flex flex-wrap gap-2">
      <button type="button" disabled={busy} onClick={() => void run(false)} className="rounded-lg bg-blue-700 px-3 py-2 text-white disabled:opacity-50">Find related results</button>
      <button type="button" disabled={busy} onClick={() => void run(true)} className="rounded-lg border px-3 py-2 disabled:opacity-50">Refresh search index</button>
    </div>
    <p className="mt-2 text-xs text-slate-600" role="status">{busy ? "Working…" : message}</p>
    {items?.length === 0 && <p className="mt-3">No related passages found. Refresh the index to include new or edited sources.</p>}
    {!!items?.length && <ul aria-label="Related results" className="mt-3 divide-y">{items.map(item =>
      <li key={`${item.kind}-${item.id}`}><Link className="block py-3 hover:text-blue-700" to={item.path}>
        <span className="block text-xs text-slate-500">{item.kind} · {item.status.replace(/_/g, " ")}</span>
        <span className="font-medium">{item.title}</span>
        <span className="mt-1 line-clamp-2 text-xs text-slate-600">{item.excerpt}</span>
      </Link></li>)}</ul>}
  </details>;
}
