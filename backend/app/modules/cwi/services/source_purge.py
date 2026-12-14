"""Erase provenanced local copies. Never dispatch provider operations."""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, select

from app.core.fact_models import FactEvidence, FactEvidenceLink, FactProposal, FactSourceSnapshot
from app.core.models import ActionItem, AuditLog, Brief, BusinessEntity, ClassificationResult, KnowledgeItem, SourceItem
from app.core.services.fact_lifecycle import lock_fact_origin, purge_fact_origin
from app.core.services.fact_sources import _hash
from app.modules.cwi.models import (
    CalendarEventLink, CopilotAnswerLog, CopilotArtifact, DocumentChunk, EmailDraft, EmailTaskSuggestion,
    ExternalOperation, SourceProposal, SourceRemoval,
)
from app.modules.cwi.services.source_removal import (
    capture_removals, provider_origin, raw_query, receipt_query, vector_cleanup,
)
from app.modules.cwi.services.storage import StorageError


def references(value, ids):
    """Compare data identifiers, never match arbitrary words from source text."""
    if isinstance(value, dict):
        return any(references(item, ids) for item in value.values())
    if isinstance(value, list):
        return any(references(item, ids) for item in value)
    if isinstance(value, str) and len(value) in (32, 36):
        try:
            return UUID(value) in ids
        except ValueError:
            return False
    return False


