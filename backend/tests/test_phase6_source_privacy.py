"""Source lifecycle through the same routes used by Sources and Privacy."""
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.models import ActionItem, AuditLog, Brief, KnowledgeItem, ManualNoteRevision, User
from app.modules.cwi.models import (CopilotAnswerLog, DocumentAsset, DocumentChunk, EmailMessageRecord,
    EmailTaskSuggestion, ExternalOperation, SourceRemoval, WorkspaceSearchVector)
from app.modules.cwi.services.gmail_client import FakeGmailClient
from app.modules.cwi.services.gmail_sync_service import GmailSyncService
from app.modules.cwi.services.storage import LocalFilesystemStorage, StorageError
from tests.test_cwi_document_routes import cwi_client, fake_storage, _login, _upload
from tests.test_fact_lifecycle import _graph
from tests.test_cwi_gmail_routes import _msg
from tests.test_phase3_source_acceptance import document_fixture
from tests.test_workspace_sync_controls import connection, message


def test_removed_note_then_purge_clears_editions_grounded_copies_and_retains_peer(cwi_client, db_session, seeded_user):
    db, user = db_session, seeded_user["user"]
    _login(cwi_client, seeded_user)
    source, identity, snapshot, evidence, version, proposal, review = _graph(db, user)
    uid, org = source.id, user.organization_id
    assert cwi_client.patch(f"/api/source-items/{uid}", json={"expected_revision": 1, "title": "New title", "content": "Second note."}).is_success
    assert db.scalar(select(func.count()).select_from(ManualNoteRevision)) == 2
    peer = User(organization_id=org, email="privacy-peer@example.test", full_name="Peer", password_hash="x", role="MEMBER")
    db.add(peer)
    db.flush()
    knowledge = KnowledgeItem(organization_id=org, workspace_owner_id=user.id, source_item_id=uid, summary="Saved text",
        knowledge_type="CONTEXT", evidence_text="private quote", status="CONFIRMED")
    db.add(knowledge)
    db.flush()
    action = ActionItem(organization_id=org, workspace_owner_id=user.id, knowledge_item_id=knowledge.id,
        title="Action based on note", status="OPEN")
    log = CopilotAnswerLog(organization_id=org, user_id=user.id, question="What did it say?", answer="Private answer",
        evidence_json=[{"source_id": str(evidence.id)}])
    peer_log = CopilotAnswerLog(organization_id=org, user_id=peer.id, question="Peer", answer="Peer answer",
        evidence_json=[{"source_id": str(evidence.id)}])
    db.add_all([action, log, peer_log])
    db.flush()
    vector = WorkspaceSearchVector(organization_id=org, owner_id=user.id, kind="note", entry_id=str(uid), part=0,
        model_key="mock", fingerprint="f"*64, embedding=[0.0]*1536)
    op = ExternalOperation(organization_id=org, user_id=user.id, connection_id=uuid4(), target_id=uuid4(),
        channel="GMAIL", operation="DRAFT", request_key="record", status="SUCCEEDED", provider_ref="external",
        reviewed_payload={"body":"private"}, dependencies={"action": str(action.id)})
    db.add_all([op, vector])
    db.flush()
    log_id, action_id, knowledge_id, peer_log_id = log.id, action.id, knowledge.id, peer_log.id
    assert cwi_client.delete(f"/api/source-items/{uid}").status_code == 204
    assert db.scalar(select(func.count()).select_from(ManualNoteRevision)) == 0
    assert db.scalar(select(func.count()).select_from(WorkspaceSearchVector)) == 0
    assert db.get(KnowledgeItem, knowledge_id) and evidence.excerpt and version.value_json
    assert any(row["source_id"] == str(uid) for row in cwi_client.get("/api/privacy/source-removals").json())
    response = cwi_client.delete(f"/api/privacy/sources/source/{uid}")
    assert response.is_success and response.json()["status"] == "PURGED", response.text
    db.expire_all()
    assert db.get(KnowledgeItem, knowledge_id) is None and db.get(ActionItem, action_id) is None
    assert db.get(CopilotAnswerLog, log_id) is None and db.get(CopilotAnswerLog, peer_log_id).answer == "Peer answer"
    assert evidence.redacted_at and evidence.excerpt is None and not evidence.locator_json
    assert not snapshot.source_title and snapshot.purged_at and not version.value_json and not proposal.value_json
    assert review.redacted_at and not review.detail
    assert op.reviewed_payload is None and op.provider_ref is None and op.dependencies is None
    assert op.status == "SUCCEEDED" and op.request_key == "record"
    assert cwi_client.delete(f"/api/privacy/sources/source/{uid}").json()["status"] == "PURGED"
    assert cwi_client.delete(f"/api/privacy/sources/source/{uuid4()}").status_code == 404


