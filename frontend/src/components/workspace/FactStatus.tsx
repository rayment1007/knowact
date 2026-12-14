import type { FactEditValue, FactRelationship, FactType, FactValue, ProjectStatusValue } from "@/api/factMemory";

export const relationshipLabels: Record<FactRelationship, string> = {
  NEW: "New fact", SAME: "Same value", REVISION: "Revision", CONFLICT: "Conflict", UNCLEAR: "Needs clarification",
};

export function EffectivePeriod({ value }: { value?: FactValue | null }) {
  if (!value?.effective_from && !value?.effective_until) return null;
  return <span className="mt-1 block text-xs text-slate-600">
    {value.effective_from && <>Effective from <time dateTime={value.effective_from}>{factTimestampLabel(value.effective_from)}</time></>}
    {value.effective_from && value.effective_until && " · "}
    {value.effective_until && <>Expires <time dateTime={value.effective_until}>{factTimestampLabel(value.effective_until)}</time></>}
  </span>;
}

export function factStateLabel(status: string) {
  switch (status) {
    case "CURRENT": return "Current";
    case "SUPERSEDED": return "Superseded";
    case "EXPIRED": return "Expired";
    case "UNRESOLVED": return "Unresolved";
    default: return "Needs review";
  }
}

export const DECISION_CHOICE_LIMIT = 240;
const PEOPLE_LIMIT = 8;
const PERSON_NAME_LIMIT = 80;
export const peopleInputHint = `Enter one name per line, up to ${PEOPLE_LIMIT} names of ${PERSON_NAME_LIMIT} characters each.`;

const factTypeLabels: Partial<Record<FactType, string>> = {
  DEADLINE: "Deadline",
  PROJECT_STATUS: "Project status",
  DECISION: "Decision",
  RESPONSIBLE_PERSON: "Responsible people",
};

export function factTypeSuffix(factType: FactType) {
  const label = factTypeLabels[factType];
  return label ? ` · ${label}` : "";
}

const statusLabels: Record<ProjectStatusValue, string> = {
  NOT_STARTED: "Not started",
  IN_PROGRESS: "In progress",
  BLOCKED: "Blocked",
  COMPLETED: "Completed",
};

export function statusLabel(value?: ProjectStatusValue | null) {
  return value && isStatusValue(value) ? statusLabels[value] : undefined;
}

export function peopleLabel(people?: string[] | null) {
  return people?.length ? people.join(", ") : undefined;
}

export const TIMESTAMP_INPUT_EXAMPLE = "2026-09-18T14:30:00+08:00";
export const timestampInputHint = "Include the date, time, and UTC offset. Use Z for UTC.";
const timestampInputPattern = /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/;

export function factTimestampLabel(value?: string | null) {
  if (!value) return undefined;
  return value.endsWith("Z") ? value.slice(0, -1).replace("T", " ") + " UTC" : value.replace("T", " ");
}

export function factValueLabel(value?: FactValue | null) {
  return statusLabel(value?.status) ?? value?.choice ?? peopleLabel(value?.people) ?? factTimestampLabel(value?.datetime) ?? value?.date;
}

function isStatusValue(value: string): value is ProjectStatusValue {
  return Object.prototype.hasOwnProperty.call(statusLabels, value);
}

export function editFactValue(factType: FactType, value: string, isTimed = false): FactEditValue | null {
  if (!value) return null;
  if (factType === "PROJECT_STATUS") return isStatusValue(value) ? { value_status: value } : null;
  if (factType === "DECISION") {
    const choice = value.trim();
    return choice && choice.length <= DECISION_CHOICE_LIMIT ? { value_choice: choice } : null;
  }
  if (factType === "RESPONSIBLE_PERSON") {
    const people = value.split(/\r?\n/).map(name => name.trim()).filter(Boolean);
    if (!people.length || people.length > PEOPLE_LIMIT || people.some(name => [...name].length > PERSON_NAME_LIMIT)) return null;
    return { value_people: people };
  }
  if (isTimed) {
    const timestamp = value.trim();
    return timestampInputPattern.test(timestamp) && !timestamp.endsWith("-00:00") ? { value_datetime: timestamp } : null;
  }
  return { value_date: value };
}

export function FactStatusOptions() {
  return <><option value="">Choose a status</option>{Object.entries(statusLabels).map(([value, label]) =>
    <option key={value} value={value}>{label}</option>)}</>;
}
