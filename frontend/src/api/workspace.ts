import { api } from "./client";

export type SearchKind = "all" | "email" | "file" | "note" | "knowledge" | "action" | "draft" | "calendar" | "fact";
export interface WorkspaceResult {
  id: string; kind: SearchKind; title: string; excerpt: string;
  status: string; updated_at: string; path: string;
  project_name?: string | null;
  identity_id?: string | null;
  version_id?: string | null;
  proposal_id?: string | null;
  evidence_id?: string | null;
  source_snapshot_id?: string | null;
  source_fingerprint?: string | null;
  source_available?: boolean | null;
}
export interface WorkspaceSearch { items: WorkspaceResult[]; total: number; has_more: boolean; fact_memory_enabled?: boolean }
export interface WorkspaceSummary {
  documents: number; documents_pending: number; documents_failed: number;
  notes: number; open_actions: number; knowledge: number;
  source_reviews: number; knowledge_reviews: number; action_reviews: number; draft_reviews?: number;
  fact_reviews?: number; fact_unresolved?: number; fact_current?: number;
}
export interface ActivityLink { label: string; path: string }
export interface WorkspaceActivity {
  id: string; label: string; title: string; path: string | null; created_at: string;
  operation_id?: string | null; links?: ActivityLink[];
}
export interface ActivityOperation {
  status: string; approved_at: string; completed_at: string | null; actor: string;
  request_key: string | null; provider_ref: string | null; error_code: string | null;
  removed: boolean; fields: Record<string, unknown>; links: ActivityLink[];
}
export interface ActivityPage { items: WorkspaceActivity[]; has_more: boolean }
export interface CalendarSource {
  id: string; title: string; description: string; location: string;
  starts_at: string; ends_at: string; html_link: string; updated_at: string;
}
export const workspaceApi = {
  search: (q: string, kind: SearchKind = "all", offset = 0, signal?: AbortSignal) =>
    api.get<WorkspaceSearch>(`/workspace/search?${new URLSearchParams({ q, kind, offset: String(offset) })}`, { signal }),
  related: (q: string, kind: SearchKind, signal?: AbortSignal) =>
    api.get<WorkspaceResult[]>(`/workspace/search/related?${new URLSearchParams({ q, kind })}`, { signal, cache: "no-store" }),
  refreshSearchIndex: (signal?: AbortSignal) =>
    api.post<{ indexed: number; has_more: boolean }>("/workspace/search-index/refresh", undefined, { signal }),
  summary: () => api.get<WorkspaceSummary>("/workspace/summary"),
  syncCalendar: (id: string) => api.post<{ events_synced: number }>(`/calendar/${id}/sync-now`),
  calendar: () => api.get<CalendarSource[]>("/workspace/calendar"),
  calendarSource: (id: string) => api.get<CalendarSource>(`/workspace/calendar/${id}`),
  activity: (offset = 0, limit = 5) => api.get<ActivityPage>(`/workspace/activity?offset=${offset}&limit=${limit}`),
  operation: (id: string) => api.get<ActivityOperation>(`/workspace/activity/operations/${id}`, { cache: "no-store" }),
};
