"""Two concurrent real transactions must produce exactly one fake-provider write."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.services.ai_provider import MockAIProvider
from app.database import Base
from app.modules.cwi.models import ExternalOperation
from app.modules.cwi.schemas import CalendarAddRequest
from app.modules.cwi.services.calendar_client import FakeCalendarClient
from app.modules.cwi.services.calendar_service import CalendarService
from app.modules.cwi.services.email_draft_service import EmailDraftService
from app.modules.cwi.services.gmail_client import FakeGmailClient
from tests.test_fact_memory_postgres import _local_test_engine
from tests.test_pbt_calendar_idempotency import _seed_confirmed_action
from tests.test_pbt_email_send_idempotency import _seed_approved_draft


@pytest.fixture
def external_sessions():
    engine = _local_test_engine()
    schema = "p6external_" + uuid4().hex
    sql_path = text(f'SET LOCAL search_path TO "{schema}"')
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(sql_path)
            tables = {Base.metadata.tables[name] for name in (
                "integration_connections", "external_operations", "action_items", "audit_logs",
                "email_drafts", "email_message_records", "calendar_event_links", "calendar_sources")}
            while not all(fk.column.table in tables for table in tables for fk in table.foreign_keys):
                tables |= {fk.column.table for table in tables for fk in table.foreign_keys}
            Base.metadata.create_all(connection, tables=list(tables))

        def session():
            db = Session(engine)
            @event.listens_for(db, "after_begin")
            def select_schema(_, __, connection):
                connection.execute(sql_path)
                connection.execute(text("SET LOCAL lock_timeout = '10s'"))
            return db
        yield session
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


@pytest.mark.parametrize("channel", ["GMAIL", "CALENDAR"])
def test_racing_approved_submissions_call_provider_once(external_sessions, channel):
    settings = Settings(_env_file=None, fact_memory_enabled=False)
    provider = FakeCalendarClient() if channel == "CALENDAR" else FakeGmailClient()
    with external_sessions() as db:
        if channel == "GMAIL":
            draft = _seed_approved_draft(db)
            args = (draft.organization_id, draft.user_id, draft.id)
            service = EmailDraftService(db, MockAIProvider(), provider, settings=settings)
            token = service.view(draft).review_token
            service.approve_draft(*args, expected_review_token=token)
        else:
            conn, action = _seed_confirmed_action(db)
            args = (conn.organization_id, conn.user_id, action.id)
            service = CalendarService(db, provider, settings=settings)
            request = CalendarAddRequest(connection_id=conn.id, google_calendar_id="primary",
                                         all_day=True, all_day_date="2026-11-30")
            token = service.preview_add(*args, request).review_token
            request = request.model_copy(update={"expected_review_token": token})
        db.commit()

    started = Barrier(2)
    def submit():
        with external_sessions() as db:
            started.wait(timeout=10)
            try:
                if channel == "CALENDAR":
                    CalendarService(db, provider, settings=settings).add_action_to_calendar(*args, request)
                else:
                    EmailDraftService(db, MockAIProvider(), provider, settings=settings).send_draft(
                        *args, expected_review_token=token, confirm=True)
                db.commit()
                return 200
            except HTTPException as exc:
                db.rollback()
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: submit(), range(2)))
    assert 200 in outcomes and all(status in (200, 409) for status in outcomes)
    assert (provider.create_calls if channel == "CALENDAR" else provider.send_calls) == 1
    with external_sessions() as db:
        assert db.scalar(select(func.count()).select_from(ExternalOperation)) == 1
        row = db.scalar(select(ExternalOperation))
        assert row.channel == channel and row.status == "SUCCEEDED" and row.provider_ref
