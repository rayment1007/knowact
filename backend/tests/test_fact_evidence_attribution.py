"""Adversarial source grounding controls, with synthetic data and no live AI.

These tests require the value to belong to the extracted subject, not merely
occur somewhere in its quoted paragraph. They are not an AI accuracy sample.
"""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.fact_models import FactEvidence, FactSourceSnapshot, FactVersion
from app.core.services.fact_extraction_contract import AtomicDateCandidate, FactBundleOutput
from app.core.services.fact_extraction_service import _validate_output
from app.core.services.fact_resolution_service import FactResolutionService
from app.core.services.fact_evidence_attribution import date_attribution_reason
from tests.test_fact_memory_service import memory


def _bundle(quote, *, subject="UAT review", date="2026-09-18", original="18 September 2026",
            previous=None, cue=None):
    return FactBundleOutput(
        summary="Meeting dates are stated in the source.", key_points=["Review each meeting's date."],
        evidence_text=quote,
        facts=[AtomicDateCandidate(
            fact_type="MEETING_TIME", subject=subject, occurrence=None, value_date=date,
            original_value=original, modality="ASSERTION", previous_value_date=previous,
            change_cue=cue, evidence_text=quote, source_context="DIRECT")],
    )


@pytest.mark.parametrize("source", [
    "UAT review is on 17 September 2026; kickoff is on 18 September 2026.",
    "UAT review is on 17 September 2026. Kickoff is on 18 September 2026.",
    "UAT review is on 17 September 2026 and kickoff is on 18 September 2026.",
])
def test_extraction_does_not_attribute_another_meetings_date_from_a_shared_quote(source):
    # A schema-valid provider mistake still needs a local grounding guard.
    _, candidates = _validate_output(_bundle(source), source, source, 0, "email")
    assert candidates[0]["outcome"] == "NEEDS_CLARIFICATION"
    assert candidates[0]["reason_codes"]


@pytest.mark.parametrize("subject,quote,date,original", [
    ("UAT review", "UAT review is on 17 September 2026", "2026-09-17", "17 September 2026"),
    ("kickoff", "kickoff is on 18 September 2026.", "2026-09-18", "18 September 2026"),
])
def test_exact_local_passage_keeps_independent_subject_date_pair(subject, quote, date, original):
    source = "UAT review is on 17 September 2026; kickoff is on 18 September 2026."
    output = _bundle(quote, subject=subject, date=date, original=original)
    _, candidates = _validate_output(output, source, source, 0, "email")
    assert candidates[0]["outcome"] == "PROPOSED"
    assert candidates[0]["value_date"] == date
    assert source[candidates[0]["span"]["start"]:candidates[0]["span"]["end"]] == quote


def test_explicit_same_subject_replacement_remains_supported():
    source = "UAT review was rescheduled from 17 September 2026 to 18 September 2026."
    output = _bundle(source, previous="2026-09-17", cue="rescheduled from")
    _, candidates = _validate_output(output, source, source, 0, "email")
    assert candidates[0]["outcome"] == "PROPOSED"
    assert candidates[0]["previous_value_date"] == "2026-09-17"
    assert candidates[0]["value_date"] == "2026-09-18"


def test_coordinated_replacement_subjects_remain_uncertain():
    source = "UAT review and kickoff were moved from 17 September 2026 to 18 September 2026."
    output = _bundle(source, previous="2026-09-17", cue="moved from")
    _, candidates = _validate_output(output, source, source, 0, "email")
    assert candidates[0]["outcome"] == "NEEDS_CLARIFICATION"


@pytest.mark.parametrize("value,excerpt,expected", [
    ("2026-09-18", "2026-09-18", None),
    ("2026-09-19", "2026-09-19", "DATE_ATTRIBUTION_UNCLEAR"),
    ("2026-09-20", "2026-09-20", "DATE_ATTRIBUTION_UNCLEAR"),
])
def test_calendar_attribution_uses_event_start_not_description_or_exclusive_end(value, excerpt, expected):
    source = "Event: UAT review\nDescription: Kickoff is 2026-09-20\nLocation: room\nStarts: 2026-09-18\nEnds: 2026-09-19"
    assert date_attribution_reason(source, excerpt, value, "UAT review", kind="calendar") == expected


@pytest.mark.parametrize("excerpt", [
    "UAT review is on 17 September 2026; kickoff is on 18 September 2026.",
    "18 September 2026",
])
def test_identity_review_rechecks_attribution_even_after_evidence_is_trimmed(memory, excerpt):
    m = memory
    source = "UAT review is on 17 September 2026; kickoff is on 18 September 2026."
    _, message = m.email(source)
    candidate = m.service.propose(
        project_id=m.project.id, canonical_key="candidate:" + uuid4().hex,
        source_kind="email", source_id=message.id, value_date="2026-09-18", excerpt=excerpt)
    candidate.extraction_context = {
        "identity_unverified": True, "requires_revalidation": False,
        "subject": "UAT review", "modality": "ASSERTION", "source_context": "DIRECT",
    }
    m.db.flush()
    evidence = m.db.get(FactEvidence, candidate.evidence_id)
    snapshot = m.db.get(FactSourceSnapshot, evidence.snapshot_id)
    service = FactResolutionService(m.db, owner_id=m.user.id, org_id=m.user.organization_id)
    resolved = service.resolve(
        candidate.id, expected_revision=candidate.revision,
        expected_source_fingerprint=snapshot.source_fingerprint, project_id=m.project.id,
        canonical_key="UAT review", occurrence_key="release 1", request_key=uuid4().hex)
    assert resolved.relationship == "UNCLEAR"
    assert resolved.comparison_json["can_approve"] is False
    with pytest.raises(HTTPException):
        service.review(
            resolved.id, expected_revision=resolved.revision, expected_head_id=None,
            expected_source_fingerprint=snapshot.source_fingerprint, decision="APPROVE",
            resolution_reason="A reason cannot make kickoff's date belong to UAT.", request_key=uuid4().hex)
    assert m.db.scalar(select(func.count()).select_from(FactVersion)) == 0


def test_user_edit_stays_pending_and_cannot_reassign_other_subjects_date(memory):
    m = memory
    source = "UAT review is on 17 September 2026; kickoff is on 18 September 2026."
    # Start from a valid controlled proposal, then use the normal edit path.
    original, _, _ = m.proposal(source)
    m.service.edit(original.id, expected_revision=original.revision, value_date="2026-09-18",
        excerpt="18 September 2026", request_key=uuid4().hex)
    assert original.status == "PENDING" and not original.comparison_ready
    with pytest.raises(HTTPException):
        m.service.record_comparison(original.id, revision=original.revision,
            expected_head_id=None, relationship="NEW")
    assert m.db.scalar(select(func.count()).select_from(FactVersion)) == 0


def test_old_prepared_comparison_cannot_bypass_attribution_on_approval(memory):
    m = memory
    source = "UAT review is on 17 September 2026; kickoff is on 18 September 2026."
    candidate, _, _ = m.proposal(source, value="2026-09-18", relationship=None)
    # Simulate a pre-fix saved comparison, not a client-supported API payload.
    candidate.relationship, candidate.comparison_ready = "NEW", True
    m.db.flush()
    with pytest.raises(HTTPException):
        m.service.review(candidate.id, **m.request(candidate))
    assert m.db.scalar(select(func.count()).select_from(FactVersion)) == 0
