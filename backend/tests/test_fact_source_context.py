"""Quoted-source controls across extraction, comparison and approval.

Synthetic provider outputs exercise persisted review boundaries. These tests
do not measure model quality and never call a live provider.
"""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.fact_models import FactProposal, FactReview, FactVersion
from app.core.services.fact_extraction_contract import AtomicDateCandidate, FactBundleOutput
from app.core.services.fact_extraction_service import _validate_output
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_memory_service import memory
from tests.test_fact_resolution_service import approve, candidate, resolve


STATEMENT = "The UAT review is on 18 September 2026."
VALUE = "2026-09-18"


def _bundle(source, excerpt=STATEMENT, *, context="DIRECT"):
    return FactBundleOutput(
        summary="A synthetic email contains a meeting date.", key_points=[],
        evidence_text=source, facts=[AtomicDateCandidate(
            fact_type="MEETING_TIME", subject="UAT review", occurrence=None,
            value_date=VALUE, original_value="18 September 2026", modality="ASSERTION",
            previous_value_date=None, change_cue=None, evidence_text=excerpt,
            source_context=context,
        )],
    )


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


NON_DIRECT_SOURCES = [
    pytest.param("> " + STATEMENT, "QUOTED", id="trimmed-quote-marker"),
    pytest.param("  >> " + STATEMENT, "QUOTED", id="indented-nested-quote"),
    pytest.param("On Tue, 1 September 2026, Reviewer wrote:\n" + STATEMENT,
                 "QUOTED", id="reply-header"),
    pytest.param("---------- Forwarded message ---------\n" + STATEMENT,
                 "FORWARDED", id="forwarded-header"),
    pytest.param("Begin forwarded message:\n" + STATEMENT,
                 "FORWARDED", id="begin-forwarded-header"),
    pytest.param(STATEMENT + "\n> " + STATEMENT, "UNCLEAR", id="duplicate-direct-and-quoted"),
]


@pytest.mark.parametrize("source,context", NON_DIRECT_SOURCES)
def test_extraction_rechecks_source_position_when_provider_claims_direct(workflow, source, context):
    w = workflow
    _, message = w.email(source)
    w.provider.prepare_fact_bundle.return_value = _bundle(source)
    response = w.request("email", message.id)
    assert response.status_code == 200, response.text
    extraction = response.json()["fact_extraction"]
    assert extraction["status"] == "SUCCEEDED"
    item = extraction["candidates"][0]
    assert item["source_context"] == context
    assert item["outcome"] == "NEEDS_CLARIFICATION"
    assert "SOURCE_CONTEXT_REQUIRES_REVIEW" in item["reason_codes"]
    assert item["proposal_id"] is None
    assert _count(w.db, FactProposal) == _count(w.db, FactVersion) == 0


@pytest.mark.parametrize("source", [
    STATEMENT,
    "> An earlier unrelated message.\n" + STATEMENT,
    "The original message is archived.\n" + STATEMENT,
    "We discussed a forwarded message yesterday.\n" + STATEMENT,
])
def test_direct_source_passages_remain_pending_candidates(workflow, source):
    w = workflow
    _, message = w.email(source)
    w.provider.prepare_fact_bundle.return_value = _bundle(source)
    response = w.request("email", message.id)
    assert response.status_code == 200, response.text
    item = response.json()["fact_extraction"]["candidates"][0]
    assert item["source_context"] == "DIRECT"
    assert item["outcome"] == "PROPOSED"
    assert item["proposal_id"] is not None
    assert item["proposal_status"] == "PENDING"
    assert _count(w.db, FactVersion) == 0


@pytest.mark.parametrize("context", ["QUOTED", "FORWARDED", "UNCLEAR"])
def test_direct_looking_text_does_not_upgrade_provider_uncertainty(context):
    _, items = _validate_output(_bundle(STATEMENT, context=context),
                                STATEMENT, STATEMENT, 0, "email")
    assert items[0]["source_context"] != "DIRECT"
    assert items[0]["outcome"] == "NEEDS_CLARIFICATION"
    assert "SOURCE_CONTEXT_REQUIRES_REVIEW" in items[0]["reason_codes"]


