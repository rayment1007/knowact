"""Brief generation/read uses versioned memory without mutating saved output."""
from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.config import Settings
from app.core.models import ActionItem, Brief, ClassificationResult, KnowledgeItem, User
from app.core.services.ai_provider import DailyBriefOutput
from app.core.services.brief_service import BriefService
from tests.test_fact_memory_service import memory, _baseline, _approve


def service(m, owner_id=None):
    return BriefService(m.db, owner_id=owner_id or m.user.id,
        settings=Settings(_env_file=None, mode="DEVELOPMENT", fact_memory_enabled=True))


def test_daily_brief_uses_current_version_and_deterministic_unresolved_warning(memory):
    m = memory
    first = _baseline(m)
    proposal, _, _ = m.proposal(
        "The UAT review was rescheduled from 17 September 2026 to 18 September 2026.",
        value="2026-09-18", day=2, relationship="REVISION")
    _approve(m, proposal)
    pending, _, _ = m.proposal("The UAT review is on 20 September 2026.",
        value="2026-09-20", day=3, relationship="CONFLICT")
    m.service.review(pending.id, **m.request(pending, decision="KEEP_UNRESOLVED"))
    seen = []

    def generator(context):
        seen.append(context)
        return DailyBriefOutput(headline="Today")  # Deliberately omits a warning.

    brief = service(m).daily_brief(m.user.organization_id, m.user.id, generator)
    context = seen[0]
    assert len(context.confirmed_knowledge) == 1
    fact = context.confirmed_knowledge[0]
    assert fact.id == proposal.result_version_id and fact.id != first.id
    assert "2026-09-18" in fact.summary and "2026-09-20" not in fact.summary
    assert fact.knowledge_type == "CURRENT_FACT"
    assert brief.content["risks"] and brief.content["memory_warnings"]
    assert brief.content["risks"][-1]["state"] == "UNRESOLVED"
    record = brief.content["memory_context"]
    assert record["fact_citations"][0]["version_id"] == str(proposal.result_version_id)
    assert record["fact_citations"][0]["source_fingerprint"]
    assert len(record["context_hash"]) == 64
    assert "source_excerpt" not in str(record["fact_manifest"])


def test_saved_brief_becomes_stale_after_replacement_without_regeneration(memory):
    m = memory
    first = _baseline(m)
    briefs = service(m)
    brief = briefs.daily_brief(m.user.organization_id, m.user.id)
    original = deepcopy(brief.content)
    assert briefs.saved_brief(m.user.organization_id, brief.id)["content"]["context_state"]["stale"] is False
    proposal, _, _ = m.proposal(
        "The UAT review was rescheduled from 17 September 2026 to 18 September 2026.",
        value="2026-09-18", day=2, relationship="REVISION")
    _approve(m, proposal)
    view = briefs.saved_brief(m.user.organization_id, brief.id)
    assert view["content"]["context_state"]["stale"] is True
    assert view["content"]["memory_context"]["fact_citations"][0]["version_id"] == str(first.id)
    assert brief.content == original  # Reading does not rewrite historical content.


def test_brief_context_and_saved_read_are_personal_within_same_organization(memory):
    m = memory
    _baseline(m)
    brief = service(m).daily_brief(m.user.organization_id, m.user.id)
    other = User(organization_id=m.user.organization_id, email="brief-other@example.test",
        full_name="Other owner", password_hash="not-used", role="ADMIN")
    m.db.add(other)
    m.db.flush()
    others = service(m, other.id)
    other_brief = others.daily_brief(m.user.organization_id, other.id)
    assert other_brief.content["memory_context"]["fact_citations"] == []
    assert not other_brief.content["priorities"]
    with pytest.raises(HTTPException) as error:
        others.saved_brief(m.user.organization_id, brief.id)
    assert error.value.status_code == 404


def test_sensitive_source_is_not_sent_to_brief_provider_after_approval(memory):
    m = memory
    proposal, source, _ = m.proposal("The UAT review is on 17 September 2026.")
    _approve(m, proposal)
    m.db.add(ClassificationResult(source_item_id=source.id, relevance="WORK_RELATED",
        business_category="PROJECT", sensitivity="HIGHLY_SENSITIVE", confidence=.99, status="CONFIRMED"))
    m.db.flush()
    seen = []

    def generator(context):
        seen.append(context)
        return DailyBriefOutput(headline="Today")

    brief = service(m).daily_brief(m.user.organization_id, m.user.id, generator)
    assert seen[0].confirmed_knowledge == []
    assert brief.content["memory_context"]["fact_citations"] == []


def test_brief_entity_scope_does_not_include_other_project_facts(memory):
    from app.core.models import BusinessEntity
    m = memory
    _baseline(m)
    other_project = BusinessEntity(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
        name="Other project", entity_type="PROJECT")
    m.db.add(other_project)
    m.db.flush()
    brief = service(m).entity_brief(m.user.organization_id, other_project.id, m.user.id)
    assert brief.content["memory_context"]["fact_citations"] == []
    assert brief.content["recent_knowledge"] == []


def test_old_brief_without_manifest_has_unknown_staleness(memory):
    m = memory
    old = Brief(organization_id=m.user.organization_id, generated_for=m.user.id,
        scope="DAILY", content={"headline": "An earlier brief"})
    m.db.add(old)
    m.db.flush()
    assert service(m).saved_brief(m.user.organization_id, old.id)["content"]["context_state"]["stale"] is None
    assert old.content == {"headline": "An earlier brief"}


def test_brief_bounds_legacy_inputs_and_keeps_background_separate_from_current_facts(memory):
    m = memory
    _baseline(m)
    for index in range(30):
        m.db.add(KnowledgeItem(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
            summary=f"Background {index}: " + "x" * 3000, key_points=["z" * 800] * 12,
            evidence_text="e" * 3000, knowledge_type="FACT", status="CONFIRMED"))
        m.db.add(ActionItem(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
            title=f"Task {index}: " + "t" * 800, status="OPEN"))
    m.db.flush()
    seen = []

    def generator(context):
        seen.append(context)
        return DailyBriefOutput(headline="Today")

    service(m).daily_brief(m.user.organization_id, m.user.id, generator)
    context = seen[0]
    assert context.confirmed_knowledge[0].knowledge_type == "CURRENT_FACT"
    background = [item for item in context.confirmed_knowledge if item.knowledge_type == "GENERAL_CONTEXT"]
    assert len(background) == 25 and len(context.open_actions) == 25
    assert all(item.summary.startswith("Saved general context:") and len(item.summary) < 1650 for item in background)
    assert all(len(item.evidence_text) <= 1200 and len(item.key_points) <= 8 for item in background)
    assert all(len(point) <= 300 for item in background for point in item.key_points)
    assert all(len(item.title) <= 300 for item in context.open_actions)


def test_legacy_source_context_respects_current_sensitivity_classification(memory):
    m = memory
    source, _ = m.email("Private context must not enter the brief.")
    m.db.add(KnowledgeItem(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
        source_item_id=source.id, summary="Private source summary", key_points=[],
        evidence_text="Private passage", knowledge_type="CONTEXT", status="CONFIRMED"))
    m.db.add(ClassificationResult(source_item_id=source.id, relevance="WORK_RELATED",
        business_category="PROJECT", sensitivity="HIGHLY_SENSITIVE", confidence=.99, status="CONFIRMED"))
    m.db.flush()
    seen = []

    def generator(context):
        seen.append(context)
        return DailyBriefOutput(headline="Today")

    service(m).daily_brief(m.user.organization_id, m.user.id, generator)
    assert seen[0].confirmed_knowledge == []
