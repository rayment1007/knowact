"""A confirmation applies exactly the server-stored suggestion, once."""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.models import ActionItem, AuditLog, User
from app.core.services.audit_service import AuditService
from app.core.services.memory_retrieval import MemoryRetrieval
from app.modules.cwi.models import CopilotArtifact
from app.modules.cwi.services.copilot_artifact_service import CopilotArtifactService
from tests.test_fact_memory_service import memory


def payload(**changes):
    return {"kind": "ACTION_ITEM", "title": "Prepare UAT checklist", "body": "Review the confirmed UAT date.",
        "details": {"due_date": "2026-09-16"}, **changes}


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_artifact_stores_a_copy_and_does_not_apply_suggestion(db_session, seeded_user):
    user = seeded_user["user"]
    data = payload()
    row = CopilotArtifactService(db_session).create(user.organization_id, user.id, data, {})
    data["title"] = "Client-side change"
    data["details"]["due_date"] = "2030-01-01"
    assert row.payload_json["title"] == "Prepare UAT checklist"
    assert row.payload_json["details"]["due_date"] == "2026-09-16"
    assert row.revision == 1 and row.status == "SUGGESTED"
    assert count(db_session, ActionItem) == count(db_session, AuditLog) == 0


def test_confirmation_uses_saved_fields_and_retry_returns_one_action_and_audit(db_session, seeded_user):
    user = seeded_user["user"]
    service = CopilotArtifactService(db_session)
    row = service.create(user.organization_id, user.id, payload(), {})
    first = service.confirm(user.organization_id, user.id, row.id, row.revision)
    second = service.confirm(user.organization_id, user.id, row.id, row.revision)
    assert first.id == second.id == row.result_id
    assert row.status == "CONFIRMED" and first.ai_generated
    assert first.title == "Prepare UAT checklist" and first.owner_id == user.id
    assert first.due_date.isoformat() == "2026-09-16"
    assert count(db_session, ActionItem) == count(db_session, AuditLog) == 1
    audit = db_session.scalar(select(AuditLog))
    assert audit.detail["copilot_artifact_id"] == str(row.id)
    assert audit.detail["ai_generated"] is True


def test_other_owner_and_stale_revision_cannot_confirm(db_session, seeded_user):
    user = seeded_user["user"]
    other = User(organization_id=user.organization_id, email=f"{uuid4().hex}@example.test",
        full_name="Other", password_hash="synthetic", role="MEMBER")
    db_session.add(other); db_session.flush()
    service = CopilotArtifactService(db_session)
    row = service.create(user.organization_id, user.id, payload(), {})
    for actor, artifact, revision, code in ((other.id, row.id, 1, 404),
        (user.id, uuid4(), 1, 404), (user.id, row.id, 2, 409)):
        with pytest.raises(HTTPException) as error:
            service.confirm(user.organization_id, actor, artifact, revision)
        assert error.value.status_code == code
    assert count(db_session, ActionItem) == 0


def test_missing_project_and_unsupported_kind_leave_suggestion_unapplied(db_session, seeded_user):
    user = seeded_user["user"]
    service = CopilotArtifactService(db_session)
    for data, code in ((payload(business_entity_id=str(uuid4())), 404),
        (payload(kind="CALENDAR_EVENT"), 422), (payload(details={"due_date": "not-a-date"}), 422)):
        row = service.create(user.organization_id, user.id, data, {})
        with pytest.raises(HTTPException) as error:
            service.confirm(user.organization_id, user.id, row.id, 1)
        assert error.value.status_code == code and row.status == "SUGGESTED"
    assert count(db_session, ActionItem) == count(db_session, AuditLog) == 0


def test_deleted_result_is_not_recreated_on_retry(db_session, seeded_user):
    user = seeded_user["user"]
    service = CopilotArtifactService(db_session)
    row = service.create(user.organization_id, user.id, payload(), {})
    action = service.confirm(user.organization_id, user.id, row.id, 1)
    db_session.delete(action); db_session.flush()
    with pytest.raises(HTTPException, match="removed") as error:
        service.confirm(user.organization_id, user.id, row.id, 1)
    assert error.value.status_code == 409 and count(db_session, ActionItem) == 0
    assert count(db_session, AuditLog) == 1


def test_audit_failure_rolls_back_action_and_confirmation(db_session, seeded_user):
    class FailingAudit(AuditService):
        def record(self, **fields):
            raise RuntimeError("Synthetic audit failure")
    user = seeded_user["user"]
    service = CopilotArtifactService(db_session, FailingAudit(db_session))
    row = service.create(user.organization_id, user.id, payload(), {})
    with pytest.raises(RuntimeError, match="Synthetic audit"):
        service.confirm(user.organization_id, user.id, row.id, 1)
    db_session.refresh(row)
    assert row.status == "SUGGESTED" and row.result_id is None
    assert count(db_session, ActionItem) == count(db_session, AuditLog) == 0


def test_replaced_accepted_fact_blocks_an_old_artifact(memory):
    m = memory
    first, _, _ = m.proposal("The UAT review is on 17 September 2026.")
    m.service.review(first.id, **m.request(first))
    context = MemoryRetrieval(m.db, m.user.organization_id, m.user.id).retrieve("UAT", m.project.id)
    assert context.items
    service = CopilotArtifactService(m.db)
    row = service.create(m.user.organization_id, m.user.id, payload(), context.manifest)
    replacement, _, _ = m.proposal("The UAT review was rescheduled from 17 September 2026 to 18 September 2026.",
        value="2026-09-18", day=2, relationship="REVISION")
    m.service.review(replacement.id, **m.request(replacement))
    with pytest.raises(HTTPException) as error:
        service.confirm(m.user.organization_id, m.user.id, row.id, 1)
    assert error.value.status_code == 409
    assert row.status == "SUGGESTED" and count(m.db, ActionItem) == 0


def test_successful_fact_bound_action_records_exact_dependency_manifest(memory):
    m = memory
    first, _, _ = m.proposal("The UAT review is on 17 September 2026.")
    m.service.review(first.id, **m.request(first))
    context = MemoryRetrieval(m.db, m.user.organization_id, m.user.id).retrieve("UAT", m.project.id)
    service = CopilotArtifactService(m.db)
    row = service.create(m.user.organization_id, m.user.id, payload(), context.manifest)
    action = service.confirm(m.user.organization_id, m.user.id, row.id, 1)
    audit = m.db.scalar(select(AuditLog).where(AuditLog.target_id == action.id))
    assert audit.detail["fact_manifest"] == context.manifest
    assert row.payload_json["title"] == action.title
