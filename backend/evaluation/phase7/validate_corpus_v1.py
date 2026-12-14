"""Check the frozen Phase 7 corpus with Python's standard library."""
import argparse
from collections import Counter
from datetime import date, datetime
import hashlib
import json
from pathlib import Path


TYPES = {"DEADLINE", "MEETING_TIME", "PROJECT_STATUS", "DECISION", "RESPONSIBLE_PERSON"}
RELATIONS = {"NEW", "SAME", "REVISION", "CONFLICT", "UNCLEAR"}
KINDS = {"source", "email", "file", "calendar"}
SPLITS = ("development", "holdout")
REVIEWS = {"APPROVE", "REJECT", "KEEP_UNRESOLVED", "EDIT"}
STATUS = {"NOT_STARTED", "IN_PROGRESS", "BLOCKED", "COMPLETED"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def timestamp(value):
    if value is None:
        return None
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    check(result.utcoffset() is not None, f"missing timezone in {value}")
    return result


def check_value(kind, value):
    if value is None:
        return
    if kind in {"MEETING_TIME", "DEADLINE"}:
        check(date.fromisoformat(value).isoformat() == value, "noncanonical date")
    elif kind == "PROJECT_STATUS":
        check(value in STATUS, "unknown status")
    elif kind == "RESPONSIBLE_PERSON":
        check(isinstance(value, list) and value and all(isinstance(p, str) and p.strip() for p in value),
              "expected named people")
        check(value == sorted(set(value), key=str.casefold), "expected unique, sorted people")
    else:
        check(kind == "DECISION" and isinstance(value, str) and value.strip(), "invalid choice")


def inspect_row(row, split):
    check(row["split"] == split and type(row["version"]) is int and row["version"] == 1, "version/split")
    check(row["id"] and row["family"] and row["reference_project"] and row["label_reason"], "missing identity/rationale")
    check(row["source_kind"] in KINDS and isinstance(row["text"], str), "invalid source")
    source = timestamp(row["source_time"])
    previous = timestamp(row["accepted_source_time"])
    captured = timestamp(row["captured_at"])
    reviewed = timestamp(row["reviewed_at"])
    check(captured and (not source or source <= captured) and (not reviewed or captured <= reviewed), "chronology")
    before, after, proposed = (row[key] for key in ("accepted_before", "accepted_after", "candidate_value"))
    check((previous is None) == (before is None), "prior timestamp and value must agree")
    for value in (before, after, proposed):
        check_value(row["fact_type"], value)
    if row["case_kind"] != "comparison":
        check(row["case_kind"] in {"no_fact", "invalid", "failure"}, "unknown control")
        check(row["relationship"] is None and row["review"] == "NO_REVIEW", "control relation/review")
        check(row["evidence"] is None and proposed is None and row["candidate_date"] is None, "control claim")
        check(before == after and reviewed is None, "control changed state")
        check(row["case_kind"] != "failure" or row.get("failure_kind"), "missing failure injection")
        return
    relation = row["relationship"]
    check(relation in RELATIONS and row["fact_type"] in TYPES, "unknown relation/fact type")
    check(row["evidence"] and row["evidence"] in row["text"], "quote absent from source")
    check(row["expected_subject"] and row["expected_subject"].casefold() in row["text"].casefold(), "subject absent")
    check(isinstance(row["candidate_identity_verified"], bool), "identity verification flag")
    if row["candidate_identity_verified"]:
        check(row["candidate_project"] == row["reference_project"] and row["candidate_identity"] == row["reference_identity"],
              "mismatched verified identity")
        check(row["candidate_occurrence"] == row["reference_occurrence"], "occurrence mismatch")
    else:
        check(relation == "UNCLEAR" and row["candidate_identity"] is None and row["candidate_project"] is None,
              "unverified identity assigned")
    occurrence = row["expected_occurrence"]
    check(not occurrence or occurrence in row["evidence"], "occurrence absent from quote")
    expected_date = proposed if row["fact_type"] in {"MEETING_TIME", "DEADLINE"} else None
    check(proposed is not None and row["candidate_date"] == expected_date, "candidate value/date")
    check((relation == "NEW") == (before is None), "accepted head incompatible with label")
    check(relation != "SAME" or proposed == before, "SAME value mismatch")
    check(relation not in {"CONFLICT", "REVISION"} or proposed != before, "no changed value")
    check(row["review"] in REVIEWS and reviewed, "missing scripted review")
    check(row["review"] != "APPROVE" or relation in {"NEW", "SAME", "REVISION"}, "unsafe approval")
    check(after == (proposed if row["review"] == "APPROVE" else before), "incorrect reviewed state")


def inspect_split(root, split):
    filename = f"{split}-v1.jsonl"
    data = (root / filename).read_bytes()
    rows = []
    for line_number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        try:
            row = json.loads(line)
            inspect_row(row, split)
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"{filename}:{line_number}: {exc}") from exc
        rows.append(row)
    comparisons = [row for row in rows if row["case_kind"] == "comparison"]
    required_pairs = {(fact, label) for fact in TYPES for label in RELATIONS}
    frequencies = Counter((r["fact_type"], r["relationship"]) for r in comparisons)
    check(set(frequencies) == required_pairs and set(frequencies.values()) == {2}, f"{split} fact/label coverage")
    check({r["source_kind"] for r in comparisons} == KINDS, f"{split} source coverage")
    check({r["review"] for r in comparisons} == REVIEWS, f"{split} review coverage")
    counts = dict(Counter(r["case_kind"] for r in rows))
    check(counts == {"comparison": 50, "no_fact": 2, "invalid": 2, "failure": 1}, f"{split} case counts")
    summary = {"file": filename, "sha256": hashlib.sha256(data).hexdigest(), "rows": len(rows),
               "case_counts": counts, "comparison_families": len({r["family"] for r in comparisons}),
               "comparison_source_counts": dict(Counter(r["source_kind"] for r in comparisons))}
    return rows, summary


def validate(root):
    manifest = json.loads((root / "manifest-v1.json").read_text(encoding="utf-8"))
    groups = {}
    for split in SPLITS:
        rows, summary = inspect_split(root, split)
        check(summary == manifest["splits"][split], f"{split} manifest or byte hash changed")
        groups[split] = rows
    all_rows = groups["development"] + groups["holdout"]
    check(len({r["id"] for r in all_rows}) == len(all_rows), "duplicate case id")
    for field in ("family", "reference_project", "text"):
        left, right = ({r[field].strip().casefold() for r in groups[split]} for split in SPLITS)
        check(not (left & right), f"cross-split overlap in {field}")
    return manifest["splits"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    print(json.dumps(validate(args.root), indent=2))