def purge_source(db, org, owner, kind, source_id, storage):
    def owned(model, owner_col):
        return select(model).where(model.organization_id == org, owner_col == owner)

    receipts = receipt_query(org, owner)
    model, raw = raw_query(org, owner, kind)
    # Acquire the same origin lock used by editors and fact publication before
    # locking the raw source or a removal receipt. This order also covers the
    # first extraction racing a purge when there are no fact snapshots yet.
    current = db.scalar(raw.where(model.id == source_id))
    if current and kind in ("email", "calendar"):
        origin_key = provider_origin(db, org, owner, kind, current)
    elif current:
        origin_key = _hash([str(org), str(owner), "document_asset" if kind == "file" else "source_item", str(source_id)])
        if kind == "source":
            email, emails = raw_query(org, owner, "email")
            alias = db.scalar(emails.where(email.source_item_id == source_id).order_by(email.id))
            if alias:
                origin_key = provider_origin(db, org, owner, "email", alias)
    else:
        origin_key = db.scalar(receipts.with_only_columns(SourceRemoval.origin_key).where(
            SourceRemoval.source_kind == kind, SourceRemoval.source_id == source_id))
    if origin_key is None:
        origin_key = db.scalar(select(FactSourceSnapshot.origin_key).where(FactSourceSnapshot.organization_id == org,
            FactSourceSnapshot.workspace_owner_id == owner, FactSourceSnapshot.source_kind == kind,
            FactSourceSnapshot.source_id == source_id).limit(1))
    if origin_key:
        lock_fact_origin(db, org_id=org, owner_id=owner, origin_key=origin_key)
    current = db.scalar(raw.where(model.id == source_id).with_for_update().execution_options(populate_existing=True))
    if current:
        capture_removals(db, org, owner, kind, [source_id])
    receipt = db.scalar(receipts.where(SourceRemoval.source_kind == kind,
        SourceRemoval.source_id == source_id).with_for_update())
    fact_query = owned(FactSourceSnapshot, FactSourceSnapshot.workspace_owner_id)
    if receipt is None:
        snapshot = db.scalar(fact_query.where(FactSourceSnapshot.source_kind == kind,
            FactSourceSnapshot.source_id == source_id))
        if snapshot is None:
            raise HTTPException(404, "Source or removal receipt not found.")
        receipt = SourceRemoval(organization_id=org, user_id=owner, source_kind=kind, source_id=source_id,
            origin_key=snapshot.origin_key, related_ids=[str(source_id)], status="REMOVED")
        db.add(receipt)
        db.flush()
    related = {source_id}
    origins = {receipt.origin_key}
    aliases = list(db.scalars(receipts.where(SourceRemoval.origin_key == receipt.origin_key)))
    for row in aliases:
        related.update(UUID(value) for value in row.related_ids)
    origins.update(db.scalars(fact_query.with_only_columns(FactSourceSnapshot.origin_key).where(
        FactSourceSnapshot.source_id.in_(related))))
    # Provider recapture may have a fresh local id and no snapshot or receipt yet.
    if kind in ("email", "calendar") or any(row.source_kind == "email" for row in aliases):
        provider_kind = "calendar" if kind == "calendar" else "email"
        _, provider_rows = raw_query(org, owner, provider_kind)
        for row in db.scalars(provider_rows):
            if provider_origin(db, org, owner, provider_kind, row) in origins:
                capture_removals(db, org, owner, provider_kind, [row.id])
    for row in db.scalars(receipts.where(SourceRemoval.origin_key.in_(origins))):
        related.add(row.source_id)
        related.update(UUID(value) for value in row.related_ids)
    snapshots = list(db.scalars(fact_query.where(FactSourceSnapshot.origin_key.in_(origins))))
    processed_origins = set()
    for row in snapshots:
        related.update([row.id, row.source_id])
        if row.origin_key not in processed_origins:
            purge_fact_origin(db, org_id=org, owner_id=owner, snapshot_id=row.id)
            processed_origins.add(row.origin_key)
    evidence = list(db.scalars(owned(FactEvidence, FactEvidence.workspace_owner_id).with_only_columns(
        FactEvidence.id).where(FactEvidence.snapshot_id.in_([row.id for row in snapshots]))))
    related.update(evidence)
    # Consumers with independent evidence retain their still-supported version.
    # Consumers citing the purged evidence or snapshot still match those IDs.
    from app.core.fact_models import FactVersion
    related.update(db.scalars(owned(FactVersion, FactVersion.workspace_owner_id).with_only_columns(FactVersion.id)
        .where(FactVersion.redacted_at.is_not(None), FactVersion.id.in_(select(FactEvidenceLink.version_id)
            .where(FactEvidenceLink.organization_id == org, FactEvidenceLink.workspace_owner_id == owner,
                   FactEvidenceLink.evidence_id.in_(evidence))))))
    related.update(db.scalars(owned(FactProposal, FactProposal.workspace_owner_id).with_only_columns(
        FactProposal.id).where(FactProposal.evidence_id.in_(evidence))))

    # Follow only the caller's local lineage; never propagate through a shared
    # project, connection, user id or coincidentally matching title.
    collections = [
        (SourceProposal, SourceProposal.user_id, ("source_id", "dependency_manifest"), "result_id"),
        (KnowledgeItem, KnowledgeItem.workspace_owner_id, ("source_item_id",), None),
        (CopilotArtifact, CopilotArtifact.user_id, ("manifest_json",), "result_id"),
        (ActionItem, ActionItem.workspace_owner_id, ("knowledge_item_id", "dependency_manifest"), None),
        (EmailDraft, EmailDraft.user_id, ("source_item_id", "dependency_manifest", "referenced_facts_json"), None),
        (CalendarEventLink, CalendarEventLink.user_id, ("action_item_id", "dependency_manifest"), None),
        (ExternalOperation, ExternalOperation.user_id, ("target_id", "dependencies"), None),
        (Brief, Brief.generated_for, ("content",), None),
        (CopilotAnswerLog, CopilotAnswerLog.user_id, ("evidence_json", "citations_json", "memory_context_json"), None),
    ]
    rows = [(row, fields, result) for table, owner_col, fields, result in collections
            for row in db.scalars(owned(table, owner_col))]
    changed = True
    while changed:
        count = len(related)
        for row, fields, result in rows:
            if row.id in related or any(_linked(getattr(row, field), related) for field in fields):
                related.add(row.id)
                if result and getattr(row, result):
                    related.add(getattr(row, result))
        changed = len(related) != count

    # Delete artifacts even when another application tab still holds their ids.
    # Flush links and actions before removing their knowledge/source FKs.
    for table in (CopilotAnswerLog, Brief, CopilotArtifact, CalendarEventLink, EmailDraft,
                  ActionItem, KnowledgeItem, SourceProposal):
        owner_col = next(item[1] for item in collections if item[0] is table)
        db.execute(delete(table).where(table.organization_id == org, owner_col == owner, table.id.in_(related)))
    for op in db.scalars(owned(ExternalOperation, ExternalOperation.user_id).where(ExternalOperation.id.in_(related))):
        op.reviewed_payload = op.dependencies = op.provider_ref = None
    for row in db.scalars(owned(BusinessEntity, BusinessEntity.workspace_owner_id)):
        if references(row.attributes, related):
            row.attributes = {}
    for row in db.scalars(owned(AuditLog, AuditLog.actor_id)):
        if row.target_id in related or references(row.detail, related):
            row.detail = {}
    for raw_kind in ("email", "file", "calendar", "source"):
        table, query = raw_query(org, owner, raw_kind)
        for row in list(db.scalars(query.where(table.id.in_(related)).with_for_update())):
            if raw_kind == "file":
                capture_removals(db, org, owner, raw_kind, [row.id])
                binary_receipt = db.scalar(receipts.where(SourceRemoval.source_kind == "file", SourceRemoval.source_id == row.id))
                binary_receipt.pending_storage_key = row.storage_key
                related.update(db.scalars(select(DocumentChunk.id).where(DocumentChunk.organization_id == org,
                    DocumentChunk.document_asset_id == row.id)))
                db.execute(delete(DocumentChunk).where(DocumentChunk.organization_id == org, DocumentChunk.document_asset_id == row.id))
            elif raw_kind == "email":
                db.execute(delete(EmailTaskSuggestion).where(EmailTaskSuggestion.organization_id == org,
                    EmailTaskSuggestion.email_message_record_id == row.id))
            elif raw_kind == "source":
                db.execute(delete(ClassificationResult).where(ClassificationResult.source_item_id == row.id))
            db.delete(row)
        db.flush()
    vector_cleanup(db, org, owner, related)
    receipt.related_ids = sorted(str(value) for value in related)
    db.flush()
    affected_query = receipts.where(SourceRemoval.source_id.in_(related)).with_for_update().execution_options(populate_existing=True)
    affected = list(db.scalars(affected_query))
    if any(row.pending_storage_key for row in affected):
        # Filesystem erasure cannot roll back. Persist its worklist and the DB
        # cleanup first. A crash on either side leaves an idempotent retry.
        for row in affected:
            row.status = "STORAGE_PENDING" if row.pending_storage_key else "PURGED"
        receipt.status = "STORAGE_PENDING"
        db.commit()
        affected = list(db.scalars(affected_query))
    pending = False
    for row in affected:
        if row.pending_storage_key:
            try:
                storage.delete(org, row.pending_storage_key)
            except (OSError, StorageError):
                pending = True
                row.status = "STORAGE_PENDING"
                continue
            row.pending_storage_key = None
        row.status = "PURGED"
    receipt.status = "STORAGE_PENDING" if pending else "PURGED"
    db.flush()
    return {"status": receipt.status, "source_kind": kind, "source_id": source_id}


def _linked(value, related):
    return value in related if isinstance(value, UUID) else references(value, related)