@pytest.mark.parametrize("extension", ["pdf", "docx", "txt"])
def test_file_inspect_process_purge_and_retry(cwi_client, seeded_user, db_session, fake_storage, monkeypatch, extension):
    _login(cwi_client, seeded_user)
    raw, mime = document_fixture(extension)
    response = _upload(cwi_client, filename="brief." + extension, body=raw, content_type=mime)
    assert response.status_code == 201
    uid, org = UUID(response.json()["id"]), seeded_user["user"].organization_id
    key = db_session.get(DocumentAsset, uid).storage_key
    assert cwi_client.get(f"/api/workspace/source/file/{uid}").json()["document"]["processing_status"] == "UPLOADED"
    assert cwi_client.post(f"/api/documents/{uid}/process").json()["processing_status"] == "INDEXED"
    assert "UAT review" in cwi_client.get(f"/api/workspace/files/{uid}/chunks").json()["items"][0]["text"]
    # Reopen the local storage backend. The bytes must still be readable.
    assert LocalFilesystemStorage(fake_storage._root).get(org, key) == raw
    def offline(*_):
        raise StorageError("storage unavailable")
    with monkeypatch.context() as failure:
        failure.setattr(fake_storage, "delete", offline)
        result = cwi_client.delete(f"/api/privacy/sources/file/{uid}")
        assert result.status_code == 202 and result.json()["status"] == "STORAGE_PENDING"
    db_session.expire_all()
    assert db_session.get(DocumentAsset, uid) is None
    assert db_session.scalar(select(func.count()).select_from(DocumentChunk)) == 0
    assert fake_storage.get(org, key) == raw
    assert cwi_client.delete(f"/api/privacy/sources/file/{uid}").json()["status"] == "PURGED"
    with pytest.raises(StorageError):
        fake_storage.get(org, key)


def test_ordinary_binary_retry_retains_approved_copies(cwi_client, seeded_user, db_session, fake_storage, monkeypatch):
    _login(cwi_client, seeded_user)
    uid = UUID(_upload(cwi_client).json()["id"])
    org = seeded_user["user"].organization_id
    key = db_session.get(DocumentAsset, uid).storage_key
    log = CopilotAnswerLog(organization_id=org, user_id=seeded_user["user"].id, question="Question", answer="Approved context",
        evidence_json=[{"source_id": str(uid)}])
    db_session.add(log)
    db_session.flush()
    with monkeypatch.context() as failure:
        def offline(*_):
            raise StorageError("storage unavailable")
        failure.setattr(fake_storage, "delete", offline)
        assert cwi_client.delete(f"/api/documents/{uid}").status_code == 503
    assert fake_storage.get(org, key)
    assert cwi_client.get("/api/privacy/source-removals").json()[0]["status"] == "REMOVE_STORAGE_PENDING"
    assert cwi_client.delete(f"/api/privacy/documents/{uid}").status_code == 204
    assert cwi_client.get("/api/privacy/source-removals").json()[0]["status"] == "REMOVED"
    with pytest.raises(StorageError):
        fake_storage.get(org, key)
    assert db_session.get(CopilotAnswerLog, log.id).answer == "Approved context"


