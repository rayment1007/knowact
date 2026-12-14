import { useState } from "react";
import { privacyApi } from "@/api/privacy";
import { getErrorMessage } from "@/api";
import type { SourceKind } from "@/api/workspaceBrowser";
import { useCachedQuery } from "@/hooks/useCachedQuery";

export function PurgeButton({ kind, id, onComplete }: { kind: SourceKind; id: string; onComplete?: () => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function purge() {
    if (busy || !window.confirm("Permanently erase the local original and copies linked to it, including reviewed evidence, generated records and saved answers? Older records without source links may require separate removal. Google originals and backups are outside this operation.")) return;
    setBusy(true);
    try {
      const receipt = await privacyApi.purgeSource(kind, id);
      if (receipt.status === "STORAGE_PENDING") setMessage("Local records were cleared. Retry file erasure in Privacy & data control.");
      else { setMessage("Linked local copies erased."); onComplete?.(); }
    } catch (error) { setMessage(getErrorMessage(error)); }
    finally { setBusy(false); }
  }
  return <div><button type="button" disabled={busy} onClick={() => void purge()} className="text-xs text-rose-700 hover:underline">
    {busy ? "Erasing…" : "Permanently erase linked copies"}
  </button>{message && <p role="status" className="mt-1 text-xs">{message}</p>}</div>;
}

function RetryFileRemoval({ id }: { id: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function retry() {
    setBusy(true); setError("");
    try { await privacyApi.retryFileRemoval(id); }
    catch (err) { setError(getErrorMessage(err)); }
    finally { setBusy(false); }
  }
  return <div><button disabled={busy} onClick={() => void retry()} className="text-xs text-blue-700 underline">Retry original file removal</button>
    {error && <p role="alert" className="text-xs">{error}</p>}</div>;
}

export function RemovedSources() {
  const query = useCachedQuery("/privacy/source-removals", privacyApi.removals);
  if (!query.data?.length && !query.error) return null;
  return <section aria-label="Removed sources"><h2 className="text-sm font-semibold">Removed sources</h2>
    {query.error ? <button onClick={query.retry} className="text-sm underline">Retry loading removal receipts</button> :
    <ul className="divide-y">{query.data?.map(row => <li key={row.source_kind + row.source_id} className="py-2">
      <p className="text-sm">{row.source_kind} · {row.source_id} {row.updated_at && new Date(row.updated_at).toLocaleString()}</p>
      {row.status === "REMOVE_STORAGE_PENDING" && <RetryFileRemoval id={row.source_id} />}
      {row.status === "STORAGE_PENDING" && <p role="status">File erasure needs a retry.</p>}
      <PurgeButton kind={row.source_kind} id={row.source_id} />
    </li>)}</ul>}
  </section>;
}
