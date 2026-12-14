"""Meeting date assertions must preserve the modality of the source statement."""
import pytest
from fastapi import HTTPException

from app.core.fact_models import FactEvidenceLink, FactProposal, FactReview, FactVersion
from app.core.services.ai_provider import MockAIProvider
from tests.test_fact_extraction_workflow import _output, workflow
from tests.test_fact_memory_service import memory
from tests.test_fact_resolution_service import approve, baseline, candidate, count, resolve


DATE = "18 September 2026"
ISO_DATE = "2026-09-18"
CLAIM = f"the UAT review is on {DATE}"


def extract(workflow, source, excerpt, **overrides):
    _, message = workflow.email(source)
    values = {"previous_value_date": None, "change_cue": None, **overrides}
    workflow.provider.prepare_fact_bundle.return_value = _output(text=excerpt, **values)
    response = workflow.request("email", message.id)
    assert response.status_code == 200, response.text
    item, = response.json()["fact_extraction"]["candidates"]
    return item


@pytest.mark.parametrize("source,excerpt", [
    (f"Subject to approval, {CLAIM}.", f"{CLAIM}."),
    (f"Unless the venue changes, {CLAIM}.", f"{CLAIM}."),
    (f"The UAT review isn't on {DATE}.", f"The UAT review isn't on {DATE}."),
    (f"The UAT review won’t be on {DATE}.", f"The UAT review won’t be on {DATE}."),
    (f"Please confirm whether {CLAIM}?", CLAIM),
    (f"Subject to approval:\n{CLAIM}.", f"{CLAIM}."),
    (f"{CLAIM}. If approved, {CLAIM}.", f"{CLAIM}."),
    (f"{CLAIM}; however, this is still unconfirmed.", CLAIM),
])
def test_extraction_does_not_turn_qualified_wording_into_a_date_proposal(workflow, source, excerpt):
    item = extract(workflow, source, excerpt)
    assert item["outcome"] == "NEEDS_CLARIFICATION"
    assert item["modality"] != "ASSERTION"
    assert item["proposal_id"] is None
    assert workflow.db.query(FactProposal).count() == 0


@pytest.mark.parametrize("source,excerpt,overrides", [
    ("The UAT review is on 18 May 2026.", "The UAT review is on 18 May 2026.",
     {"value_date": "2026-05-18", "original_value": "18 May 2026"}),
    (f"Subject to approval, the design review will go ahead; {CLAIM}.",
     f"{CLAIM}.", {}),
])
def test_extraction_keeps_independent_direct_dates(workflow, source, excerpt, overrides):
    item = extract(workflow, source, excerpt, **overrides)
    assert item["outcome"] == "PROPOSED"
    assert item["modality"] == "ASSERTION"
    assert item["proposal_id"]


def test_direct_wording_does_not_upgrade_a_model_question(workflow):
    item = extract(workflow, f"{CLAIM}.", f"{CLAIM}.", modality="QUESTION")
    assert item["modality"] == "QUESTION"
    assert item["proposal_id"] is None


@pytest.mark.parametrize("date", ["18 May 2026", "May 18, 2026"])
def test_demo_provider_recognizes_may_as_the_month_in_a_complete_date(date):
    facts = MockAIProvider().prepare_fact_bundle(f"The UAT review is on {date}.", "UAT review", {}).facts
    assert len(facts) == 1 and facts[0].modality == "ASSERTION"
    assert facts[0].value_date == "2026-05-18"


def test_conditional_revision_cannot_replace_current_date(memory):
    m = memory
    original = baseline(m)
    excerpt = f"UAT review was rescheduled from 17 September 2026 to {DATE}."
    item, _, _ = candidate(m, "Subject to approval, " + excerpt, ISO_DATE, day=2, excerpt=excerpt)
    compared = resolve(m, item)
    assert compared.relationship == "UNCLEAR"
    assert not compared.comparison_json["can_approve"]
    with pytest.raises(HTTPException) as error:
        approve(m, compared, resolution_reason="I would like to use the proposed date.")
    assert error.value.status_code == 409
    version = m.db.get(FactVersion, original.result_version_id)
    assert version.status == "CURRENT" and version.value_json["date"] == "2026-09-17"
    assert count(m, FactVersion) == count(m, FactReview) == count(m, FactEvidenceLink) == 1


def test_saved_legacy_comparison_rechecks_the_statement_at_approval(memory):
    m = memory
    _, message = m.email(f"Subject to approval, {CLAIM}.")
    prepared = m.service.propose(project_id=m.project.id, canonical_key="UAT review",
        source_kind="email", source_id=message.id, value_date=ISO_DATE, excerpt=f"{CLAIM}.")
    prepared.relationship, prepared.comparison_ready = "NEW", True
    m.db.flush()
    with pytest.raises(HTTPException) as error:
        approve(m, prepared)
    assert error.value.status_code == 409
    assert count(m, FactVersion) == count(m, FactReview) == count(m, FactEvidenceLink) == 0


def test_unconditional_revision_still_advances_current_date(memory):
    m = memory
    original = baseline(m)
    text = f"The UAT review was rescheduled from 17 September 2026 to {DATE}."
    item, _, _ = candidate(m, text, ISO_DATE, day=2)
    compared = resolve(m, item)
    assert compared.relationship == "REVISION"
    accepted = approve(m, compared)
    assert m.db.get(FactVersion, original.result_version_id).status == "SUPERSEDED"
    current = m.db.get(FactVersion, accepted.result_version_id)
    assert current.status == "CURRENT" and current.value_json["date"] == ISO_DATE
