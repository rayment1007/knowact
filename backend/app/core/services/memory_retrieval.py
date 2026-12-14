"""Bounded personal fact-memory context shared by AI readers.

Accepted versions, historical versions and unapproved source claims carry
different states. This contract performs no AI call and never confirms data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import re
from types import SimpleNamespace
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import String, and_, case, cast, exists, false, func, or_, select
from sqlalchemy.orm import aliased

from app.core.fact_models import FactEvidence, FactEvidenceLink, FactIdentity, FactProposal, FactSourceSnapshot, FactVersion
from app.core.models import BusinessEntity, ClassificationResult, SourceItem
from app.core.services.fact_memory_views import visible_proposals
from app.core.services.fact_effective_period import display_status, version_status_sql
from app.modules.cwi.models import CalendarSource, DocumentAsset, EmailMessageRecord, IntegrationConnection

CONTRACT_VERSION = "MEMORY_RETRIEVAL_V1"
_STOP = frozenset("a an the is are was were be been what when where which who why how do does did will would can could should please me my our your about tell show find list give need needs current currently latest confirmed accepted fact facts date dates meeting original previous old historical history source sources email emails says say said project projects status time for of on in to from and or with at this that it its i we you today now".split())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")).encode()).hexdigest()


def terms(query):
    return list(dict.fromkeys(word for word in re.findall(r"[\w-]+", query.casefold())
        if len(word) > 1 and word not in _STOP))[:12]


def relevance(columns, query):
    """SQL filter and token-hit score, before ordering/limiting any records."""
    words = terms(query)
    if not words:
        return (false() if query.strip() else and_(True)), 0
    matches = []
    for word in words:
        word = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        matches.append(or_(*(column.ilike(f"%{word}%", escape="\\") for column in columns)))
    return or_(*matches), sum(case((item, 1), else_=0) for item in matches)


def source_allowed(source_id, org_id, owner_id):
    """No source text is read until ownership/classification passes in SQL."""
    source = aliased(SourceItem)
    denied = exists(select(ClassificationResult.id).where(
        ClassificationResult.source_item_id == source.id,
        ClassificationResult.status != "REJECTED",
        or_(ClassificationResult.sensitivity == "HIGHLY_SENSITIVE", and_(
            ClassificationResult.status == "CONFIRMED", ClassificationResult.relevance != "WORK_RELATED"))))
    return exists(select(source.id).where(source.id == source_id,
        source.organization_id == org_id, source.created_by == owner_id,
        source.status != "DISMISSED", ~denied))


def source_record_allowed(kind, source_id, org_id, owner_id):
    email = exists(select(EmailMessageRecord.id).join(IntegrationConnection).where(
        EmailMessageRecord.id == source_id,
        EmailMessageRecord.organization_id == org_id, IntegrationConnection.organization_id == org_id,
        IntegrationConnection.user_id == owner_id,
        source_allowed(EmailMessageRecord.source_item_id, org_id, owner_id)))
    calendar = exists(select(CalendarSource.id).join(IntegrationConnection).where(
        CalendarSource.id == source_id, CalendarSource.organization_id == org_id,
        IntegrationConnection.organization_id == org_id, IntegrationConnection.user_id == owner_id))
    document = exists(select(DocumentAsset.id).where(DocumentAsset.id == source_id,
        DocumentAsset.organization_id == org_id, DocumentAsset.uploaded_by == owner_id,
        DocumentAsset.source_deleted.is_(False), DocumentAsset.processing_status == "INDEXED",
        DocumentAsset.sensitivity != "HIGHLY_SENSITIVE"))
    return or_(and_(kind == "source", source_allowed(source_id, org_id, owner_id)),
        and_(kind == "email", email), and_(kind == "file", document), and_(kind == "calendar", calendar))


def snapshot_allowed(org_id, owner_id, *, allow_removed=False):
    live = source_record_allowed(FactSourceSnapshot.source_kind, FactSourceSnapshot.source_id, org_id, owner_id)
    # Removed snapshots have no durable classification policy. Retained excerpts
    # remain human-readable history, but removal must never broaden AI access.
    availability = and_(FactSourceSnapshot.available.is_(True), live)
    return and_(FactSourceSnapshot.organization_id == org_id, FactSourceSnapshot.workspace_owner_id == owner_id,
        FactSourceSnapshot.purged_at.is_(None), availability)


def evidence_allowed(org_id, owner_id, *, allow_removed=False):
    return and_(FactEvidence.organization_id == org_id, FactEvidence.workspace_owner_id == owner_id,
        FactEvidence.redacted_at.is_(None), FactEvidence.excerpt.is_not(None),
        snapshot_allowed(org_id, owner_id, allow_removed=allow_removed))


def general_knowledge_allowed(org_id, owner_id):
    from app.core.models import KnowledgeItem
    from app.modules.cwi.models import SourceProposal
    excluded_origin = exists(select(SourceProposal.id).where(SourceProposal.organization_id == org_id,
        SourceProposal.user_id == owner_id, SourceProposal.result_id == KnowledgeItem.id,
        SourceProposal.target == "knowledge",
        ~source_record_allowed(SourceProposal.source_kind, SourceProposal.source_id, org_id, owner_id)))
    return and_(~excluded_origin, or_(KnowledgeItem.source_item_id.is_(None), source_allowed(KnowledgeItem.source_item_id, org_id, owner_id)))


@dataclass
class MemoryItem:
    id: UUID
    source_type: str
    title: str
    excerpt: str
    timestamp: datetime | None
    deep_link: str
    state: str
    identity_id: UUID
    project_id: UUID
    version_id: UUID | None
    proposal_id: UUID | None
    source_snapshot_id: UUID
    evidence_id: UUID
    source_fingerprint: str
    value_json: dict
    origin_key: str
    source_available: bool
    revision: int
    locator: dict = field(default_factory=dict)

    def reference(self):
        return {key: str(value) if isinstance(value, UUID) else value for key, value in {
            "identity_id": self.identity_id, "version_id": self.version_id, "proposal_id": self.proposal_id,
            "source_snapshot_id": self.source_snapshot_id, "evidence_id": self.evidence_id,
            "source_fingerprint": self.source_fingerprint, "origin_key": self.origin_key,
            "source_available": self.source_available, "state": self.state, "revision": self.revision,
            "value_hash": digest(self.value_json)}.items()}


@dataclass
class MemoryBundle:
    items: list[MemoryItem]
    warnings: list[dict]
    manifest: dict
    context_hash: str


class MemoryRetrieval:
    def __init__(self, db, org_id, owner_id):
        self.db, self.org_id, self.owner_id = db, org_id, owner_id
        self.user = SimpleNamespace(id=owner_id, organization_id=org_id)

    def _scope(self, model):
        return (model.organization_id == self.org_id, model.workspace_owner_id == self.owner_id)

    def _identities(self, query, project_id):
        query = query.join(FactIdentity, and_(FactIdentity.id == query.column_descriptions[0]["entity"].identity_id, *self._scope(FactIdentity)))
        query = query.join(BusinessEntity, and_(BusinessEntity.id == FactIdentity.project_id,
            BusinessEntity.organization_id == self.org_id, BusinessEntity.workspace_owner_id == self.owner_id))
        if project_id:
            query = query.where(FactIdentity.project_id == project_id)
        return query

    def _evidence(self, version_id):
        return self.db.execute(select(FactEvidence, FactSourceSnapshot).join(FactSourceSnapshot,
            FactSourceSnapshot.id == FactEvidence.snapshot_id).join(FactEvidenceLink,
            FactEvidenceLink.evidence_id == FactEvidence.id).where(*self._scope(FactEvidenceLink),
            FactEvidenceLink.version_id == version_id, evidence_allowed(self.org_id, self.owner_id, allow_removed=True))
            .order_by(FactEvidenceLink.created_at, FactEvidenceLink.id).limit(1)).first()

    def _item(self, row, identity, project, evidence, snapshot):
        is_version = isinstance(row, FactVersion)
        state = display_status(row) if is_version else "UNCONFIRMED"
        value = row.value_json or {}
        state_text = (value.get("status") or "").replace("_", " ").lower()
        people_text = ", ".join(value.get("people") or [])
        value_text = value.get("datetime") or value.get("date") or state_text or value.get("choice") or people_text
        if not value_text:
            value_text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        subject_prefix = {"DEADLINE": "Deadline for ", "PROJECT_STATUS": "Status of ",
            "DECISION": "Decision for ", "RESPONSIBLE_PERSON": "Responsible for "}.get(identity.fact_type, "")
        subject = subject_prefix + identity.canonical_key
        title = f"{project}: {subject}" + (f" ({identity.occurrence_key})" if identity.occurrence_key else "")
        if is_version:
            label = {"CURRENT": "Accepted current fact", "SUPERSEDED": "Previously accepted fact; superseded",
                     "EXPIRED": "Previously accepted fact; effective period ended"}[state]
        else:
            label = f"Unconfirmed source claim ({row.relationship})"
        excerpt = f"{label}. {subject} = {value_text}. Evidence: {(evidence.excerpt or '')[:800]}"
        if not snapshot.available:
            excerpt += " [Original source removed; retained approved evidence.]"
        view = "current" if state == "CURRENT" else "history" if is_version else "needs_review"
        record = "version" if is_version else "proposal"
        return MemoryItem(row.id, "FACT_VERSION" if is_version else "FACT_PROPOSAL", title, excerpt,
            row.approved_at if is_version else snapshot.source_time, f"/workspace/knowledge?memory={view}&fact={record}:{row.id}",
            state, identity.id, identity.project_id, row.id if is_version else None, None if is_version else row.id,
            snapshot.id, evidence.id, snapshot.source_fingerprint, value, snapshot.origin_key,
            snapshot.available, row.version_number if is_version else row.revision, evidence.locator_json or {})

    def _signature(self, project_id):
        # Aggregate metadata only: no unlimited content read to detect new heads,
        # edited/rejected proposals or a newly introduced unresolved warning.
        result = []
        for model, stamp in ((FactVersion, FactVersion.approved_at), (FactProposal, FactProposal.updated_at)):
            query = self._identities(select(model).where(*self._scope(model)), project_id).subquery()
            result.append(tuple(self.db.execute(select(func.count(), func.max(query.c[stamp.key]),
                func.max(query.c.redacted_at)).select_from(query)).one()))
        return digest(result)

    def retrieve(self, query="", project_id=None, mode="current", limit=12, related_ids=()):
        if mode not in {"current", "history", "source"}:
            raise ValueError("Unsupported memory mode")
        limit = max(1, min(int(limit), 30))
        if project_id is not None:
            project_id = UUID(str(project_id))
        predicate, score = relevance([FactIdentity.canonical_key, FactIdentity.occurrence_key, BusinessEntity.name], query)
        related = tuple(UUID(str(value)) for value in related_ids[:50])
        fact_match = predicate
        pending_match = predicate
        if related:
            # A relevant version can surface a conflict on the same identity.
            identities = select(FactVersion.identity_id).where(*self._scope(FactVersion), FactVersion.id.in_(related))
            fact_match = or_(predicate, FactVersion.id.in_(related))
            pending_match = or_(predicate, FactProposal.id.in_(related), FactProposal.identity_id.in_(identities))
        items = []
        if mode != "source":
            support = exists(select(FactEvidenceLink.id).join(FactEvidence, FactEvidence.id == FactEvidenceLink.evidence_id)
                .join(FactSourceSnapshot, FactSourceSnapshot.id == FactEvidence.snapshot_id).where(
                    *self._scope(FactEvidenceLink), FactEvidenceLink.version_id == FactVersion.id,
                    evidence_allowed(self.org_id, self.owner_id, allow_removed=True)))
            stmt = self._identities(select(FactVersion, FactIdentity, BusinessEntity.name).where(
                *self._scope(FactVersion), FactVersion.redacted_at.is_(None), support), project_id).where(fact_match)
            if mode == "current":
                stmt = stmt.where(version_status_sql() == "CURRENT")
            order = [FactVersion.approved_at.desc(), FactVersion.id.desc()]
            if not isinstance(score, int):
                order.insert(0, score.desc())
            for row, identity, project in self.db.execute(stmt.order_by(*order).limit(limit)):
                support_row = self._evidence(row.id)
                if support_row:
                    items.append(self._item(row, identity, project, *support_row))

        # Pending facts never become accepted context. They are separate source
        # claims for raw/source questions, or deterministic review warnings.
        pending = self._identities(select(FactProposal, FactIdentity, BusinessEntity.name, FactEvidence, FactSourceSnapshot)
            .join(FactEvidence, FactEvidence.id == FactProposal.evidence_id)
            .join(FactSourceSnapshot, FactSourceSnapshot.id == FactEvidence.snapshot_id)
            .where(*self._scope(FactProposal), FactProposal.redacted_at.is_(None),
                FactProposal.status.in_(["PENDING", "UNRESOLVED"]), visible_proposals(self.user),
                ~FactIdentity.canonical_key.startswith("candidate:"),
                evidence_allowed(self.org_id, self.owner_id)), project_id).where(pending_match)
        warning_query = pending.where(or_(FactProposal.status == "UNRESOLVED", and_(
            FactProposal.comparison_ready.is_(True), FactProposal.relationship.in_(["CONFLICT", "UNCLEAR"]))))
        warnings = []
        warning_items = []
        pending_order = [FactProposal.updated_at.desc(), FactProposal.id.desc()]
        if not isinstance(score, int):
            pending_order.insert(0, score.desc())
        for row, identity, project, evidence, snapshot in self.db.execute(warning_query.order_by(*pending_order).limit(10)):
            item = self._item(row, identity, project, evidence, snapshot)
            warning_items.append(item)
            warnings.append({"message": f"{item.title} has an unresolved {row.relationship.lower()} proposal. It has not replaced the accepted current value.",
                "identity_id": str(identity.id), "proposal_id": str(row.id), "deep_link": item.deep_link})
        if mode == "source":
            for row, identity, project, evidence, snapshot in self.db.execute(pending.order_by(*pending_order).limit(limit)):
                items.append(self._item(row, identity, project, evidence, snapshot))
        request = {"query": query[:2000], "project_id": str(project_id) if project_id else None, "mode": mode, "limit": limit}
        if related:
            request["related_ids"] = [str(value) for value in related]
        entries = {str(item.id): item.reference() for item in [*items, *warning_items]}
        manifest = {"contract_version": CONTRACT_VERSION, "org_id": str(self.org_id), "owner_id": str(self.owner_id),
            "request": request, "scope_signature": self._signature(project_id), "entries": list(entries.values())}
        return MemoryBundle(items, warnings, manifest, digest(manifest))

    def is_stale(self, manifest, *, lock_sources=False):
        if not manifest:
            return False
        if manifest.get("contract_version") != CONTRACT_VERSION or manifest.get("org_id") != str(self.org_id) or manifest.get("owner_id") != str(self.owner_id):
            return True
        request = manifest.get("request")
        if not isinstance(request, dict):
            return True
        try:
            fresh = self.retrieve(**request)
            if digest(manifest) != fresh.context_hash:
                return True
            # Exact source revisions are checked separately from accepted heads.
            # Only hashes/identifiers enter manifests; never original content.
            from app.core.services.fact_sources import read_fact_source
            for entry in manifest.get("entries", []):
                if not entry.get("source_available"):
                    continue
                snapshot = self.db.scalar(select(FactSourceSnapshot).where(*self._scope(FactSourceSnapshot),
                    FactSourceSnapshot.id == UUID(entry["source_snapshot_id"])))
                if snapshot is None:
                    return True
                live = read_fact_source(self.db, self.user, snapshot.source_kind, snapshot.source_id, lock=lock_sources)
                if live.fingerprint != snapshot.source_fingerprint:
                    return True
            return False
        except (HTTPException, ValueError, TypeError, KeyError):
            return True
