"""Score raw-text extraction by the offline KnowAct provider on a verified corpus."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from time import perf_counter

from validate_corpus_v1 import validate

HERE = Path(__file__).resolve().parent
VALUE_FIELDS = ("value_date", "value_datetime", "value_status", "value_choice", "value_people")


def canonical(value):
    if isinstance(value, list):
        return sorted(canonical(item) for item in value)
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    return value


def subject_key(subject, kind):
    words = re.findall(r"\w+", canonical(subject) or "")
    if words[:1] == ["the"]:
        words = words[1:]
    if kind == "MEETING_TIME" and len(words) > 1 and words[-1] == "meeting":
        words.pop()
    return words


def examine(row, claim):
    kind = row["fact_type"]
    data = claim.model_dump()
    value = next((data.get(field) for field in VALUE_FIELDS if data.get(field) is not None), None)
    same_type = row["case_kind"] == "comparison" and data["fact_type"] == kind
    value_ok = same_type and canonical(value) == canonical(row["candidate_value"])
    subject_ok = same_type and subject_key(data["subject"], kind) == subject_key(row["expected_subject"], kind)
    occurrence = row["expected_occurrence"]
    identity_ok = subject_ok and (not occurrence or canonical(data.get("occurrence")) == canonical(occurrence))
    excerpt, gold = data["evidence_text"], row["evidence"]
    in_source = bool(excerpt and excerpt in row["text"])
    overlaps = bool(gold and (gold in excerpt or excerpt in gold))
    supported = bool(in_source and overlaps and value_ok and identity_ok)
    return dict(fact_type=data["fact_type"], subject=data["subject"], occurrence=data.get("occurrence"),
                value=value, evidence=excerpt, type_match=same_type, value_match=value_ok,
                identity_match=identity_ok, verbatim=in_source, supported=supported)


def tally(cases):
    eligible = [case for case in cases if case["kind"] == "comparison"]
    outputs = [claim for case in cases for claim in case["claims"]]
    counts = {"gold_claims": len(eligible), "emitted_claims": len(outputs),
              "verbatim_claims": sum(c["verbatim"] for c in outputs),
              "supported_claims": sum(c["supported"] for c in outputs)}
    for metric in ("type_match", "value_match", "identity_match", "supported"):
        counts["gold_rows_with_" + metric] = sum(any(c[metric] for c in case["claims"]) for case in eligible)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, default=HERE.parents[1])
    parser.add_argument("--split", choices=["holdout","development"], default="holdout")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    manifest = validate(HERE)[args.split]
    backend = args.backend.resolve()
    sys.path.insert(0, str(backend))
    from app.core.services.fact_extraction_contract import mock_fact_bundle
    rows = [json.loads(line) for line in (HERE / manifest["file"]).read_text(encoding="utf-8").splitlines()]
    cases = []
    start = perf_counter()
    for row in rows:
        if row["case_kind"] == "failure":
            cases.append(dict(id=row["id"], kind="failure", fact_type=row["fact_type"],
                              status="unavailable_input", claims=[]))
            continue
        # Only these source fields are visible to the fixture provider.
        bundle = mock_fact_bundle(row["text"], row["title"], {"source_kind":row["source_kind"]})
        claims = [examine(row, claim) for claim in bundle.facts]
        cases.append(dict(id=row["id"], kind=row["case_kind"], fact_type=row["fact_type"],
                          status="processed", claims=claims))
    counts = tally(cases)
    report = dict(provider="mock_fact_bundle", split=args.split, corpus_sha256=manifest["sha256"],
                  harness_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  provider_source_sha256=hashlib.sha256((backend / "app/core/services/fact_extraction_contract.py").read_bytes()).hexdigest(),
                  wall_ms=round((perf_counter()-start)*1000,3), paid_calls=0, provider_tokens=0, provider_cost_usd=0, retries=0,
                  counts=counts, sources_attempted=sum(c["status"] == "processed" for c in cases),
                  controls_emitting_claims={c["id"]:len(c["claims"]) for c in cases if c["kind"] != "comparison" and c["claims"]},
                  by_type={t:tally([c for c in cases if c["fact_type"] == t]) for t in sorted({c["fact_type"] for c in cases if c["fact_type"]})},
                  cases=cases)
    args.report.write_bytes((json.dumps(report,indent=2,ensure_ascii=False)+"\n").encode())
    print(counts)

if __name__ == "__main__":
    main()
