import { useState } from "react";
import { FACT_PATH, factMemoryApi, type FactIdentitySuggestion, type FactType } from "@/api/factMemory";
import { ErrorState, LoadingState } from "@/components/feedback";
import { useCachedQuery } from "@/hooks/useCachedQuery";
import { factValueLabel } from "./FactStatus";
import { buttonClass, inputClass, Pagination } from "./WorkspacePrimitives";

const matchReason: Record<FactIdentitySuggestion["reason"], string> = {
  EXACT_NAME: "Same name", REVIEWED_ALIAS: "Previously approved alias",
  ABBREVIATION: "Possible abbreviation", RELATED_WORDS: "Related wording",
};

interface Props {
  candidateId: string; projectId: string; factType: FactType; factNoun: string; subject?: string;
  identityChoice: string; confirmAlias: boolean;
  onChoose: (id: string) => void; onConfirmAlias: (confirmed: boolean) => void;
}

export default function FactIdentityPicker({ candidateId, projectId, factType, factNoun, subject, identityChoice, confirmAlias, onChoose, onConfirmAlias }: Props) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const suggestionsPath = `${FACT_PATH}/proposals/${candidateId}/identity-suggestions?${new URLSearchParams({ project_id: projectId })}`;
  const suggestions = useCachedQuery(suggestionsPath, () => factMemoryApi.identitySuggestions(suggestionsPath));
  const listPath = `${FACT_PATH}/identities?${new URLSearchParams({ project_id: projectId, fact_type: factType, q: query, limit: "10", offset: String((page - 1) * 10) })}`;
  const identities = useCachedQuery(listPath, () => factMemoryApi.identities(listPath));
  const ranked = suggestions.data?.items ?? [];
  const suggestedIds = new Set(ranked.map(row => row.id));
  const selectedSuggestion = ranked.find(row => row.id === identityChoice);
  const selected = selectedSuggestion ?? identities.data?.items.find(row => row.id === identityChoice);
  const label = (row: { canonical_key: string; occurrence_key: string }) =>
    factType === "MEETING_TIME" && row.occurrence_key ? `${row.canonical_key} · ${row.occurrence_key}` : row.canonical_key;
  const normalize = (name: string) => name.trim().replace(/\s+/g, " ").toLowerCase();
  const mayConfirmAlias = selected && subject?.trim() && selectedSuggestion?.reason !== "REVIEWED_ALIAS"
    && normalize(subject) !== normalize(selected.canonical_key);
  function find() {
    setQuery(search.trim()); setPage(1); onChoose("");
  }
  return <>
    <div className="flex gap-2">
      <input aria-label={`Find an existing ${factNoun}`} className={inputClass} value={search} onChange={event => setSearch(event.target.value)} placeholder={`Find an existing ${factNoun}`} maxLength={160} />
      <button type="button" className={buttonClass} onClick={find}>Find</button>
    </div>
    {suggestions.error && <ErrorState message="Could not load suggested matches." onRetry={suggestions.retry} />}
    {identities.error && <ErrorState message={`Could not load ${factNoun} identities.`} onRetry={identities.retry} />}
    {!identities.data && !identities.error && !ranked.length && <LoadingState label={`Loading ${factNoun} identities…`} />}
    <label className="block text-sm font-medium text-slate-700">
      {factNoun[0].toUpperCase() + factNoun.slice(1)} identity
      <select className={`${inputClass} mt-1`} value={identityChoice} onChange={event => onChoose(event.target.value)}>
        <option value="">Choose an existing {factNoun} or create one</option>
        {!!ranked.length && <optgroup label="Suggested matches">
          {ranked.map(row => <option key={row.id} value={row.id}>{label(row)} · {matchReason[row.reason]}</option>)}
        </optgroup>}
        <optgroup label={query ? "Search results" : "Project identities"}>
          {identities.data?.items.filter(row => !suggestedIds.has(row.id)).map(row => {
            const value = factValueLabel(row.current?.value_json);
            return <option key={row.id} value={row.id}>{label(row)}{value ? ` (${value})` : ""}</option>;
          })}
        </optgroup>
        <option value="new">Create a distinct {factNoun} identity</option>
      </select>
    </label>
    {suggestions.data?.restricted && <p className="text-xs text-slate-600">Search by name to find more project identities.</p>}
    {!!identities.data && identities.data.total > 10 && <Pagination total={identities.data.total} page={page} size={10} onPage={next => { setPage(next); onChoose(""); }} />}
    {mayConfirmAlias && <label className="flex items-start gap-2 text-sm text-slate-700">
      <input type="checkbox" className="mt-1" checked={confirmAlias} onChange={event => onConfirmAlias(event.target.checked)} />
      <span>Confirm “{subject}” as an alias for “{label(selected)}” in this project. Future reviews can use this match once you approve the fact.</span>
    </label>}
  </>;
}
