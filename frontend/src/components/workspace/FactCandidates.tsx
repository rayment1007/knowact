import { useRef, useState } from "react";
import { getErrorMessage } from "@/api";
import type { FactCandidate, FactExtraction } from "@/api/workspaceBrowser";
import { factMemoryApi } from "@/api/factMemory";
import { ErrorState } from "@/components/feedback";
import { buttonClass, inputClass } from "./WorkspacePrimitives";
import FactReview from "./FactReview";
import {
  DECISION_CHOICE_LIMIT, editFactValue, FactStatusOptions, factTimestampLabel,
  peopleInputHint, peopleLabel, statusLabel, TIMESTAMP_INPUT_EXAMPLE, timestampInputHint,
} from "./FactStatus";

const modalityLabels: Record<FactCandidate["modality"], string> = {
  ASSERTION: "Statement", PROPOSED_CHANGE: "Proposed change", QUESTION: "Question", UNCERTAIN: "Uncertain",
};

const reasonLabels: Record<string, string> = {
  TIMESTAMP_WITH_TIMEZONE_REQUIRED: "Choose evidence that gives the full date, time, and time zone.",
  TIME_PRECISION_UNSUPPORTED: "Keep the time of day. Choose evidence that also gives its time zone.",
  DATETIME_NOT_IN_EVIDENCE: "Use a passage that states the exact date, time, and time zone.",
  DATETIME_STATEMENT_NOT_SUPPORTED: "Use one passage that directly states this time for the named meeting or deliverable.",
  DATETIME_SUBJECT_NOT_SUPPORTED: "Choose evidence that ties the time to this meeting or deliverable.",
  DATETIME_SOURCE_UNSUPPORTED: "Select a source that directly records the time.",
  DATETIME_NON_ASSERTIVE: "Choose a direct statement of the scheduled time.",
  DECISION_SOURCE_UNSUPPORTED: "Use an email, document or note that records the decision.",
  DECISION_CHOICE_NOT_IN_EVIDENCE: "Use a passage that states the selected choice.",
  DECISION_STATEMENT_NOT_SUPPORTED: "Use a direct statement that records a choice on one named topic.",
  DECISION_SUBJECT_NOT_SUPPORTED: "Use evidence that names the topic of this decision.",
  DECISION_REQUIRED: "Choose evidence with a clear decision.",
  RESPONSIBLE_PERSON_SOURCE_UNSUPPORTED: "Use an email, document or note that records the assignment.",
  RESPONSIBLE_PERSON_VALUE_NOT_IN_EVIDENCE: "Use a passage that names everyone in this assignment.",
  RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED: "Use a direct statement that assigns one named scope to the people listed.",
  RESPONSIBLE_PERSON_SUBJECT_NOT_SUPPORTED: "Use evidence that names the work assigned to these people.",
  RESPONSIBLE_PERSON_REQUIRED: "Choose evidence with at least one clearly named assignee.",
  STATUS_SUBJECT_NOT_SUPPORTED: "Use evidence that names the scope of this status.",
  STATUS_STATEMENT_NOT_SUPPORTED: "Use a direct statement that gives a status for one named scope.",
  STATUS_VALUE_NOT_IN_EVIDENCE: "Use a passage that states the selected status.",
  STATUS_SOURCE_UNSUPPORTED: "Use an email, document or note that states the status.",
  STATUS_REQUIRED: "Choose evidence with a clear status.",
  DEADLINE_SUBJECT_NOT_SUPPORTED: "Use a passage that states this deadline for the named deliverable.",
  DEADLINE_STATEMENT_NOT_SUPPORTED: "Choose a passage that explicitly states when the deliverable is due.",
  DEADLINE_DATE_NOT_IN_EVIDENCE: "Choose evidence with a complete deadline date, including the year.",
  DEADLINE_SOURCE_UNSUPPORTED: "Use an email, document or note that explicitly states the deadline.",
  DATE_FACT_TYPE_MISMATCH: "Check whether the passage gives a meeting date or a deadline.",
  OCCURRENCE_REQUIRED: "Use a source that identifies which session of this recurring meeting the date belongs to.",
  OCCURRENCE_NOT_GROUNDED: "The source does not tie the suggested session to this meeting and date. Check the original passage.",
  OCCURRENCE_AMBIGUOUS: "Several sessions could match this date. Use a passage that identifies a single session.",
};

