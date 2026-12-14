import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { workspaceApi, type ActivityLink } from "@/api/workspace";
import { useCachedQuery } from "@/hooks/useCachedQuery";
import { formatTimestamp } from "@/utils/workspaceDates";

function ActivityLinks({ links }: { links?: ActivityLink[] }) {
  if (!links?.length) return null;
  return <ul aria-label="Related records" className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
    {links.map((link, index) => <li key={link.path + index}><Link className="text-xs text-blue-700 underline" to={link.path}>{link.label}</Link></li>)}
  </ul>;
}

const fieldLabels: Record<string, string> = {
  all_day: "All day", all_day_date: "First day", all_day_end: "End date (exclusive)",
  start_zone: "Start time zone", end_zone: "End time zone", reminder_detail: "Reminders", reminder_minutes: "Reminder minutes",
};
function FieldValue({ value }: { value: unknown }) {
  if (value == null || value === "") return <span className="text-slate-500">None</span>;
  if (Array.isArray(value)) return <span>{value.join(", ") || "None"}</span>;
  if (typeof value === "object") return <dl className="pl-3 border-l">
    {Object.entries(value).map(([key, part]) => <div key={key} className="my-1">
      <dt className="text-xs capitalize text-slate-500">{fieldLabels[key] || key}</dt><dd><FieldValue value={part} /></dd>
    </div>)}</dl>;
  if (typeof value === "boolean") return <span>{value ? "Yes" : "No"}</span>;
  return <span className="whitespace-pre-wrap break-words">{String(value)}</span>;
}

function OperationReceipt({ id }: { id: string }) {
  const query = useCachedQuery(`/workspace/activity/operations/${id}`, () => workspaceApi.operation(id));
  if (query.error) return <p role="alert">Could not load this operation. <button className="underline" onClick={query.retry}>Retry</button></p>;
  if (!query.data) return <p>Loading operation…</p>;
  const row = query.data;
  const fields = { "Approved by": row.actor, "Approved at": formatTimestamp(row.approved_at),
    "Outcome": row.status.replace(/_/g, " ").toLowerCase(), ...(row.completed_at ? { "Completed at": formatTimestamp(row.completed_at) } : {}),
    ...(row.request_key ? { "Request ID": row.request_key } : {}), ...(row.provider_ref ? { "Provider reference": row.provider_ref } : {}),
    ...(row.error_code ? { "Error": row.error_code } : {}), ...row.fields };
  return <div className="mt-3 space-y-2 rounded-lg bg-slate-50 p-3 text-sm">
    {row.removed && <p>Reviewed content was removed.</p>}
    <dl className="space-y-2">{Object.entries(fields).map(([label, value]) => <div key={label}>
      <dt className="text-xs font-semibold text-slate-600">{label}</dt><dd><FieldValue value={value} /></dd>
    </div>)}</dl><ActivityLinks links={row.links} />
  </div>;
}

export default function WorkspaceActivityPage() {
  const [expanded, setExpanded] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const offset = Math.min(100000, Math.max(0, Math.floor(Number(params.get("offset")) || 0)));
  const { data, error, retry } = useCachedQuery(`/workspace/activity?offset=${offset}&limit=20`, () => workspaceApi.activity(offset, 20));
  return <section className="mx-auto max-w-4xl px-6 py-8">
    <Link to="/" className="text-xs font-medium text-blue-600">← Dashboard</Link>
    <h1 className="mt-4 text-2xl font-semibold">Recent activity</h1>
    <p className="mt-2 text-sm text-slate-500">Follow source edits, reviewed proposals and Google operation outcomes.</p>
    {error && <p role="alert" className="mt-5 text-sm text-amber-800">Could not update activity. <button onClick={retry} className="underline">Retry</button></p>}
    {!data && !error && <p className="mt-6 text-sm text-slate-400">Loading activity…</p>}
    {data && !data.items.length && <p className="mt-6 rounded-xl border bg-white p-6 text-sm text-slate-500">No saved activity on this page yet.</p>}
    <ul className="mt-6 divide-y divide-slate-100 rounded-xl border border-slate-200 bg-white">{data?.items.map(item => <li key={item.id} className="flex flex-wrap items-start justify-between gap-2 px-5 py-4">
      <div className="min-w-0"><p className="text-xs font-medium text-blue-600">{item.label}</p>{item.path ? <Link to={item.path} className="mt-1 block break-words text-sm font-medium text-slate-800 hover:text-blue-600">{item.title}</Link> : <p className="mt-1 text-sm text-slate-400">{item.title}</p>}</div>
      <time className="text-xs text-slate-400">{formatTimestamp(item.created_at)}</time>
      {(!!item.links?.length || item.operation_id) && <div className="w-full"><ActivityLinks links={item.links} />
        {item.operation_id && <button className="mt-2 text-xs font-medium text-blue-700" aria-expanded={expanded === item.id}
          onClick={() => setExpanded(expanded === item.id ? null : item.id)}>{expanded === item.id ? "Hide operation record" : "Inspect operation"}</button>}
        {expanded === item.id && item.operation_id && <OperationReceipt id={item.operation_id} />}</div>}
    </li>)}</ul>
    {data && (offset > 0 || data.has_more) && <div className="mt-5 flex justify-between"><button disabled={!offset} onClick={() => setParams({ offset: String(Math.max(0, offset - 20)) })} className="rounded-lg border bg-white px-4 py-2 text-sm disabled:opacity-40">Previous</button><button disabled={!data.has_more} onClick={() => setParams({ offset: String(offset + 20) })} className="rounded-lg border bg-white px-4 py-2 text-sm disabled:opacity-40">Next</button></div>}
  </section>;
}