@pytest.mark.parametrize("header,context", [
    ("On Tue, 1 September 2026, Reviewer wrote:\n", "QUOTED"),
    ("Begin forwarded message:\n", "FORWARDED"),
])
def test_prior_segment_header_is_not_lost_at_extraction_boundary(header, context):
    prefix = header + ("Earlier discussion.\n" * 450)
    source = prefix + STATEMENT
    _, items = _validate_output(_bundle(STATEMENT), STATEMENT, source, len(prefix), "email")
    assert items[0]["source_context"] == context
    assert items[0]["outcome"] == "NEEDS_CLARIFICATION"


@pytest.mark.parametrize("source,_context", NON_DIRECT_SOURCES)
def test_old_prepared_new_comparison_rechecks_quote_context_before_approval(memory, source, _context):
    m = memory
    _, message = m.email(source)
    proposal = m.service.propose(project_id=m.project.id, canonical_key="UAT review",
        occurrence_key="release 1", source_kind="email", source_id=message.id,
        value_date=VALUE, excerpt=STATEMENT)
    # A saved comparison from before this guard must not authorize a new fact.
    # This is controlled legacy state, not a public comparison payload.
    proposal.relationship, proposal.comparison_ready = "NEW", True
    m.db.flush()
    with pytest.raises(HTTPException) as error:
        m.service.review(proposal.id, **m.request(proposal))
    assert error.value.status_code == 409
    assert _count(m.db, FactVersion) == _count(m.db, FactReview) == 0


@pytest.mark.parametrize("source,_context", NON_DIRECT_SOURCES)
def test_resolved_quote_cannot_be_approved_with_a_manual_reason(memory, source, _context):
    m = memory
    original, _, _ = candidate(m, source, VALUE, excerpt=STATEMENT)
    resolved = resolve(m, original)
    assert resolved.relationship == "UNCLEAR"
    assert "NON_DIRECT_STATEMENT" in resolved.comparison_json["reason_codes"]
    assert resolved.comparison_json["can_approve"] is False
    with pytest.raises(HTTPException) as error:
        approve(m, resolved, resolution_reason="A reason cannot make quoted text a direct assertion.")
    assert error.value.status_code == 409
    assert _count(m.db, FactVersion) == _count(m.db, FactReview) == 0


@pytest.mark.parametrize("source", [
    STATEMENT,
    "> An earlier unrelated message.\n" + STATEMENT,
    "The original message is archived.\n" + STATEMENT,
])
def test_independently_reviewed_direct_passage_can_establish_current(memory, source):
    m = memory
    original, _, _ = candidate(m, source, VALUE, excerpt=STATEMENT)
    resolved = resolve(m, original)
    assert resolved.relationship == "NEW"
    review = approve(m, resolved)
    version = m.db.get(FactVersion, review.result_version_id)
    assert version.value_json["date"] == VALUE
    assert version.status == "CURRENT"
    assert _count(m.db, FactVersion) == _count(m.db, FactReview) == 1


def test_editing_quote_to_remove_marker_does_not_make_it_direct(memory):
    m = memory
    original, _, _ = candidate(m, "> " + STATEMENT, VALUE)
    m.service.edit(original.id, expected_revision=original.revision,
        value_date=VALUE, excerpt=STATEMENT, request_key=uuid4().hex)
    resolved = resolve(m, original)
    assert resolved.relationship == "UNCLEAR"
    assert "NON_DIRECT_STATEMENT" in resolved.comparison_json["reason_codes"]
    with pytest.raises(HTTPException):
        approve(m, resolved, resolution_reason="Trimming the marker must not change source context.")
    assert _count(m.db, FactVersion) == 0
    assert _count(m.db, FactReview) == 1  # EDIT only; no accepted version.


@pytest.mark.parametrize("source,expected", [
    ("> " + STATEMENT, "QUOTED"),
    ("> An earlier unrelated message.\n" + STATEMENT, "DIRECT"),
    ("The original message is archived.\n" + STATEMENT, "DIRECT"),
    ("Begin forwarded message:\n" + STATEMENT, "FORWARDED"),
])
def test_demo_provider_uses_the_same_quote_boundaries(workflow, source, expected):
    from app.core.services.fact_extraction_contract import mock_fact_bundle
    w = workflow
    _, message = w.email(source)
    w.provider.prepare_fact_bundle.side_effect = mock_fact_bundle
    response = w.request("email", message.id)
    assert response.status_code == 200, response.text
    item = response.json()["fact_extraction"]["candidates"][0]
    assert item["source_context"] == expected
    assert item["outcome"] == ("PROPOSED" if expected == "DIRECT" else "NEEDS_CLARIFICATION")
    assert _count(w.db, FactVersion) == 0
