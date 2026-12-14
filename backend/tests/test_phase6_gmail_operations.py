"""Exercise ambiguous Gmail writes across real request transaction boundaries."""

from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.core.services.ai_provider import MockAIProvider
from app.database import Base
from app.modules.cwi.models import EmailDraft, ExternalOperation
from app.modules.cwi.services.email_draft_service import EmailDraftCreateError, EmailDraftSendError, EmailDraftService
from app.modules.cwi.services.gmail_client import FakeGmailClient, GmailClientError, GmailDraftMessage
from tests.conftest import _strip_postgres_server_defaults
from tests.test_cwi_gmail_http_client import _client
from tests.test_pbt_email_send_idempotency import _seed_approved_draft


@pytest.fixture
def persisted_draft(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'gmail.sqlite'}")
    _strip_postgres_server_defaults()
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        draft = _seed_approved_draft(db)
        service = EmailDraftService(db, MockAIProvider(), FakeGmailClient())
        args = draft.organization_id, draft.user_id, draft.id
        token = service.view(draft).review_token
        service.approve_draft(*args, expected_review_token=token)
        db.commit()
    try:
        yield engine, args, token
    finally:
        engine.dispose()


@pytest.mark.parametrize("operation", ["CREATE", "SEND", "UPDATE"])
@pytest.mark.parametrize("failure", ["commit", "lost_response"])
def test_reconcile_after_submission_without_second_write(persisted_draft, monkeypatch, operation, failure):
    from app.modules.cwi.schemas import EmailDraftEdit

    engine, args, token = persisted_draft
    gmail = FakeGmailClient()
    if operation == "UPDATE":
        with Session(engine) as db:
            EmailDraftService(db, MockAIProvider(), gmail).create_gmail_draft(*args, expected_review_token=token)
            db.commit()

    def dispatch(service):
        if operation == "CREATE":
            return service.create_gmail_draft(*args, expected_review_token=token)
        if operation == "SEND":
            return service.send_draft(*args, expected_review_token=token, confirm=True)
        return service.edit_draft(*args, EmailDraftEdit(subject="Reviewed edit", expected_review_token=token))

    method = {"CREATE": "create_draft", "SEND": "send_draft", "UPDATE": "update_draft"}[operation]
    provider_call = getattr(gmail, method)
    attempts = []
    def deliver(**kwargs):
        attempts.append(kwargs["message"])
        result = provider_call(**kwargs)
        if failure == "lost_response":
            raise GmailClientError("Lost response after provider acceptance")
        return result
    monkeypatch.setattr(gmail, method, deliver)

    with Session(engine) as db:
        service = EmailDraftService(db, MockAIProvider(), gmail)
        if failure == "commit":
            dispatch(service)
            @event.listens_for(db, "before_commit", once=True)
            def fail_commit(_):
                raise RuntimeError("Local transaction could not commit")
            with pytest.raises(RuntimeError):
                db.commit()
        else:
            with pytest.raises((EmailDraftCreateError, EmailDraftSendError, HTTPException)):
                dispatch(service)
        db.rollback()

    with Session(engine) as db:
        row = db.scalar(select(ExternalOperation).where(ExternalOperation.operation == operation))
        assert row.status == ("DISPATCHED" if failure == "commit" else "UNCERTAIN")
        assert row.reviewed_payload["message"]["subject"] == attempts[0].subject
        assert row.user_id == args[1] and row.approved_at and row.request_key
        assert attempts[0].message_id == f"<{row.id}@knowact.invalid>"
        service = EmailDraftService(db, MockAIProvider(), gmail)
        if operation == "SEND" and failure == "commit":
            assert dispatch(service).status.value == "SENDING"
        else:
            with pytest.raises(HTTPException) as blocked:
                dispatch(service)
            assert blocked.value.status_code == 409
        with pytest.raises(HTTPException) as foreign:
            service.reconcile(args[0], uuid4(), args[2])
        assert foreign.value.status_code == 404
        recovered = service.reconcile(*args)
        assert recovered.status.value == {"SEND":"SENT", "CREATE":"GMAIL_DRAFT_CREATED", "UPDATE":"AI_SUGGESTED"}[operation]
        assert row.status == "SUCCEEDED" and row.provider_ref and row.completed_at
        if operation == "UPDATE":
            assert recovered.subject == "Reviewed edit" and recovered.approved_review_token is None
        assert service.reconcile(*args).id == args[2]
        db.commit()
    assert len(attempts) == 1


def test_rejected_credentials_and_ambiguous_result(persisted_draft):
    engine, args, token = persisted_draft
    responses = [403, 503]
    requests = []
    def handler(req):
        requests.append(req.method)
        if req.method == "POST":
            return httpx.Response(responses.pop(0))
        return httpx.Response(200, json={"messages": []})
    gmail = _client(handler)
    with Session(engine) as db:
        service = EmailDraftService(db, MockAIProvider(), gmail)
        with pytest.raises(EmailDraftSendError):
            service.send_draft(*args, confirm=True, expected_review_token=token)
        row = db.scalar(select(ExternalOperation))
        assert row.status == "FAILED" and row.error_code == "PROVIDER_REJECTED"
        assert db.get(EmailDraft, args[2]).status.value == "USER_APPROVED"
        with pytest.raises(EmailDraftSendError):
            service.send_draft(*args, confirm=True, expected_review_token=token)
        with pytest.raises(HTTPException) as missing:
            service.reconcile(*args)
        assert missing.value.status_code == 409
        with pytest.raises(HTTPException):
            service.send_draft(*args, confirm=True, expected_review_token=token)
        assert requests == ["POST", "POST", "GET"]


@pytest.mark.parametrize("changed", [True, False])
def test_read_only_lookup_matches_marker_and_exact_mime(changed):
    message = GmailDraftMessage(["person@example.org"], "Reviewed", "Approved body", "thread", "<receipt@knowact.invalid>")
    def handler(req):
        assert req.method == "GET"
        if req.url.path.endswith("/messages"):
            assert req.url.params["q"] == f"rfc822msgid:{message.message_id}"
            assert req.url.params["labelIds"] == "SENT"
            return httpx.Response(200, json={"messages": [{"id": "receipt"}]})
        assert req.url.path.endswith("/messages/receipt") and req.url.params["format"] == "raw"
        raw = gmail._build_raw_message(replace(message, body_text="Changed") if changed else message)
        return httpx.Response(200, json={"id": "receipt", "labelIds": ["SENT"], "raw": raw, "threadId": "thread"})
    gmail = _client(handler)
    assert gmail.find_receipt(access_token="", message=message, sent=True, draft_id=None) == (None if changed else "receipt")
