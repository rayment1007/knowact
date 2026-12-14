"""Offline checks for a strict typed status and exact evidence contract."""
import pytest
from openai.lib._pydantic import to_strict_json_schema
from pydantic import ValidationError

from app.core.services.ai_provider import MockAIProvider
from app.core.services.fact_extraction_contract import AtomicDateCandidate, AtomicStatusCandidate, FactBundleOutput
from app.core.services.fact_project_status import status_attribution_reason, status_original_value_matches, status_subject_key


@pytest.mark.parametrize(("wording", "raw", "state"), [
    ("is complete", "complete", "COMPLETED"),
    ("has been completed", "completed", "COMPLETED"),
    ("is in progress", "in progress", "IN_PROGRESS"),
    ("remains blocked", "blocked", "BLOCKED"),
    ("has not started", "not started", "NOT_STARTED"),
])
def test_offline_provider_carries_exact_named_status_wording(wording, raw, state):
    sentence = f"API integration {wording}."
    bundle = MockAIProvider().prepare_fact_bundle(sentence, "Synthetic project update", {})
    candidate, = bundle.facts
    assert isinstance(candidate, AtomicStatusCandidate)
    assert (candidate.subject, candidate.value_status, candidate.original_value) == ("API integration", state, raw)
    assert candidate.modality == "ASSERTION" and candidate.evidence_text == sentence
    assert status_original_value_matches(raw, state)
    assert status_attribution_reason(sentence, sentence, state, "api-integration") is None


@pytest.mark.parametrize(("source", "quote"), [
    ("API integration is not complete.", "API integration is not complete."),
    ("If approved, API integration is complete.", "API integration is complete."),
    ("Unless QA objects API integration is complete.", "Unless QA objects API integration is complete."),
    ("Is API integration complete?", "Is API integration complete?"),
    ("API integration is complete?", "API integration is complete"),
    ("API integration and QA is complete.", "API integration and QA is complete."),
    ("The project is complete.", "The project is complete."),
    ("This project is complete.", "This project is complete."),
    ("The team believes API integration is complete.", "The team believes API integration is complete."),
    ("API integration is complete.", "complete"),
    ("> API integration is complete.", "API integration is complete."),
    ("Tentative:\nAPI integration is complete.", "API integration is complete."),
    ("API integration is complete; however, this remains unconfirmed.", "API integration is complete"),
    ("API integration is complete. If approved, API integration is complete.", "API integration is complete."),
])
def test_status_evidence_cannot_be_detached_from_its_scope_or_qualification(source, quote):
    assert status_attribution_reason(source, quote, "COMPLETED", "API integration")


def test_same_source_does_not_turn_workstream_completion_into_project_completion():
    source = "Project Atlas is in progress; API integration is complete."
    assert status_attribution_reason(source, "API integration is complete.", "COMPLETED", "API integration") is None
    assert status_attribution_reason(source, "Project Atlas is in progress", "IN_PROGRESS", "Project Atlas") is None
    assert status_attribution_reason(source, "API integration is complete.", "COMPLETED", "Project Atlas") == "STATUS_SUBJECT_NOT_SUPPORTED"
    assert status_attribution_reason(source, "API integration is complete.", "COMPLETED", "API integration", kind="calendar") == "STATUS_SOURCE_UNSUPPORTED"


def test_scope_normalization_keeps_named_it_workstream():
    source = "The IT-integration is complete."
    assert status_subject_key("The IT-integration") == "it integration"
    assert status_attribution_reason(source, source, "COMPLETED", "IT integration") is None
    assert status_attribution_reason("It is complete.", "It is complete.", "COMPLETED", "It")


def test_mixed_provider_bundle_schema_keeps_status_and_date_values_separate():
    content = "API integration is complete. The UAT meeting is on 18 September 2026."
    bundle = MockAIProvider().prepare_fact_bundle(content, "Synthetic project update", {})
    assert [type(candidate) for candidate in bundle.facts] == [AtomicStatusCandidate, AtomicDateCandidate]
    assert FactBundleOutput.model_validate_json(bundle.model_dump_json()) == bundle
    status = bundle.facts[0].model_dump()
    with pytest.raises(ValidationError):
        AtomicStatusCandidate.model_validate({**status, "value_date": "2026-09-18"})
    with pytest.raises(ValidationError):
        AtomicStatusCandidate.model_validate({**status, "value_status": "OVERDUE"})
    schema = to_strict_json_schema(FactBundleOutput)
    refs = {branch["$ref"] for branch in schema["properties"]["facts"]["items"]["anyOf"]}
    assert {"#/$defs/AtomicDateCandidate", "#/$defs/AtomicStatusCandidate"} <= refs
    fields = schema["$defs"]["AtomicStatusCandidate"]
    assert set(fields["required"]) == set(fields["properties"])
    assert fields["additionalProperties"] is False and "value_date" not in fields["properties"]
