"""M1 consumer integration via authenticated HTTP, with fake providers only."""
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from app.config import Settings, get_settings
from app.core.models import ActionItem, BusinessEntity, KnowledgeItem
from app.core.services.ai_provider import CopilotAnswerOutput
from app.modules.cwi.models import CopilotAnswerLog
from app.modules.cwi.routers.copilot import _ai_provider
from tests.test_cwi_copilot_routes import cwi_client, _login
from tests.test_fact_memory_service import memory, _approve


@pytest.fixture
def ready(cwi_client, memory, seeded_user):
    settings = Settings(ai_provider="mock", embedding_provider="mock", embedding_dimension=64,
        mode="DEVELOPMENT", fact_memory_enabled=True)
    cwi_client.app.dependency_overrides[get_settings] = lambda: settings
    _login(cwi_client, seeded_user)
    return cwi_client, memory


def baseline(m):
    first, _, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, first)
    change, _, _ = m.proposal("UAT review was rescheduled from 17 September 2026 to 18 September 2026.",
        value="2026-09-18", day=2, relationship="REVISION")
    _approve(m, change)
    return first, change


def ask(client, question, **kwargs):
    response = client.post("/api/copilot/ask", json={"question": question, **kwargs})
    assert response.status_code == 200, response.text
    return response.json()


def test_current_history_unresolved_and_provenance_are_exact(ready):
    client, m = ready
    first, change = baseline(m)
    pending, _, _ = m.proposal("UAT review is on 20 September 2026.", value="2026-09-20", day=3, relationship="CONFLICT")
    provider = Mock()
    provider.answer_copilot_query.side_effect = AssertionError("Exact M1 date replies must use accepted values")
    client.app.dependency_overrides[_ai_provider] = lambda: provider
    current = ask(client, "What is the current UAT date?")
    assert "2026-09-18" in current["answer"] and "2026-09-17" not in current["answer"]
    assert "2026-09-20" not in current["answer"] and current["memory_warnings"]
    citation = current["citations"][0]
    assert citation["memory_state"] == "CURRENT" and citation["fact_version_id"] == str(change.result_version_id)
    assert citation["evidence_id"] and citation["source_snapshot_id"] and citation["source_fingerprint"]
    assert "fact=version:" in citation["deep_link"]
    history = ask(client, "What was the original UAT date?")
    assert "2026-09-17 (superseded)" in history["answer"]
    assert {x["memory_state"] for x in history["citations"]} == {"CURRENT", "SUPERSEDED"}
    provenance = client.get(f"/api/privacy/answer-provenance/{current['answer_id']}")
    assert provenance.status_code == 200, provenance.text
    context = provenance.json()["memory_context"]
    assert provenance.json()["citations"][0]["memory_state"] == "CURRENT"
    assert context["warnings"][0]["proposal_id"] == str(pending.id)
    assert context["manifest"]["entries"][0]["version_id"] == str(change.result_version_id)


def test_source_and_received_date_questions_do_not_return_meeting_date(ready):
    client, m = ready
    baseline(m)
    provider = Mock()
    contexts = []
    def answer(context):
        contexts.append(context)
        source = next(e for e in context.evidence if e.source_type == "EMAIL")
        return CopilotAnswerOutput(answer="The saved email was received at its recorded timestamp.", cited_source_ids=[source.source_id])
    provider.answer_copilot_query.side_effect = answer
    client.app.dependency_overrides[_ai_provider] = lambda: provider
    result = ask(client, "What date was the email about UAT received?")
    assert contexts and contexts[-1].memory_mode == "source"
    assert result["citations"][0]["memory_state"] == "RAW_SOURCE"
    assert "Current confirmed project facts" not in result["answer"]
    assert "not an accepted current project fact" in result["answer"]


def test_older_relevant_email_beats_new_unrelated_mail_and_remains_unconfirmed(ready):
    client, m = ready
    _, relevant = m.email("Orion review date is 17 September 2026.")
    relevant.subject = "Orion review"
    for day in range(2, 12):
        _, unrelated = m.email("A different newsletter.", day=day)
        unrelated.subject = f"Newsletter {day}"
    m.db.flush()
    provider = Mock()
    def answer(context):
        assert any(e.source_id == relevant.id for e in context.evidence)
        assert all(e.source_type != "FACT_VERSION" for e in context.evidence)
        return CopilotAnswerOutput(answer="The source says 17 September 2026.", cited_source_ids=[relevant.id])
    provider.answer_copilot_query.side_effect = answer
    client.app.dependency_overrides[_ai_provider] = lambda: provider
    response = ask(client, "What does the Orion email say?")
    assert response["citations"][0]["source_id"] == str(relevant.id)
    assert response["citations"][0]["memory_state"] == "RAW_SOURCE"


def test_selected_project_does_not_include_other_project_legacy_context(ready):
    client, m = ready
    other = BusinessEntity(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
        name="Other project", entity_type="PROJECT")
    m.db.add(other); m.db.flush()
    m.db.add(KnowledgeItem(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
        business_entity_id=other.id, summary="UAT private other project", evidence_text="UAT other", knowledge_type="CONTEXT", status="CONFIRMED"))
    m.db.add(ActionItem(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
        business_entity_id=other.id, title="UAT other task", status="OPEN"))
    m.email("UAT unrelated unassigned email.")
    m.db.flush()
    response = ask(client, "Explain UAT", business_entity_id=str(m.project.id))
    assert response["insufficient_evidence"] and response["citations"] == []


def test_saved_artifact_cannot_be_forged_and_replacement_requires_fresh_review(ready):
    client, m = ready
    baseline(m)
    prepared = ask(client, "Create a task for UAT", intent="ACT")
    artifact = prepared["suggested_artifact"]
    assert artifact and artifact["artifact_id"]
    body = {"artifact_id": artifact["artifact_id"], "expected_revision": artifact["revision"]}
    assert client.post("/api/copilot/confirm", json={**body, "title": "Forged"}).status_code == 422
    replacement, _, _ = m.proposal("UAT review was rescheduled from 18 September 2026 to 19 September 2026.",
        value="2026-09-19", day=3, relationship="REVISION")
    _approve(m, replacement)
    refused = client.post("/api/copilot/confirm", json=body)
    assert refused.status_code == 409 and "changed" in refused.text
    assert not m.db.query(ActionItem).count()


def test_daily_attention_includes_true_unresolved_review_links(ready):
    client, m = ready
    baseline(m)
    m.proposal("UAT review is on 20 September 2026.", value="2026-09-20", day=3, relationship="CONFLICT")
    response = ask(client, "What needs my attention today?")
    assert response["memory_warnings"] and "memory=needs_review" in response["memory_warnings"][0]["deep_link"]
    log = m.db.get(CopilotAnswerLog, UUID(response["answer_id"]))
    assert log.memory_context_json["warnings"] == response["memory_warnings"]
