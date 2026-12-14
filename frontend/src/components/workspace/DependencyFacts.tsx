import { Link } from "react-router-dom";
import type { DependencyFact } from "@/api/workspaceBrowser";
import { EffectivePeriod, factValueLabel } from "./FactStatus";

export function DependencyFacts({ facts }: { facts: DependencyFact[] }) {
  if (!facts.length) return null;
  return <section className="space-y-1 text-sm">
    <h3 className="font-medium">Accepted facts used for this review</h3>
    <ul className="space-y-1">{facts.map(fact => <li key={fact.version_id}>
      <Link className="text-blue-700 underline" to={`/workspace/knowledge?memory=current&fact=version:${fact.version_id}`} target="_blank" rel="noreferrer">{fact.label}</Link>
      {" · "}{factValueLabel(fact.value)}<EffectivePeriod value={fact.value} />
    </li>)}</ul>
  </section>;
}
