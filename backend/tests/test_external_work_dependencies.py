"""Provider-bound commands must confirm the exact current review."""
from datetime import date

from fastapi import HTTPException
import pytest

from app.config import Settings
from app.core.models import ActionItem, ActionStatus
from app.core.services.ai_provider import MockAIProvider
from app.core.services.work_dependencies import WorkDependencies
from app.modules.cwi.models import IntegrationConnection
from app.modules.cwi.schemas import CalendarAddRequest, CalendarUpdateRequest, EmailDraftEdit, EmailDraftRequest
from app.modules.cwi.services.calendar_client import FakeCalendarClient
from app.modules.cwi.services.calendar_service import CalendarService, calendar_link_view
from app.modules.cwi.services.email_draft_service import EmailDraftService
from app.modules.cwi.services.gmail_client import FakeGmailClient
from app.modules.cwi.services.google_oauth import CALENDAR_EVENTS_SCOPE, GMAIL_COMPOSE_SCOPE
from tests.test_fact_memory_service import _approve, _baseline, memory


@pytest.fixture
def enabled():
    return Settings(mode="DEVELOPMENT", fact_memory_enabled=True, ai_provider="mock")


def refused(call):
    with pytest.raises(HTTPException) as error:
        call()
    assert error.value.status_code == 409, error.value.detail


def revise(m):
    proposal, _, _ = m.proposal("UAT review was rescheduled from 17 September 2026 to 18 September 2026.",
                                value="2026-09-18", day=2, relationship="REVISION")
    return _approve(m, proposal).result_version_id


def test_draft_requires_current_content_and_versions_before_any_gmail_write(memory, enabled):
    m = memory
    org, user = m.user.organization_id, m.user.id
    first = _baseline(m)
    m.connection.granted_scopes_json = [GMAIL_COMPOSE_SCOPE]
    gmail = FakeGmailClient()
    service = EmailDraftService(m.db, MockAIProvider(), gmail, settings=enabled)
    req = EmailDraftRequest(connection_id=m.connection.id, business_entity_id=m.project.id,
                           purpose="Confirm the UAT date", to_recipients=["coordinator@example.test"])
    draft = service.request_draft(org, user, req)
    initial = service.view(draft)
    assert initial.dependency_stale is False and initial.review_token
    assert any(f.source_id == first.id and f.source_type == "FACT_VERSION" for f in initial.referenced_facts)
    edited = service.edit_draft(org, user, draft.id, EmailDraftEdit(subject="Reviewed UAT date",
                                expected_review_token=initial.review_token))
    refused(lambda: service.approve_draft(org, user, draft.id, expected_review_token=initial.review_token))
    token = service.view(edited).review_token
    refused(lambda: service.approve_draft(org, user, draft.id))
    service.approve_draft(org, user, draft.id, expected_review_token=token)
    second_id = revise(m)
    assert service.view(draft).dependency_stale is True
    refused(lambda: service.create_gmail_draft(org, user, draft.id, expected_review_token=token))
    refused(lambda: service.send_draft(org, user, draft.id, confirm=True, expected_review_token=token))
    refused(lambda: service.edit_draft(org, user, draft.id, EmailDraftEdit(subject="Update",
                                                                          expected_review_token=token)))
    assert (gmail.create_draft_calls, gmail.update_draft_calls, gmail.send_calls) == (0, 0, 0)
    fresh = service.regenerate(org, user, draft.id)
    assert fresh.id != draft.id and fresh.status.value == "AI_SUGGESTED"
    assert draft.status.value == "USER_APPROVED" and draft.subject == "Reviewed UAT date"
    assert any(f.source_id == second_id for f in service.view(fresh).referenced_facts)
    assert not service.view(fresh).dependency_stale and not fresh.gmail_draft_id
    assert (gmail.create_draft_calls, gmail.update_draft_calls, gmail.send_calls) == (0, 0, 0)


