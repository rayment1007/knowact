"""Personal activity and provenance. Resolve every link under the reader's ownership."""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import literal, select, union_all

from app.core.fact_models import FactEvidence, FactProposal, FactReview, FactSourceSnapshot, FactVersion
from app.core.models import ActionItem, AuditLog, KnowledgeItem, ManualNoteRevision, SourceItem
from app.core.ownership import owner_predicate
from app.core.services.fact_extraction_service import enabled
from app.modules.cwi.models import (
    CalendarEventLink, CalendarSource, DocumentAsset, EmailDraft, EmailMessageRecord,
    ExternalOperation, IntegrationConnection, SourceProposal,
)


LABELS = {
    "DELETE_CALENDAR_SOURCE": "Calendar source removed",
    "CREATE_SOURCE_ITEM": "Source added", "EDIT_MANUAL_NOTE": "Note edited", "DELETE_SOURCE_ITEM": "Source deleted",
    "CONFIRM_CLASSIFICATION": "Source classification confirmed",
    "CONFIRM_KNOWLEDGE": "Knowledge confirmed", "DELETE_KNOWLEDGE": "Knowledge deleted",
    "CREATE_ACTION": "Action created", "UPDATE_ACTION": "Action updated", "DELETE_ACTION": "Action deleted",
    "UPLOAD_DOCUMENT": "Document uploaded", "PROCESS_DOCUMENT": "Document processed", "DELETE_DOCUMENT": "Document deleted",
    "GENERATE_FACT_EXTRACTION": "Fact extraction prepared", "GENERATE_SOURCE_PROPOSAL": "Draft prepared",
    "EDIT_SOURCE_PROPOSAL": "Draft edited", "REJECT_SOURCE_PROPOSAL": "Draft rejected",
}
TARGETS = {
    "CalendarSource": (CalendarSource, CalendarSource.title, "/calendar-sources/"),
    "SourceItem": (SourceItem, SourceItem.title, "/source-inbox/"),
    "KnowledgeItem": (KnowledgeItem, KnowledgeItem.summary, "/knowledge/"),
    "ActionItem": (ActionItem, ActionItem.title, "/actions/"),
    "DocumentAsset": (DocumentAsset, DocumentAsset.filename, "/documents/"),
}
SOURCE_MODELS = {"calendar": CalendarSource, "source": SourceItem, "file": DocumentAsset, "email": EmailMessageRecord}
FACT_ROOT = "/workspace/knowledge?memory="
RESULTS = {"SUCCEEDED": "Succeeded", "FAILED": "Failed", "UNCERTAIN": "Outcome unknown",
           "DISPATCHED": "Awaiting provider confirmation"}
DECISIONS = {"APPROVE": "approved", "REJECT": "rejected", "EDIT": "edited", "KEEP_UNRESOLVED": "kept unresolved"}


def as_uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None


def linked(label, path):
    return {"label": label, "path": path}


