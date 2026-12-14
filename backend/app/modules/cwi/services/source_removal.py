"""Content-free receipts for local source removal and subsequent scoped cleanup."""
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.models import AuditLog, ClassificationResult, KnowledgeItem, SourceItem
from app.core.services.fact_sources import _hash
from app.modules.cwi.models import (
    CalendarEventLink, CalendarSource, DocumentAsset, DocumentChunk, EmailDraft, EmailMessageRecord,
    EmailTaskSuggestion, IntegrationConnection, SourceProposal, SourceRemoval, WorkspaceSearchVector,
)


def receipt_query(org, owner):
    return select(SourceRemoval).where(SourceRemoval.organization_id == org, SourceRemoval.user_id == owner)


def raw_query(org, owner, kind):
    model = {"source": SourceItem, "email": EmailMessageRecord,
             "file": DocumentAsset, "calendar": CalendarSource}[kind]
    query = select(model).where(model.organization_id == org)
    if kind in {"email", "calendar"}:
        query = query.where(model.integration_connection_id.in_(select(IntegrationConnection.id).where(
            IntegrationConnection.organization_id == org, IntegrationConnection.user_id == owner)))
    else:
        query = query.where((SourceItem.created_by if kind == "source" else DocumentAsset.uploaded_by) == owner)
    return model, query


def provider_origin(db, org, owner, kind, row):
    account = db.scalar(select(IntegrationConnection.account_email).where(
        IntegrationConnection.id == row.integration_connection_id,
        IntegrationConnection.organization_id == org, IntegrationConnection.user_id == owner)).strip().casefold()
    scope = [str(org), str(owner)]
    if kind == "email":
        return _hash([*scope, "google_gmail", account, row.gmail_message_id])
    calendar = row.google_calendar_id or "primary"
    return _hash([*scope, "google_calendar", account,
        "primary" if calendar.casefold() == account else calendar, row.google_event_id])


def vector_cleanup(db, org, owner, ids):
    if not ids:
        return
    # Refresh locks the same workspace before reading passages and embedding them.
    from app.core.services.fact_lifecycle import lock_fact_origin
    lock_fact_origin(db, org_id=org, owner_id=owner, origin_key="semantic-index")
    keys = {value for uid in ids for value in (str(uid), uid.hex)}
    db.execute(delete(WorkspaceSearchVector).where(WorkspaceSearchVector.organization_id == org,
        WorkspaceSearchVector.owner_id == owner, WorkspaceSearchVector.entry_id.in_(keys)))


def capture_removals(db: Session, org: UUID, owner: UUID, kind: str, ids):
    """Capture owner-verified FK lineage before the ordinary delete detaches it."""
    model, query = raw_query(org, owner, kind)
    for row in db.scalars(query.where(model.id.in_(ids))):
        existing = db.scalar(receipt_query(org, owner).where(SourceRemoval.source_kind == kind,
            SourceRemoval.source_id == row.id).with_for_update())
        related = {row.id}
        raw_id = row.id if kind == "source" else row.source_item_id if kind == "email" else None
        if kind in {"calendar", "email"}:
            origin = provider_origin(db, org, owner, kind, row)
        else:
            origin = _hash([str(org), str(owner), "document_asset" if kind == "file" else "source_item", str(row.id)])
        if raw_id is not None and db.scalar(select(SourceItem.id).where(SourceItem.organization_id == org,
                SourceItem.created_by == owner, SourceItem.id == raw_id)):
            related.add(raw_id)
            email, email_query = raw_query(org, owner, "email")
            for alias in db.scalars(email_query.where(email.source_item_id == raw_id)):
                related.add(alias.id)
                if kind == "source":
                    origin = provider_origin(db, org, owner, "email", alias)
            related.update(db.scalars(select(ClassificationResult.id).where(ClassificationResult.source_item_id == raw_id)))
            related.update(db.scalars(select(KnowledgeItem.id).where(KnowledgeItem.organization_id == org,
                KnowledgeItem.workspace_owner_id == owner, KnowledgeItem.source_item_id == raw_id)))
            related.update(db.scalars(select(EmailDraft.id).where(EmailDraft.organization_id == org,
                EmailDraft.user_id == owner, EmailDraft.source_item_id == raw_id)))
            related.update(db.scalars(select(EmailTaskSuggestion.id).where(EmailTaskSuggestion.organization_id == org,
                EmailTaskSuggestion.source_item_id == raw_id)))
            chunks = db.execute(select(DocumentChunk.id, DocumentChunk.document_asset_id).join(DocumentAsset).where(
                DocumentAsset.organization_id == org, DocumentAsset.uploaded_by == owner, DocumentChunk.organization_id == org,
                DocumentChunk.metadata_json["source_item_id"].as_string() == str(raw_id)))
            for chunk_id, asset_id in chunks:
                related.update([chunk_id, asset_id])
        if kind == "calendar":
            # A locally scheduled event can later be imported as a CalendarSource.
            # Preserve the link and journal lineage before the imported row disappears.
            for link in db.scalars(select(CalendarEventLink).where(CalendarEventLink.organization_id == org,
                    CalendarEventLink.user_id == owner, CalendarEventLink.integration_connection_id == row.integration_connection_id,
                    CalendarEventLink.google_event_id == row.google_event_id)):
                if provider_origin(db, org, owner, "calendar", link) == origin:
                    related.add(link.id)
        if kind == "email":
            related.update(db.scalars(select(EmailDraft.id).where(EmailDraft.organization_id == org,
                EmailDraft.user_id == owner, EmailDraft.integration_connection_id == row.integration_connection_id,
                EmailDraft.gmail_sent_message_id == row.gmail_message_id)))
        if kind == "file":
            related.update(db.scalars(select(DocumentChunk.id).where(DocumentChunk.organization_id == org,
                DocumentChunk.document_asset_id == row.id)))
        for proposal in db.scalars(select(SourceProposal).where(SourceProposal.organization_id == org,
                SourceProposal.user_id == owner, SourceProposal.source_kind == kind, SourceProposal.source_id == row.id)):
            related.add(proposal.id)
            if proposal.result_id:
                related.add(proposal.result_id)
        if existing is None:
            existing = SourceRemoval(organization_id=org, user_id=owner, source_kind=kind,
                source_id=row.id, origin_key=origin, related_ids=[], status="REMOVED")
            db.add(existing)
        if kind == "email":
            existing.content_hash = row.content_hash
        for detail in db.scalars(select(AuditLog.detail).where(AuditLog.organization_id == org,
                AuditLog.actor_id == owner, AuditLog.action_type == "CONFIRM_EMAIL_TASK",
                AuditLog.target_id.in_(related))):
            try:
                related.add(UUID(detail["action_item_id"]))
            except (KeyError, ValueError, TypeError):
                continue
        existing.related_ids = sorted(set(existing.related_ids) | {str(uid) for uid in related})
        vector_cleanup(db, org, owner, related)
    db.flush()
