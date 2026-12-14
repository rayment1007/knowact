"""Owner-scoped editing and exact historical reads for manually captured notes."""
from fastapi import HTTPException
from sqlalchemy import select, update

from app.core.fact_models import FactEvidence, FactSourceSnapshot
from app.core.models import KnowledgeItem, ManualNoteRevision
from app.core.services.audit_service import AuditService
from app.core.services.fact_lifecycle import lock_fact_origin
from app.core.services.fact_sources import _hash, note_origin, note_fingerprint
from app.modules.cwi.models import EmailMessageRecord, SourceProposal
from app.modules.cwi.services.workspace_sources import _source


def is_manual_note(db, source):
    return source.source_type == "MANUAL" and db.scalar(select(EmailMessageRecord.id).where(
        EmailMessageRecord.source_item_id == source.id,
        EmailMessageRecord.organization_id == source.organization_id).limit(1)) is None


def _note(db, user, item_id, *, lock=False):
    source, _ = _source(db, user, "source", item_id, lock=lock)
    if not is_manual_note(db, source):
        raise HTTPException(409, "Only manually captured notes can be edited or opened by revision.")
    return source


def _revisions(user, item_id):
    return (ManualNoteRevision.source_item_id == item_id,
            ManualNoteRevision.organization_id == user.organization_id,
            ManualNoteRevision.owner_id == user.id)


def history(db, user, item_id, offset, limit):
    note = _note(db, user, item_id)
    if note.revision == 1:
        return {"items": [] if offset else [{"revision": 1, "title": note.title, "created_at": note.created_at}], "total": 1}
    entries = db.execute(select(ManualNoteRevision.revision, ManualNoteRevision.title, ManualNoteRevision.created_at)
        .where(*_revisions(user, item_id)).order_by(ManualNoteRevision.revision.desc()).limit(limit).offset(offset))
    return {"items": [dict(entry._mapping) for entry in entries], "total": note.revision}


def edition(db, user, item_id, revision):
    note = _note(db, user, item_id)
    row = note if note.revision == 1 and revision == 1 else db.scalar(select(ManualNoteRevision).where(
        *_revisions(user, item_id), ManualNoteRevision.revision == revision))
    if row is None:
        raise HTTPException(404, "Note revision not found.")
    return {"revision": revision, "title": row.title, "content": row.content, "created_at": row.created_at}


def _bind_legacy_evidence(db, user, note):
    # Older evidence has no edition number. Only link it if its fingerprint matches this text.
    fingerprint = note_fingerprint(note)
    snapshots = select(FactSourceSnapshot.id).where(FactSourceSnapshot.organization_id == user.organization_id,
        FactSourceSnapshot.workspace_owner_id == user.id, FactSourceSnapshot.source_kind == "source",
        FactSourceSnapshot.source_id == note.id, FactSourceSnapshot.source_fingerprint == fingerprint,
        FactSourceSnapshot.purged_at.is_(None))
    for item in db.scalars(select(FactEvidence).where(FactEvidence.snapshot_id.in_(snapshots),
            FactEvidence.redacted_at.is_(None), FactEvidence.organization_id == user.organization_id,
            FactEvidence.workspace_owner_id == user.id)):
        if "manual_revision" not in item.locator_json:
            item.locator_json = {**item.locator_json, "manual_revision": 1}

    # Existing approved summaries and actions may predate the edition column.
    # Attach their original quote when it can be found in this first edition.
    normalized = " ".join(note.content.split())
    approved = select(SourceProposal).where(SourceProposal.organization_id == user.organization_id,
        SourceProposal.user_id == user.id, SourceProposal.source_kind == "source", SourceProposal.source_id == note.id,
        SourceProposal.status == "APPROVED", SourceProposal.source_revision.is_(None))
    summaries = select(KnowledgeItem).where(KnowledgeItem.organization_id == user.organization_id,
        KnowledgeItem.workspace_owner_id == user.id, KnowledgeItem.source_item_id == note.id,
        KnowledgeItem.status == "CONFIRMED", KnowledgeItem.source_revision.is_(None))
    for query in (approved, summaries):
        for row in db.scalars(query):
            quote = " ".join((row.evidence_text or "").split())
            if quote and quote in normalized:
                row.source_revision = 1


def edit(db, user, item_id, payload):
    if not payload.title.strip() or not payload.content.strip():
        raise HTTPException(422, "Enter a title and note text.")
    lock_fact_origin(db, org_id=user.organization_id, owner_id=user.id,
                     origin_key=_hash(note_origin(user.organization_id, user.id, item_id)))
    note = _note(db, user, item_id, lock=True)
    if note.revision != payload.expected_revision:
        raise HTTPException(409, "This note changed. Open the latest revision before saving your edit.")
    if (note.title, note.content) == (payload.title, payload.content):
        return note
    scope = dict(source_item_id=note.id, organization_id=user.organization_id, owner_id=user.id)
    if note.revision == 1:
        _bind_legacy_evidence(db, user, note)
        db.add(ManualNoteRevision(**scope, revision=1, title=note.title, content=note.content, created_at=note.created_at))
    note.revision += 1
    note.title, note.content = payload.title, payload.content
    db.add(ManualNoteRevision(**scope, revision=note.revision, title=note.title, content=note.content))
    db.execute(update(KnowledgeItem).where(KnowledgeItem.organization_id == user.organization_id,
        KnowledgeItem.source_item_id == note.id, KnowledgeItem.status == "SUGGESTED").values(status="REJECTED"))
    AuditService(db).record(user.organization_id, user.id, "EDIT_MANUAL_NOTE", "SourceItem", item_id,
                            {"revision": note.revision, "previous_revision": note.revision - 1})
    return note