def test_calendar_preview_ties_action_target_event_and_retry_to_review(memory, enabled):
    m = memory
    org, user = m.user.organization_id, m.user.id
    first = _baseline(m)
    connection = IntegrationConnection(organization_id=org, user_id=user, provider="GOOGLE",
        service="GOOGLE_CALENDAR", status="CONNECTED", account_email=m.user.email,
        external_account_id="synthetic", granted_scopes_json=[CALENDAR_EVENTS_SCOPE],
        access_token_encrypted=b"offline")
    work = WorkDependencies(m.db, org, user)
    action = ActionItem(organization_id=org, workspace_owner_id=user, title="Review UAT",
        status=ActionStatus.OPEN, due_date=date(2026, 9, 17),
        dependency_manifest=work.capture(version_ids=[first.id], project_id=m.project.id))
    m.db.add_all([connection, action])
    m.db.flush()
    google = FakeCalendarClient()
    service = CalendarService(m.db, google, settings=enabled)
    args = (org, user, action.id)
    req = CalendarAddRequest(connection_id=connection.id, google_calendar_id="primary", all_day=True)
    preview = service.preview_add(*args, req)
    assert preview.event.all_day_date == "2026-09-17" and preview.review_token
    assert google.create_calls == 0
    refused(lambda: service.add_action_to_calendar(*args, req))
    confirm = req.model_copy(update={"expected_review_token":preview.review_token})
    refused(lambda: service.add_action_to_calendar(*args, confirm.model_copy(update={"summary":"Changed"})))
    refused(lambda: service.add_action_to_calendar(*args, confirm.model_copy(update={"google_calendar_id":"other"})))
    assert google.create_calls == 0
    link = service.add_action_to_calendar(*args, confirm)
    assert google.create_calls == 1 and not calendar_link_view(m.db, link).dependency_stale
    update_args = org, user, link.id
    edit = CalendarUpdateRequest(all_day=True)
    update = service.preview_update(*update_args, edit)
    first_link_token = calendar_link_view(m.db, link).review_token
    second_id = revise(m)
    assert calendar_link_view(m.db, link).dependency_stale is True
    refused(lambda: service.preview_update(*update_args, edit))
    refused(lambda: service.update_event(*update_args, edit.model_copy(update={"expected_review_token":update.review_token})))
    refused(lambda: service.cancel_event(*update_args, expected_review_token=first_link_token))
    assert (google.create_calls, google.update_calls, google.delete_calls) == (1, 0, 0)
    # Model the state created by explicit Action re-review. The old preview
    # also fails after the Action adopts its successor version.
    action.dependency_manifest = work.capture(version_ids=[second_id], project_id=m.project.id)
    action.due_date = date(2026, 9, 18)
    m.db.flush()
    refused(lambda: service.update_event(*update_args, edit.model_copy(update={"expected_review_token":update.review_token})))
    current = service.preview_update(*update_args, edit)
    assert current.event.all_day_date == "2026-09-18" and google.update_calls == 0
    link = service.update_event(*update_args, edit.model_copy(update={"expected_review_token":current.review_token}))
    assert google.update_calls == 1 and not calendar_link_view(m.db, link).dependency_stale
    refused(lambda: service.update_event(*update_args, edit.model_copy(update={"expected_review_token":current.review_token})))
    assert google.update_calls == 1


def test_failed_calendar_create_cannot_retry_after_action_changes(memory, enabled):
    m = memory
    org, user = m.user.organization_id, m.user.id
    connection = IntegrationConnection(organization_id=org, user_id=user, provider="GOOGLE",
        service="GOOGLE_CALENDAR", status="CONNECTED", account_email=m.user.email,
        external_account_id="synthetic", granted_scopes_json=[CALENDAR_EVENTS_SCOPE],
        access_token_encrypted=b"offline")
    action = ActionItem(organization_id=org, workspace_owner_id=user, title="One", status=ActionStatus.OPEN)
    m.db.add_all([connection, action])
    m.db.flush()
    google = FakeCalendarClient()
    service = CalendarService(m.db, google, settings=enabled)
    args = org, user, action.id
    req = CalendarAddRequest(connection_id=connection.id, google_calendar_id="primary", all_day=True,
                             all_day_date=date(2026, 9, 17))
    preview = service.preview_add(*args, req)
    google.fail_next_create = True
    link = service.add_action_to_calendar(*args, req.model_copy(update={"expected_review_token":preview.review_token}))
    assert link.sync_status.value == "FAILED"
    reviewed = calendar_link_view(m.db, link).review_token
    action.title = "Two"
    m.db.flush()
    refused(lambda: service.retry(org, user, link.id, expected_review_token=reviewed))
    assert google.create_calls == 0