def test_reimport_same_gmail_does_not_repeat_task_and_old_receipt_purges_new_alias(cwi_client, seeded_user, db_session):
    _login(cwi_client, seeded_user)
    user = seeded_user["user"]
    conn = connection(db_session, user)
    original_message = _msg("m-task", subject="Please send the Q3 report", body="Please send the Q3 report and follow up with the client.")
    gmail = GmailSyncService(db_session, FakeGmailClient([original_message]))
    args = (user.organization_id, user.id, conn.id)
    first = gmail.sync_now(*args)
    assert first.suggestions_created == 1
    original = first.record_ids[0]
    suggest = db_session.scalar(select(EmailTaskSuggestion))
    _, action = gmail.confirm_task_suggestion(args[0], args[1], suggest.id)
    action_id = action.id
    assert cwi_client.delete(f"/api/gmail/messages/{original}").status_code == 204
    second = gmail.sync_now(*args)
    assert second.records_created == 1 and second.record_ids[0] != original
    assert second.suggestions_created == 0
    assert db_session.get(ActionItem, action_id)
    assert cwi_client.delete(f"/api/privacy/sources/email/{original}").json()["status"] == "PURGED"
    db_session.expire_all()
    assert db_session.get(EmailMessageRecord, second.record_ids[0]) is None
    assert db_session.get(ActionItem, action_id) is None


def test_saved_retention_bounds_future_imports_and_expired_rows(cwi_client, seeded_user, db_session):
    from datetime import datetime, timedelta, timezone
    from app.modules.cwi.schemas import InitialSyncOptions

    _login(cwi_client, seeded_user)
    user = seeded_user["user"]
    conn = connection(db_session, user)
    args = user.organization_id, user.id, conn.id
    gmail = GmailSyncService(db_session, FakeGmailClient([message("old", days=3), message("new")]))
    assert cwi_client.put("/api/privacy/retention-policy", json={"mode": "RAW_AND_EXTRACTED", "retention_window_days": 1}).is_success
    gmail.sync_now(*args)
    records = {r.gmail_message_id: r for r in gmail.list_message_records(args[0], args[1])}
    assert not records["old"].stored_raw and records["new"].stored_raw
    records["new"].received_at = datetime.now(timezone.utc) - timedelta(days=2)
    db_session.flush()
    assert not gmail.get_message_record(args[0], args[1], records["new"].id).stored_raw
    assert cwi_client.put("/api/privacy/retention-policy", json={"mode": "EXTRACTED_ONLY"}).is_success
    gmail = GmailSyncService(db_session, FakeGmailClient([message("another")]))
    gmail.start_initial_sync(*args, InitialSyncOptions(storage_policy="RAW_AND_EXTRACTED"))
    record = db_session.scalar(select(EmailMessageRecord).where(EmailMessageRecord.gmail_message_id == "another"))
    assert record.source_item_id and not record.stored_raw


def test_failed_file_processing_retries_without_upload_or_duplicate_chunks(cwi_client, seeded_user, db_session, monkeypatch):
    from app.modules.cwi.dependencies import embedding_provider
    from tests.test_cwi_document_service import _ShortEmbeddingProvider

    _login(cwi_client, seeded_user)
    uid = _upload(cwi_client).json()["id"]
    with monkeypatch.context() as failure:
        failure.setitem(cwi_client.app.dependency_overrides, embedding_provider, _ShortEmbeddingProvider)
        assert cwi_client.post(f"/api/documents/{uid}/process").status_code == 422
    assert cwi_client.get(f"/api/documents/{uid}").json()["processing_status"] == "FAILED"
    assert db_session.scalar(select(func.count()).select_from(DocumentChunk)) == 0
    assert cwi_client.post(f"/api/documents/{uid}/process").json()["processing_status"] == "INDEXED"
    count = db_session.scalar(select(func.count()).select_from(DocumentChunk))
    assert count > 0
    assert cwi_client.post(f"/api/documents/{uid}/process").is_success
    assert db_session.scalar(select(func.count()).select_from(DocumentChunk)) == count
