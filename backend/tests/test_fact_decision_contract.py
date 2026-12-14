"""Verify exact choice grounding and provider schema for explicit decisions."""
import pytest
from pydantic import ValidationError

from app.core.services.fact_decision import (
    MAX_DECISION_CHARS,
    decision_attribution_reason,
    decision_excerpt_has_choice,
    decision_subject_key,
    normalize_decision_choice,
    parse_decision_statement,
)
from app.core.services.fact_extraction_contract import AtomicDecisionCandidate, mock_fact_bundle


TOPIC = "Database storage"
CHOICE = "Use PostgreSQL"
STATEMENT = f"Decision for {TOPIC}: {CHOICE}."


@pytest.mark.parametrize("text,choice", [
    (STATEMENT, CHOICE),
    ("For Database storage, we decided to use PostgreSQL v16.2.", "use PostgreSQL v16.2"),
    ("Final decision on Database storage: Use PostgreSQL (v16).", "Use PostgreSQL (v16)"),
])
def test_named_decision_keeps_exact_choice_and_topic(text, choice):
    parsed = parse_decision_statement(text)
    assert parsed and parsed.subject == TOPIC and parsed.value_choice == choice
    assert parsed.original_value in text
    assert decision_attribution_reason(text, text, choice, "The database storage") is None
    assert decision_attribution_reason(text, text, choice, "Project architecture") == "DECISION_SUBJECT_NOT_SUPPORTED"


@pytest.mark.parametrize("statement", [
    "Proposed decision for Database storage: Use PostgreSQL.",
    "For Database storage, we decided not to use PostgreSQL.",
    "Decision for the project: Use PostgreSQL.",
    "Decision for Database storage: Use PostgreSQL or SQLite.",
    "Decision for Database storage: Use PostgreSQL / SQLite.",
    "Decision for Database storage: Use PostgreSQL pending approval.",
    "Decision for Database storage: Use PostgreSQL?",
    "Decision for Database storage: " + "X" * (MAX_DECISION_CHARS + 1) + ".",
])
def test_parser_does_not_create_choices_from_nonfinal_or_ambiguous_text(statement):
    assert parse_decision_statement(statement) is None
    assert not mock_fact_bundle(statement, "Meeting notes", {}).facts


@pytest.mark.parametrize("text,excerpt", [
    ("If approved, " + STATEMENT, STATEMENT),
    ("Prior decisions:\n> " + STATEMENT, STATEMENT),
    ("Pending approval:\n" + STATEMENT, STATEMENT),
    ("Previous decisions:\n" + STATEMENT, STATEMENT),
    ("Original decision:\n" + STATEMENT, STATEMENT),
    ("Old decision:\n" + STATEMENT, STATEMENT),
    (STATEMENT[:-1] + "; this is only a proposal.", STATEMENT[:-1]),
    (STATEMENT + " This is only a proposal.", STATEMENT),
    (STATEMENT + " This decision was rescinded.", STATEMENT),
    (STATEMENT[:-1] + "; this decision was revoked.", STATEMENT[:-1]),
    (STATEMENT[:-1] + "? Please confirm.", STATEMENT[:-1]),
    (STATEMENT + "\nIf approved, " + STATEMENT, STATEMENT),
    (STATEMENT, CHOICE),
])
def test_excerpt_cannot_strip_scope_or_qualifiers(text, excerpt):
    assert decision_attribution_reason(text, excerpt, CHOICE, TOPIC)


def test_choice_normalization_preserves_case_and_punctuation():
    assert decision_subject_key(" The DATABASE-storage ") == "database-storage"
    assert decision_subject_key("C++") != decision_subject_key("C#")
    assert normalize_decision_choice(" Use \tPostgreSQL (16.2) ") == "Use PostgreSQL (16.2)"
    assert decision_excerpt_has_choice(STATEMENT, CHOICE)
    assert not decision_excerpt_has_choice(STATEMENT, "Use Postgre")
    assert not decision_excerpt_has_choice(STATEMENT, "Use POSTGRESQL")
    assert decision_attribution_reason(STATEMENT, STATEMENT, CHOICE, TOPIC, kind="calendar")


def test_provider_shapes_cover_final_and_unsupported_sources():
    candidate, = mock_fact_bundle(STATEMENT, "Meeting notes", {}).facts
    assert isinstance(candidate, AtomicDecisionCandidate)
    assert candidate.model_dump() == {
        "fact_type": "DECISION", "subject": TOPIC, "value_choice": CHOICE,
        "original_value": CHOICE, "modality": "ASSERTION", "evidence_text": STATEMENT, "source_context": "DIRECT",
    }
    with pytest.raises(ValidationError):
        AtomicDecisionCandidate.model_validate({**candidate.model_dump(), "value_date": "2026-11-19"})
    assert not mock_fact_bundle(STATEMENT, "Event notes", {"source_kind": "calendar"}).facts
    assert not mock_fact_bundle(STATEMENT, "Meeting notes", {"supported_fact_types": ["DEADLINE"]}).facts