function Candidate({ candidate, disabled, onReload, onBusyChange }: {
  candidate: FactCandidate; disabled: boolean; onReload: () => Promise<void>; onBusyChange: (busy: boolean) => void;
}) {
  const isStatus = candidate.fact_type === "PROJECT_STATUS";
  const isDecision = candidate.fact_type === "DECISION";
  const isResponsible = candidate.fact_type === "RESPONSIBLE_PERSON";
  const isDeadline = candidate.fact_type === "DEADLINE";
  const isTimed = !!candidate.value_datetime;
  const originalValue = (isStatus ? candidate.value_status : isDecision ? candidate.value_choice
    : isResponsible ? candidate.value_people?.join("\n") : candidate.value_datetime ?? candidate.value_date) ?? "";
  const [editing, setEditing] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [value, setValue] = useState(originalValue);
  const [excerpt, setExcerpt] = useState(candidate.evidence_text ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const request = useRef<{ payload: string; key: string } | null>(null);
  const inFlight = useRef(false);
  const canEdit = candidate.outcome === "PROPOSED" && !!candidate.proposal_id && !!candidate.evidence_text && candidate.proposal_revision !== null
    && ["PENDING", "UNRESOLVED"].includes(candidate.proposal_status ?? "") && candidate.resolved_status !== "APPROVED";
  const effectiveStatus = candidate.resolved_status ?? candidate.proposal_status;
  const editedValue = editFactValue(candidate.fact_type, value, isTimed);
  const candidateLabel = isStatus ? statusLabel(candidate.value_status) : isResponsible ? peopleLabel(candidate.value_people)
    : isTimed ? factTimestampLabel(candidate.value_datetime) : originalValue || null;
  const earlierTime = factTimestampLabel(candidate.previous_value_datetime);
  const earlierValue = earlierTime ?? candidate.previous_value_date;

  async function save() {
    if (inFlight.current || disabled || !editedValue || !candidate.proposal_id || candidate.proposal_revision === null) return;
    const body = { expected_revision: candidate.proposal_revision, ...editedValue, excerpt };
    const payload = JSON.stringify(body);
    if (request.current?.payload !== payload) request.current = { payload, key: crypto.randomUUID() };
    inFlight.current = true; setBusy(true); onBusyChange(true); setError(""); setSaved(false);
    try {
      await factMemoryApi.edit(candidate.proposal_id, { ...body, request_key: request.current.key });
      await onReload();
      setEditing(false); setSaved(true);
    } catch (err) { setError(getErrorMessage(err)); }
    finally { inFlight.current = false; setBusy(false); onBusyChange(false); }
  }

  return <article className="space-y-3 rounded-xl border border-slate-200 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2"><h4 className="font-medium text-slate-900">{candidate.subject}</h4><span className="rounded-full bg-slate-100 px-2 py-1 text-xs text-slate-600">{modalityLabels[candidate.modality]}</span></div>
    {candidate.fact_type === "MEETING_TIME" && candidate.occurrence && <p className="text-xs text-slate-500">Suggested occurrence: {candidate.occurrence}</p>}
    <p className="text-sm text-slate-700">{isStatus ? "Proposed status" : isDecision ? "Proposed choice" : isResponsible ? "Proposed assignees" : isDeadline ? "Proposed deadline" : isTimed ? "Proposed time" : "Proposed date"}: <strong>{candidateLabel ?? "Needs clarification"}</strong></p>
    {!isDecision && !isResponsible && earlierValue && <p className="text-xs text-slate-500">Earlier {earlierTime ? "time" : "date"} mentioned: {earlierValue}</p>}
    {candidate.source_context !== "DIRECT" && <p className="text-xs text-amber-800">This passage is {candidate.source_context.toLowerCase()} content. Its context needs review.</p>}
    <blockquote className="whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-sm text-slate-600">{candidate.evidence_text}</blockquote>
    <p className="text-xs text-slate-500">{effectiveStatus === "APPROVED" ? "Approved fact." : effectiveStatus === "REJECTED" ? "Rejected candidate." : effectiveStatus === "UNRESOLVED" ? "Unresolved · current fact unchanged." : candidate.outcome === "PROPOSED" ? "Unconfirmed · awaiting comparison and review." : "Needs clarification before this can become a fact."}</p>
    {!!candidate.reason_codes.length && <ul className="list-inside list-disc text-xs text-amber-800">{candidate.reason_codes.map((reason, index) => <li key={`${reason}:${index}`}>{reasonLabels[reason] ?? reason.replace(/_/g, " ").toLowerCase()}</li>)}</ul>}
    {candidate.proposal_id && !editing && <button type="button" className={buttonClass} disabled={disabled || busy} aria-expanded={reviewing} onClick={() => setReviewing(!reviewing)}>{reviewing ? "Close fact review" : effectiveStatus === "APPROVED" ? "View fact review" : "Review fact"}</button>}
    {canEdit && !editing && !reviewing && <button type="button" className={buttonClass} disabled={disabled} onClick={() => { setValue(originalValue); setExcerpt(candidate.evidence_text ?? ""); setEditing(true); setSaved(false); }}>Edit candidate</button>}
    {reviewing && candidate.proposal_id && <div className="border-t border-slate-200 pt-4"><FactReview key={candidate.active_resolution_id ?? candidate.proposal_id} id={candidate.active_resolution_id ?? candidate.proposal_id} onChanged={onReload} onBusyChange={onBusyChange} /></div>}
    {editing && <fieldset disabled={busy || disabled} className="space-y-3 border-t border-slate-100 pt-3" onKeyDown={event => { if (event.key === "Enter" && event.target instanceof HTMLInputElement) event.preventDefault(); }}>
      <label className="block text-sm font-medium text-slate-700">{isStatus ? "Candidate status" : isDecision ? "Candidate choice" : isResponsible ? "Candidate assignees" : isTimed ? "Candidate time" : "Candidate date"}
        {isStatus ? <select className={`${inputClass} mt-1`} value={value} onChange={e => setValue(e.target.value)}><FactStatusOptions /></select>
          : isDecision ? <textarea rows={3} maxLength={DECISION_CHOICE_LIMIT} className={`${inputClass} mt-1`} value={value} onChange={e => setValue(e.target.value)} />
          : isResponsible ? <textarea rows={4} className={`${inputClass} mt-1`} value={value} onChange={e => setValue(e.target.value)} />
          : <input type={isTimed ? "text" : "date"} placeholder={isTimed ? TIMESTAMP_INPUT_EXAMPLE : undefined} className={`${inputClass} mt-1`} value={value} onChange={e => setValue(e.target.value)} />}
      </label>
      {isTimed && <p className="text-xs text-slate-500">{timestampInputHint}</p>}
      {isResponsible && <p className="text-xs text-slate-500">{peopleInputHint}</p>}
      <label className="block text-sm font-medium text-slate-700">Exact supporting passage<textarea rows={4} maxLength={4000} className={`${inputClass} mt-1`} value={excerpt} onChange={e => setExcerpt(e.target.value)} /></label>
      <p className="text-xs text-slate-500">{isStatus ? "Use an exact passage that states this status for the named scope." : isDecision ? "Use an exact passage that records the choice for this topic." : isResponsible ? "Use an exact passage that assigns these people to the named work." : isTimed ? "Use an exact passage that gives the complete time for this fact." : "Use an exact passage that contains the complete date."} Saving an edit keeps this candidate unconfirmed.</p>
      <div className="flex gap-2"><button type="button" className={buttonClass} disabled={!editedValue || !excerpt.trim()} onClick={() => void save()}>{busy ? "Saving candidate…" : "Save candidate"}</button><button type="button" className={buttonClass} onClick={() => { setEditing(false); setValue(originalValue); setExcerpt(candidate.evidence_text ?? ""); }}>Cancel edit</button></div>
    </fieldset>}
    {saved && <p role="status" className="text-xs text-emerald-700">Candidate saved. It remains unconfirmed.</p>}
    {error && <ErrorState message={error} variant="alert" />}
  </article>;
}

export default function FactCandidates({ extraction, disabled = false, onReload, onBusyChange }: {
  extraction: FactExtraction; disabled?: boolean; onReload: () => Promise<void>; onBusyChange: (busy: boolean) => void;
}) {
  if (extraction.redacted_at) return <section aria-label="Extracted project fact candidates" className="space-y-2 border-t border-slate-200 pt-5"><h3 className="font-semibold text-slate-900">Project fact candidates</h3>{extraction.project_name && <p className="text-xs text-slate-500">Project: {extraction.project_name}</p>}<p role="status" className="text-sm text-slate-600">Evidence removed. These extracted details are no longer available.</p></section>;
  const coverage = extraction.coverage;
  return <section aria-label="Extracted project fact candidates" className="space-y-3 border-t border-slate-200 pt-5">
    <h3 className="font-semibold text-slate-900">Project fact candidates</h3>
    {extraction.project_name && <p className="text-xs text-slate-500">Project: {extraction.project_name}</p>}
    <p className="text-xs leading-relaxed text-slate-500">These candidates are reviewed separately. Approving the summary does not approve any fact.</p>
    <div className={`rounded-lg p-3 text-xs ${coverage.partial ? "bg-amber-50 text-amber-800" : "bg-slate-50 text-slate-600"}`}>
      <p>{coverage.partial ? "Partial analysis. " : ""}Analysed {coverage.analyzed_characters.toLocaleString()} of {coverage.total_characters.toLocaleString()} source characters.</p>
      {coverage.partial && <p className="mt-1">Included character ranges: {coverage.ranges.map(range => `${range.start + 1}–${range.end}`).join(", ")}. Check the original for omitted content.</p>}
    </div>
    {extraction.warnings.map((warning, index) => <p key={`${warning}:${index}`} role="status" className="text-xs text-amber-800">{warning}</p>)}
    {!extraction.candidates.length && <p className="text-sm text-slate-600">No supported project facts were found in the analysed content. You can still save the general summary.</p>}
    {extraction.candidates.map((candidate, index) => <Candidate key={candidate.proposal_id ?? index} candidate={candidate} disabled={disabled} onReload={onReload} onBusyChange={onBusyChange} />)}
  </section>;
}
