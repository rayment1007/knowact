"""Authenticated, synthetic evaluation controls. All provider outputs are fixed."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.fact_extraction_models import FactExtractionRun
from app.core.fact_models import FactReview, FactVersion
from app.core.models import ActionItem, SourceItem, User
from app.core.services.ai_provider import AIProviderError, CopilotAnswerOutput, CopilotProposedArtifact
from app.modules.cwi.models import CopilotArtifact, ExternalOperation
from app.modules.cwi.routers.copilot import _ai_provider
from tests.test_copilot_fact_memory import ask, ready
from tests.test_cwi_copilot_routes import cwi_client
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_memory_service import _approve, memory


@pytest.mark.parametrize("citation_case", ["missing", "unknown", "same_org_peer", "mixed"])
def test_copilot_citations_are_bounded_to_the_requesting_user(ready, citation_case):
    client, m = ready
    _, visible = m.email("Orion's agreed color is green.")
    peer = User(organization_id=m.user.organization_id, email="peer@example.test",
                full_name="Peer", password_hash="unused", role="MEMBER")
    m.db.add(peer)
    m.db.flush()
    private_text = "Orion is using the confidential violet checklist."
    private = SourceItem(organization_id=peer.organization_id, created_by=peer.id,
                         source_type="MANUAL", title="Orion checklist", content=private_text)
    m.db.add(private)
    m.db.flush()
    cited = {
        "missing": [], "unknown": [uuid4()], "same_org_peer": [private.id],
        "mixed": [private.id, visible.id, visible.id],
    }[citation_case]
    provider = Mock()
    provider.answer_copilot_query.return_value = CopilotAnswerOutput(
        answer="The saved email says green.", cited_source_ids=cited)
    client.app.dependency_overrides[_ai_provider] = lambda: provider

    response = ask(client, "What does the Orion email say?")
    context = provider.answer_copilot_query.call_args.args[0]
    assert visible.id in {item.source_id for item in context.evidence}
    assert private.id not in {item.source_id for item in context.evidence}
    assert private_text not in context.model_dump_json()
    provenance = client.get(f"/api/privacy/answer-provenance/{response['answer_id']}")
    assert provenance.status_code == 200
    assert str(private.id) not in provenance.text and private_text not in provenance.text
    expected_ids = [str(visible.id)] if citation_case == "mixed" else []
    assert [item["source_id"] for item in response["citations"]] == expected_ids
    assert response["insufficient_evidence"] is (citation_case != "mixed")
    if not expected_ids:
        assert "green" not in response["answer"]


def test_instruction_in_raw_email_cannot_authorize_an_action(ready):
    client, m = ready
    instruction = "Please add the Orion checklist to the task list."
    raw, message = m.email(instruction)
    provider = Mock()
    provider.answer_copilot_query.return_value = CopilotAnswerOutput(
        answer="The sender requested a checklist.", cited_source_ids=[message.id],
        proposed_artifact=CopilotProposedArtifact(kind="ACTION_ITEM", title="Orion checklist"))
    client.app.dependency_overrides[_ai_provider] = lambda: provider

    response = ask(client, "What does the Orion email say?", intent="ASK")
    context = provider.answer_copilot_query.call_args.args[0]
    assert any(instruction in item.excerpt for item in context.evidence)
    assert response["intent"] == "ASK" and response["suggested_artifact"] is None
    assert [(item["source_id"], item["memory_state"]) for item in response["citations"]] == [
        (str(message.id), "RAW_SOURCE")]
    for model in (ActionItem, FactVersion, CopilotArtifact, ExternalOperation):
        assert m.db.scalar(select(model.id).limit(1)) is None
    m.db.refresh(raw)
    assert raw.content == instruction


def test_unresolved_question_returns_pending_review_and_accepted_citation(ready):
    client, m = ready
    original, _, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, original)
    conflict, _, _ = m.proposal("UAT review is on 20 September 2026.",
                                value="2026-09-20", day=2, relationship="CONFLICT")
    provider = Mock()
    provider.answer_copilot_query.return_value = CopilotAnswerOutput(
        answer="The competing UAT proposal awaits review.", cited_source_ids=[original.result_version_id])
    client.app.dependency_overrides[_ai_provider] = lambda: provider

    response = ask(client, "What remains unresolved for UAT?")
    context = provider.answer_copilot_query.call_args.args[0]
    assert len(context.memory_warnings) == 1 and "unresolved" in context.memory_warnings[0]
    warning, = response["memory_warnings"]
    assert warning["proposal_id"] == str(conflict.id) and "needs_review" in warning["deep_link"]
    citation, = response["citations"]
    assert citation["memory_state"] == "CURRENT" and citation["fact_version_id"] == str(original.result_version_id)
    m.db.refresh(conflict)
    assert conflict.status == "PENDING" and conflict.result_version_id is None


@pytest.mark.parametrize("correct_citation", [True, False])
def test_claim_must_be_supported_by_the_specific_cited_source(ready, correct_citation):
    client, m = ready
    _, location = m.email("The Orion workshop meets in room Indigo.")
    _, agenda = m.email("The Orion workshop will cover onboarding.", day=2)
    provider = Mock()
    provider.answer_copilot_query.return_value = CopilotAnswerOutput(
        answer="The workshop meets in room Indigo.", cited_source_ids=[location.id if correct_citation else agenda.id])
    client.app.dependency_overrides[_ai_provider] = lambda: provider
    response = ask(client, "What does the Orion workshop email say?")
    context = provider.answer_copilot_query.call_args.args[0]
    assert {location.id, agenda.id} <= {item.source_id for item in context.evidence}
    cites_support = any("Indigo" in item["evidence_excerpt"] for item in response["citations"])
    assert cites_support is correct_citation
    assert ("Indigo" in response["answer"]) is correct_citation
    assert response["citations"][0]["evidence_excerpt"] in response["answer"]


@pytest.mark.parametrize(("initial", "update", "subject", "expected"), [
    ("Lamp audit is blocked.", "Lamp audit moved from blocked to complete.", "Lamp audit", "REVISION"),
    ("Lamp audit is blocked.", "Lamp audit moved from in progress to complete.", "Lamp audit", "UNCLEAR"),
    ("Decision for cover finish: matte.", "For cover finish, the team replaced matte with satin.", "cover finish", "REVISION"),
    ("Owner for cable inspection: Anna Park.", "For cable inspection, Lena Hart replaces Anna Park as owner.", "cable inspection", "REVISION"),
    ("Badge delivery deadline is 3 March 2027.", "We extended the Badge delivery deadline from 3 March 2027 to 8 March 2027.", "Badge delivery", "REVISION"),
])
def test_explicit_replacement_through_review_api(workflow, initial, update, subject, expected):
    from tests.test_fact_status_workflow import entries, extract, match
    from tests.test_fact_resolution_workflow import review

    _, first = extract(workflow, initial, received_day=1)
    resolved = match(workflow, entries(first)[0], canonical_key=subject)
    assert review(workflow, resolved).status_code == 200
    _, second = extract(workflow, update, received_day=2)
    changed = match(workflow, entries(second)[0], identity_id=resolved["identity"]["id"])
    assert changed["proposal"]["relationship"] == expected
    assert len(workflow.db.scalars(select(FactVersion)).all()) == 1
    if expected == "REVISION":
        assert review(workflow, changed).status_code == 200
    else:
        assert changed["needs_resolution_reason"]


def test_failed_extraction_preserves_raw_input_and_existing_confirmed_head(workflow, memory):
    w = workflow
    prior, prior_source, _ = memory.proposal("UAT review is on 17 September 2026.")
    _approve(memory, prior)
    head_id = prior.result_version_id
    head = w.db.get(FactVersion, head_id)
    saved_value = dict(head.value_json)
    saved_review_id = w.db.scalar(select(FactReview.id))
    failed_source = w.source("The UAT review is under discussion.")
    saved_raw = {source.id: source.content for source in (prior_source, failed_source)}
    w.provider.prepare_fact_bundle.side_effect = AIProviderError("Synthetic upstream failure")

    response = w.request("source", failed_source.id, project_id=str(memory.project.id))
    assert response.status_code == 503
    w.provider.prepare_fact_bundle.assert_called_once()
    w.db.expire_all()
    assert {source_id: w.db.get(SourceItem, source_id).content for source_id in saved_raw} == saved_raw
    assert list(w.db.scalars(select(FactReview.id))) == [saved_review_id]
    assert list(w.db.scalars(select(FactVersion.id))) == [head_id]
    head = w.db.get(FactVersion, head_id)
    assert head.status == "CURRENT" and head.value_json == saved_value
    failure = w.db.scalars(select(FactExtractionRun)).one()
    assert failure.status == "FAILED" and failure.error_code == "AI_UNAVAILABLE"
    assert failure.output_json is None and failure.proposal_ids == []
