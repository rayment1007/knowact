"""Check conservative parsing and exact evidence for named responsibility."""
import pytest
from pydantic import ValidationError

from app.core.services.fact_extraction_contract import AtomicResponsiblePersonCandidate, mock_fact_bundle
from app.core.services.fact_responsible_person import (
    parse_responsible_person_statement,
    responsible_person_attribution_reason,
)


SCOPE = "release checklist"
JOINT_NAMES = ["Alice Tan", "Ben Lim"]
JOINT_STATEMENT = "Alice Tan and Ben Lim are responsible for release checklist."


@pytest.mark.parametrize(("statement", "names", "original"), [
    ("Owner for release checklist: Alice Tan.", ["Alice Tan"], "Alice Tan"),
    ("Alice Tan owns release checklist.", ["Alice Tan"], "Alice Tan"),
    (JOINT_STATEMENT, JOINT_NAMES, "Alice Tan and Ben Lim"),
    ("Owner for release checklist: Alice Tan, Ben Lim, and Maya Lee.",
     ["Alice Tan", "Ben Lim", "Maya Lee"], "Alice Tan, Ben Lim, and Maya Lee"),
])
def test_parser_preserves_named_scope_and_original_group(statement, names, original):
    parsed = parse_responsible_person_statement(statement)
    assert parsed is not None and parsed.subject == SCOPE
    assert parsed.value_people == names
    assert parsed.original_value == original
    assert responsible_person_attribution_reason(statement, statement, names, SCOPE) is None


@pytest.mark.parametrize("statement", [
    "Owner for release checklist: Alice Tan or Ben Lim.",
    "Owner for release checklist: Alice Tan / Ben Lim.",
    "Owner for release checklist: The Team.",
    "Please assign Alice Tan to release checklist.",
    "Alice Tan may own release checklist.",
    "Alice Tan does not own release checklist.",
    "I own release checklist.",
    "Alice Tan owns release checklist?",
])
def test_no_explicit_owners_from_proposals_alternatives_or_pronouns(statement):
    assert parse_responsible_person_statement(statement) is None
    assert not mock_fact_bundle(statement, "Release notes", {}).facts


@pytest.mark.parametrize(("source", "excerpt", "people", "scope"), [
    (JOINT_STATEMENT, JOINT_STATEMENT, JOINT_NAMES, "deployment checklist"),
    (JOINT_STATEMENT, JOINT_STATEMENT, ["Alice Tan"], SCOPE),
    (JOINT_STATEMENT, JOINT_STATEMENT, ["Alice Tan", "Ben Lima"], SCOPE),
    (JOINT_STATEMENT, "Alice Tan and Ben Lim", JOINT_NAMES, SCOPE),
    (f"If approved, {JOINT_STATEMENT}", JOINT_STATEMENT, JOINT_NAMES, SCOPE),
    (f"Forwarded message\n> {JOINT_STATEMENT}", JOINT_STATEMENT, JOINT_NAMES, SCOPE),
    (f"Previous assignments:\n{JOINT_STATEMENT}", JOINT_STATEMENT, JOINT_NAMES, SCOPE),
    (f"{JOINT_STATEMENT} This assignment was revoked.", JOINT_STATEMENT, JOINT_NAMES, SCOPE),
    (f"{JOINT_STATEMENT[:-1]}? Please confirm.", JOINT_STATEMENT[:-1], JOINT_NAMES, SCOPE),
])
def test_excerpt_cannot_omit_names_scope_or_noncurrent_context(source, excerpt, people, scope):
    assert responsible_person_attribution_reason(source, excerpt, people, scope)


def test_provider_returns_typed_group_with_exact_evidence():
    candidate, = mock_fact_bundle(JOINT_STATEMENT, "Release notes", {}).facts
    assert isinstance(candidate, AtomicResponsiblePersonCandidate)
    assert candidate.model_dump() == {
        "fact_type": "RESPONSIBLE_PERSON",
        "subject": SCOPE,
        "value_people": JOINT_NAMES,
        "original_value": "Alice Tan and Ben Lim",
        "modality": "ASSERTION",
        "evidence_text": JOINT_STATEMENT,
        "source_context": "DIRECT",
    }
    with pytest.raises(ValidationError):
        AtomicResponsiblePersonCandidate.model_validate({**candidate.model_dump(), "value_choice": "PostgreSQL"})
    assert not mock_fact_bundle(JOINT_STATEMENT, "Event notes", {"source_kind": "calendar"}).facts
    assert not mock_fact_bundle(JOINT_STATEMENT, "Release notes", {"supported_fact_types": ["DECISION"]}).facts
