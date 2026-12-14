import { useRef, useState } from "react";
import { getErrorMessage } from "@/api";
import { factMemoryApi, type FactComparisonAdvice, type FactProposalDetail } from "@/api/factMemory";
import { ErrorState } from "@/components/feedback";
import { relationshipLabels } from "./FactStatus";
import { buttonClass } from "./WorkspacePrimitives";

export default function FactAdvice({ detail }: { detail: FactProposalDetail }) {
  const [advice, setAdvice] = useState<FactComparisonAdvice | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const { proposal, current, evidence, current_evidence } = detail;

  async function requestAdvice() {
    if (inFlight.current) return;
    inFlight.current = true;
    setLoading(true); setError(""); setAdvice(null);
    try {
      const expected = {
        expected_revision: proposal.revision, expected_head_id: current?.id ?? null,
        expected_source_fingerprint: evidence.source.source_fingerprint,
      };
      const result = await factMemoryApi.advice(proposal.id, expected);
      if (result.proposal_revision !== expected.expected_revision || result.head_id !== expected.expected_head_id
          || result.source_fingerprint !== expected.expected_source_fingerprint || result.rule_relationship !== proposal.relationship) {
        throw new Error("The comparison changed. Reload the review to request advice again.");
      }
      setAdvice(result);
    } catch (err) { setError(getErrorMessage(err)); }
    finally { inFlight.current = false; setLoading(false); }
  }
  return <section className="space-y-2" aria-label="Comparison advice" aria-busy={loading}>
    <button type="button" className={buttonClass} disabled={loading} onClick={() => void requestAdvice()}>
      {loading ? "Comparing evidence…" : advice ? "Request advice again" : "Get comparison advice"}
    </button>
    {error && <ErrorState message={error} variant="alert" />}
    {advice && <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-sm text-slate-700">
      <h4 className="font-semibold">{advice.provider === "mock" ? "Simulated advice" : "AI advice"} · {relationshipLabels[advice.relationship]}</h4>
      <p>{advice.reason}</p>
      {!advice.agrees_with_rules && <p className="text-amber-800">The review rules classify this as {relationshipLabels[advice.rule_relationship].toLowerCase()}. Check both passages before deciding.</p>}
      {advice.citations.map(citation => {
        const proposed = citation.evidence_id === evidence.id;
        const source = proposed ? evidence : current_evidence.find(row => row.id === citation.evidence_id);
        return <div key={citation.evidence_id} className="border-l-2 border-slate-200 pl-2 text-xs">
          <p className="font-medium">{proposed ? "Proposed evidence" : "Accepted evidence"}{source?.source.source_title && ` · ${source.source.source_title}`}</p>
          <blockquote className="mt-1 whitespace-pre-wrap break-words">{citation.quote}</blockquote>
        </div>;
      })}
    </div>}
  </section>;
}