class WorkspaceActivity:
    def __init__(self, db, user):
        self.db, self.user = db, user

    def scoped(self, model, *columns):
        stmt = select(*(columns or (model,))).where(model.organization_id == self.user.organization_id)
        if model in (EmailMessageRecord, CalendarSource):
            return stmt.where(model.integration_connection_id.in_(select(IntegrationConnection.id).where(
                IntegrationConnection.organization_id == self.user.organization_id,
                IntegrationConnection.user_id == self.user.id)))
        if model is DocumentAsset:
            return stmt.where(model.uploaded_by == self.user.id, model.source_deleted.is_(False))
        if model in (ActionItem, KnowledgeItem, SourceItem):
            return stmt.where(owner_predicate(model, self.user.id))
        if model is AuditLog:
            return stmt.where(model.actor_id == self.user.id)
        owner = getattr(model, "workspace_owner_id", None)
        return stmt.where((owner if owner is not None else model.user_id) == self.user.id)

    def row(self, model, uid, *columns):
        uid = as_uuid(uid)
        return self.db.scalar(self.scoped(model, *columns).where(model.id == uid)) if uid else None

    def source_link(self, kind, uid, revision=None):
        model = SOURCE_MODELS.get(kind)
        if model is None or self.row(model, uid, model.id) is None:
            return None
        path = f"/workspace/sources?item={kind}:{uid}"
        if kind == "source" and type(revision) is int and revision > 0:
            return linked(f"Source revision {revision}", f"{path}&revision={revision}")
        return linked("Original source", path)

    def version_link(self, uid):
        if not enabled() or uid is None:
            return None
        exists = self.db.scalar(self.scoped(FactVersion, FactVersion.id).where(
            FactVersion.id == as_uuid(uid), FactVersion.redacted_at.is_(None)))
        return linked("Accepted fact version", f"{FACT_ROOT}history&fact=version:{exists}") if exists else None

    def proposal_details(self, row, related, *, approved=False):
        draft = self.row(SourceProposal, row.target_id if row.target_type == "SourceProposal" else
                         (row.detail or {}).get("proposal_id"))
        if not draft or (approved and (draft.result_id != row.target_id or
                row.target_type != {"knowledge": "KnowledgeItem", "action": "ActionItem"}.get(draft.target))):
            return None
        section = "knowledge" if draft.target == "knowledge" else "actions"
        related.append(self.source_link(draft.source_kind, draft.source_id, draft.source_revision))
        proposal_path = f"/workspace/{section}?item=proposal:{draft.id}"
        return linked(f"{draft.target.title()} proposal", proposal_path)

    def audit_event(self, row):
        related = []
        detail = row.detail or {}
        if row.target_type == "SourceProposal":
            draft = self.proposal_details(row, related)
            revision = detail.get("version")
            title = draft["label"] if draft else "Proposal removed"
            if draft and type(revision) is int:
                title += f" · revision {revision}"
            return title, draft["path"] if draft else None, related
        model, field, path_root = TARGETS[row.target_type]
        title = self.row(model, row.target_id, field)
        if title is None:
            return ("Item deleted. Activity record only." if row.action_type.startswith("DELETE_")
                    else "Item no longer available"), None, related
        path = path_root + str(row.target_id)
        if row.action_type == "EDIT_MANUAL_NOTE" and type(detail.get("revision")) is int:
            revision = detail["revision"]
            saved = self.db.scalar(select(ManualNoteRevision.title).where(
                ManualNoteRevision.organization_id == self.user.organization_id, ManualNoteRevision.owner_id == self.user.id,
                ManualNoteRevision.source_item_id == row.target_id, ManualNoteRevision.revision == revision))
            if saved is not None:
                return f"{saved} · revision {revision}", f"/workspace/sources?item=source:{row.target_id}&revision={revision}", related
        if detail.get("proposal_id"):
            related.append(self.proposal_details(row, related, approved=True))
        return title, path, related

    def fact_event(self, proposal, review):
        label = "Fact proposed" if review is None else f"Fact {DECISIONS.get(review.decision, 'reviewed')}"
        if proposal.redacted_at or (review and review.redacted_at):
            return label, "Evidence removed", None, []
        # Later proposal edits can replace the source. Use the historical edit record for the creation event.
        if review:
            evidence_id = (review.detail or {}).get("evidence_id")
        else:
            first_edit = self.db.scalar(self.scoped(FactReview).where(FactReview.proposal_id == proposal.id,
                FactReview.decision == "EDIT").order_by(FactReview.proposal_revision, FactReview.id).limit(1))
            evidence_id = (first_edit.detail or {}).get("before_evidence_id") if first_edit else proposal.evidence_id
        evidence = self.row(FactEvidence, evidence_id)
        snapshot = self.row(FactSourceSnapshot, evidence.snapshot_id) if evidence and not evidence.redacted_at else None
        related = []
        if snapshot and snapshot.available and not snapshot.purged_at:
            related.append(self.source_link(snapshot.source_kind, snapshot.source_id, evidence.locator_json.get("manual_revision")))
        if review:
            related.append(self.version_link(review.result_version_id))
        title = snapshot.source_title if snapshot and not snapshot.purged_at and snapshot.source_title else "Fact proposal"
        if review:
            title += f" · reviewed revision {review.proposal_revision}"
        return label, title, f"{FACT_ROOT}needs_review&fact=proposal:{proposal.id}", related

    def operation_links(self, op, retained):
        related = []
        if retained:
            model, location = (EmailDraft, "email-drafts") if op.channel == "GMAIL" else (CalendarEventLink, "calendar")
            if self.row(model, op.target_id, model.id):
                related.append(linked("Email draft" if model is EmailDraft else "Calendar operation", f"/{location}/{op.target_id}"))
        return related

    def page(self, offset, limit):
        def events(kind, model, clock, *filters):
            return self.scoped(model, literal(kind).label("kind"), model.id.label("id"),
                               clock.label("created_at")).where(*filters)
        queries = [
            events("audit", AuditLog, AuditLog.created_at, AuditLog.action_type.in_(LABELS),
                   AuditLog.target_type.in_([*TARGETS, "SourceProposal"])),
            events("dispatch", ExternalOperation, ExternalOperation.approved_at),
            events("result", ExternalOperation, ExternalOperation.completed_at, ExternalOperation.completed_at.is_not(None)),
        ]
        if enabled():
            queries.extend([events("fact", FactProposal, FactProposal.created_at), events("review", FactReview, FactReview.created_at)])
        feed = union_all(*queries).subquery()
        fetched = self.db.execute(select(feed).order_by(feed.c.created_at.desc(), feed.c.id.desc(), feed.c.kind.desc())
                                  .offset(offset).limit(limit + 1)).all()
        # Timeline cards need receipt metadata only. Fetch full approved content on explicit inspection.
        op_ids = {uid for kind, uid, _ in fetched[:limit] if kind in ("dispatch", "result")}
        op_columns = (ExternalOperation.id, ExternalOperation.channel, ExternalOperation.operation,
                      ExternalOperation.target_id, ExternalOperation.status, ExternalOperation.completed_at,
                      ExternalOperation.reviewed_payload.is_not(None).label("retained"))
        operations = {op.id: op for op in self.db.execute(self.scoped(ExternalOperation, *op_columns)
                      .where(ExternalOperation.id.in_(op_ids)))} if op_ids else {}
        items = []
        for kind, uid, time in fetched[:limit]:
            op_id = None
            if kind == "audit":
                audit = self.row(AuditLog, uid)
                if not audit:
                    continue
                label = LABELS[audit.action_type]
                title, path, related = self.audit_event(audit)
            elif kind in ("review", "fact"):
                review = self.row(FactReview, uid) if kind == "review" else None
                if kind == "review" and review is None:
                    continue
                proposal = self.row(FactProposal, review.proposal_id if review else uid)
                if proposal is None:
                    continue
                label, title, path, related = self.fact_event(proposal, review)
            else:
                op = operations.get(uid)
                if op is None:
                    continue
                op_id = op.id
                service = "Gmail" if op.channel == "GMAIL" else "Calendar"
                label = f"{service} {op.operation.replace('_', ' ').lower()}"
                title = "Approved for submission" if kind == "dispatch" and op.completed_at else RESULTS[op.status]
                path = None
                related = self.operation_links(op, op.retained)
            items.append({"id": str(uid) if kind == "audit" else f"{kind}:{uid}", "label": label, "title": title,
                          "path": path, "created_at": time, "links": [l for l in related if l], "operation_id": op_id})
        return {"items": items, "has_more": len(fetched) > limit}

    def operation_detail(self, uid):
        op = self.row(ExternalOperation, uid)
        if op is None:
            raise HTTPException(404, "Operation not found.")
        data = op.reviewed_payload
        links = self.operation_links(op, data is not None)
        fields = {}
        if data is not None:
            if op.channel == "GMAIL":
                msg = data.get("message") or {}
                fields = {"Recipients": msg.get("to_recipients", []), "Subject": msg.get("subject"), "Body": msg.get("body_text")}
            else:
                from app.modules.cwi.services.calendar_service import _preview_event
                fields = {"Account": data.get("account_email"), "Calendar ID": data.get("calendar_id"),
                          "Event ID": data.get("event_id"), "Provider revision": data.get("etag")}
                for key, name in (("before", "Before"), ("after", "After")):
                    event = data.get(key)
                    fields[name] = _preview_event(event).model_dump(exclude_none=True) if event is not None else None
            deps = op.dependencies or {}
            work = deps.get("work", deps)
            for ref in work.get("facts", []):
                links.append(self.version_link(ref.get("version_id")))
            for ref in work.get("sources", []):
                links.append(self.source_link(ref.get("kind"), ref.get("id")))
            for ref in work.get("records", []):
                kind, record_id = ref.get("kind"), ref.get("id")
                if kind in ("action", "knowledge"):
                    model = ActionItem if kind == "action" else KnowledgeItem
                    if self.row(model, record_id, model.id):
                        links.append(linked(kind.title(), f"/{'actions' if kind == 'action' else 'knowledge'}/{record_id}"))
        return {"id": op.id, "status": op.status, "approved_at": op.approved_at, "completed_at": op.completed_at,
                "actor": self.user.full_name, "request_key": op.request_key if data is not None else None,
                "provider_ref": op.provider_ref if data is not None else None,
                "error_code": op.error_code, "removed": data is None, "fields": fields, "links": [link for link in links if link]}
