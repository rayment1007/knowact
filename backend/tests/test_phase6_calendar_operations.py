"""Provider reads reconcile a durable Calendar approval after an interrupted request."""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.database import Base
from app.modules.cwi.models import CalendarEventLink, ExternalOperation
from app.modules.cwi.schemas import CalendarAddRequest, CalendarUpdateRequest
from app.modules.cwi.services.calendar_client import CalendarClientError, FakeCalendarClient
from app.modules.cwi.services.calendar_service import CalendarService
from tests.conftest import _strip_postgres_server_defaults
from tests.test_pbt_calendar_idempotency import _seed_confirmed_action


@pytest.fixture
def calendar_workspace(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'operations.sqlite'}")
    _strip_postgres_server_defaults()
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        conn, action = _seed_confirmed_action(db)
        args = (conn.organization_id, conn.user_id, action.id)
        request = CalendarAddRequest(connection_id=conn.id, google_calendar_id="primary",
                                     all_day=True, all_day_date="2026-11-30")
        db.commit()
    try:
        yield engine, args, request, FakeCalendarClient()
    finally:
        engine.dispose()


def add(service, args, request):
    preview = service.preview_add(*args, request)
    return service.add_action_to_calendar(*args, request.model_copy(update={"expected_review_token": preview.review_token}))


@pytest.mark.parametrize("failure", ["commit", "lost_response"])
@pytest.mark.parametrize("operation", ["CREATE", "UPDATE", "DELETE"])
def test_approved_calendar_operation_recovers_by_read_only(calendar_workspace, monkeypatch, operation, failure):
    engine, args, request, provider = calendar_workspace
    actor = args[:2]
    update = CalendarUpdateRequest(summary="Reviewed time change")
    with Session(engine) as db:
        service = CalendarService(db, provider)
        if operation == "CREATE":
            preview = service.preview_add(*args, request)
        else:
            link = add(service, args, request)
            db.commit()
            link_id = link.id
            preview = (service.preview_update(*actor, link_id, update) if operation == "UPDATE"
                       else service.preview_delete(*actor, link_id))
            assert preview.before.all_day and preview.before.all_day_end == "2026-12-01"
        reviewed_key = preview.review_token
        event_id = preview.google_event_id

    method = {"CREATE": "create_event", "UPDATE": "update_event", "DELETE": "delete_event"}[operation]
    real_write = getattr(provider, method)
    writes = []
    def deliver(**kwargs):
        writes.append(kwargs)
        result = real_write(**kwargs)
        if failure == "lost_response":
            raise CalendarClientError("Response lost", code="OUTCOME_UNKNOWN", uncertain=True)
        return result
    monkeypatch.setattr(provider, method, deliver)

    with Session(engine) as db:
        service = CalendarService(db, provider)
        if operation == "CREATE":
            link = service.add_action_to_calendar(*args, request.model_copy(update={"expected_review_token": reviewed_key}))
        elif operation == "UPDATE":
            link = service.update_event(*actor, link_id, update.model_copy(update={"expected_review_token": reviewed_key}))
        else:
            link = service.cancel_event(*actor, link_id, expected_review_token=reviewed_key)
        link_id = link.id
        if failure == "commit":
            @event.listens_for(db, "before_commit", once=True)
            def interrupt(_):
                raise RuntimeError("Commit failed after Google accepted the request")
            with pytest.raises(RuntimeError):
                db.commit()
            db.rollback()
        else:
            db.commit()

    with Session(engine) as db:
        service = CalendarService(db, provider)
        row = db.scalar(select(ExternalOperation).where(ExternalOperation.operation == operation))
        assert row.status == ("DISPATCHED" if failure == "commit" else "UNCERTAIN")
        assert row.reviewed_payload["event_id"] == event_id and row.user_id == actor[1]
        assert row.request_key == reviewed_key and row.approved_at
        with pytest.raises(HTTPException) as foreign:
            service.retry(actor[0], uuid4(), link_id)
        assert foreign.value.status_code == 404
        recovered = service.retry(*actor, link_id)
        assert recovered.sync_status.value == ("CANCELLED" if operation == "DELETE" else "SYNCED")
        assert row.status == "SUCCEEDED" and row.completed_at and row.provider_ref == event_id
        assert service.retry(*actor, link_id).id == recovered.id
        db.commit()
    assert len(writes) == 1


@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
@pytest.mark.parametrize("race", ["after_preview", "at_write"])
def test_google_changes_preserved_during_review_and_dispatch(calendar_workspace, monkeypatch, operation, race):
    engine, args, request, provider = calendar_workspace
    actor = args[:2]
    update = CalendarUpdateRequest(summary="My proposed change")
    with Session(engine) as db:
        service = CalendarService(db, provider)
        link = add(service, args, request)
        db.commit()
        link_id, event_id = link.id, link.google_event_id
        preview = (service.preview_update(*actor, link_id, update) if operation == "UPDATE"
                   else service.preview_delete(*actor, link_id))
        def change_on_google():
            provider.events["primary", event_id].update(summary="Concurrent Google edit", etag='"later"')
        if race == "after_preview":
            change_on_google()
        else:
            method = "update_event" if operation == "UPDATE" else "delete_event"
            original = getattr(provider, method)
            def race_with_write(**kwargs):
                change_on_google()
                return original(**kwargs)
            monkeypatch.setattr(provider, method, race_with_write)
        with pytest.raises(HTTPException) as conflict:
            if operation == "UPDATE":
                service.update_event(*actor, link_id, update.model_copy(update={"expected_review_token": preview.review_token}))
            else:
                service.cancel_event(*actor, link_id, expected_review_token=preview.review_token)
        assert conflict.value.status_code == 409
        assert provider.events["primary", event_id]["summary"] == "Concurrent Google edit"
        assert provider.update_calls == provider.delete_calls == 0
        record = db.scalar(select(ExternalOperation).where(ExternalOperation.operation == operation))
        if race == "at_write":
            assert record.status == "FAILED" and record.error_code == "REMOTE_CONFLICT"
        else:
            assert record is None
