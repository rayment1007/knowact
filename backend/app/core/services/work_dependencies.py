"""Exact, content-free provenance for work that awaits human confirmation."""
from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from app.core.fact_models import FactEvidence, FactEvidenceLink, FactIdentity, FactSourceSnapshot, FactVersion
from app.core.models import ActionItem, Brief, BusinessEntity, DecisionRecord, KnowledgeItem
from app.core.ownership import scope_owned_select
from app.core.services.fact_effective_period import version_status_sql
from app.core.services.fact_lifecycle import lock_fact_origin
from app.core.services.fact_sources import read_fact_source
from app.core.services.memory_retrieval import digest, evidence_allowed, general_knowledge_allowed
from app.modules.cwi.models import SourceProposal


CONTRACT = "WORK_DEPENDENCIES_V1"
STALE = "The evidence or source changed. Review the current facts and source before continuing."

# Only values that can influence a suggestion or identify its provenance are hashed.
RECORDS = {
    "knowledge": (KnowledgeItem, ("summary", "key_points", "evidence_text", "status", "business_entity_id", "source_item_id")),
    "action": (ActionItem, ("title", "description", "due_date", "status", "owner_id", "evidence_text", "business_entity_id", "knowledge_item_id", "dependency_manifest")),
    "decision": (DecisionRecord, ("title", "decision", "rationale", "evidence_text", "business_entity_id", "decided_at")),
    "brief": (Brief, ("scope", "scope_ref_id", "content")),
    "client": (BusinessEntity, ("name", "entity_type", "description", "attributes")),
}


def _ids(values):
    return sorted({str(UUID(str(value))) for value in values})


def _pairs(values):
    return sorted({(kind, str(UUID(str(value)))) for kind, value in values})


def references(manifest):
    if not manifest:
        return []
    refs = [dict(kind="source", id=row["id"], source_kind=row["kind"]) for row in manifest["sources"]]
    refs.extend(dict(kind=row["kind"], id=row["id"]) for row in manifest["records"])
    refs.extend(dict(kind="fact", id=row["identity_id"], version_id=row["version_id"],
                     evidence_id=row["evidence_id"]) for row in manifest["facts"])
    return refs


class WorkDependencies:
    def __init__(self, db, org_id, owner_id):
        self.db, self.org_id, self.owner_id = db, org_id, owner_id
        self.user = SimpleNamespace(id=owner_id, organization_id=org_id)

    def _scope(self, model):
        return model.organization_id == self.org_id, model.workspace_owner_id == self.owner_id

    def _record(self, kind, uid, lock):
        if kind not in RECORDS:
            raise HTTPException(409, STALE)
        model, fields = RECORDS[kind]
        stmt = scope_owned_select(select(model), model, self.org_id, self.owner_id).where(model.id == UUID(uid))
        if kind == "knowledge":
            stmt = stmt.where(model.status == "CONFIRMED", general_knowledge_allowed(self.org_id, self.owner_id))
        if kind == "client":
            stmt = stmt.where(model.entity_type == "CLIENT")
        if lock:
            stmt = stmt.with_for_update(of=model)
        row = self.db.scalar(stmt.execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(409, STALE)
        if kind == "action" and row.dependency_manifest and self.is_stale(row.dependency_manifest, lock=lock):
            raise HTTPException(409, "Review the source action against its current dependencies first.")
        return row, digest([getattr(row, field) for field in fields])

    def _knowledge_origins(self, row):
        stmt = select(SourceProposal.source_kind, SourceProposal.source_id).where(
            SourceProposal.organization_id == self.org_id, SourceProposal.user_id == self.owner_id,
            SourceProposal.target == "knowledge", SourceProposal.status == "APPROVED", SourceProposal.result_id == row.id)
        origins = list(self.db.execute(stmt))
        if row.source_item_id:
            origins.append(("source", row.source_item_id))
        return origins

    def _source(self, kind, uid, acknowledged, lock):
        live = read_fact_source(self.db, self.user, kind, UUID(uid), lock=lock, acknowledge_sensitive=acknowledged)
        purged = select(FactSourceSnapshot.id).where(*self._scope(FactSourceSnapshot),
            FactSourceSnapshot.origin_key == live.origin_key, FactSourceSnapshot.purged_at.is_not(None)).limit(1)
        if self.db.scalar(purged):
            raise HTTPException(409, STALE)
        return live

    def _identities_for_sources(self, origin_keys, project_id):
        if not origin_keys:
            return []
        stmt = select(FactIdentity.id).join(FactVersion, FactVersion.identity_id == FactIdentity.id
            ).join(FactEvidenceLink, FactEvidenceLink.version_id == FactVersion.id
            ).join(FactEvidence, FactEvidence.id == FactEvidenceLink.evidence_id
            ).join(FactSourceSnapshot, FactSourceSnapshot.id == FactEvidence.snapshot_id).where(
                *self._scope(FactIdentity), *self._scope(FactVersion), *self._scope(FactEvidenceLink),
                evidence_allowed(self.org_id, self.owner_id), FactSourceSnapshot.origin_key.in_(origin_keys),
                FactVersion.redacted_at.is_(None))
        if project_id:
            stmt = stmt.where(FactIdentity.project_id == UUID(project_id))
        return list(self.db.scalars(stmt.distinct()))

    def _fact(self, uid, seed, live_sources, lock):
        stmt = select(FactIdentity, FactVersion).join(FactVersion, FactVersion.identity_id == FactIdentity.id).where(
            *self._scope(FactIdentity), *self._scope(FactVersion), FactIdentity.id == UUID(uid),
            version_status_sql() == "CURRENT", FactVersion.redacted_at.is_(None))
        if seed["project_id"]:
            stmt = stmt.where(FactIdentity.project_id == UUID(seed["project_id"]))
        row = self.db.execute(stmt.execution_options(populate_existing=True)).first()
        if row is None:
            raise HTTPException(409, STALE)
        identity, version = row
        supports = select(FactEvidence, FactSourceSnapshot).join(FactSourceSnapshot,
            FactSourceSnapshot.id == FactEvidence.snapshot_id).join(FactEvidenceLink,
            FactEvidenceLink.evidence_id == FactEvidence.id).where(*self._scope(FactEvidenceLink),
            FactEvidenceLink.version_id == version.id, evidence_allowed(self.org_id, self.owner_id)).order_by(
                FactEvidenceLink.created_at, FactEvidenceLink.id)
        for evidence, snapshot in self.db.execute(supports.execution_options(populate_existing=True)):
            key = (snapshot.source_kind, str(snapshot.source_id))
            live = live_sources.get(key)
            if live is None:
                try:
                    live = self._source(*key, False, lock)
                except HTTPException as error:
                    if error.status_code not in (404, 409):
                        raise
                    continue
                live_sources[key] = live
            if live.fingerprint == snapshot.source_fingerprint:
                ref = dict(identity_id=uid, version_id=str(version.id), evidence_id=str(evidence.id),
                           snapshot_id=str(snapshot.id), origin_key=live.origin_key, fingerprint=live.fingerprint)
                label = f"{identity.fact_type.replace('_', ' ').title()} · {identity.canonical_key}"
                return ref, dict(identity_id=uid, version_id=str(version.id), evidence_id=str(evidence.id),
                                 label=label, value=version.value_json)
        raise HTTPException(409, STALE)

    def _build(self, seed, lock=False):
        project_id = seed["project_id"]
        if project_id and not self.db.scalar(scope_owned_select(select(BusinessEntity.id), BusinessEntity,
                self.org_id, self.owner_id).where(BusinessEntity.id == UUID(project_id))):
            raise HTTPException(404, "Project not found.")
        records, sources, facts, details, values = [], [], [], [], []
        origins = list(seed["sources"])
        record_queue = list(seed["records"])
        seen_records = set()
        while record_queue:
            kind, uid = record_queue.pop(0)
            if (kind, uid) in seen_records:
                continue
            seen_records.add((kind, uid))
            row, fingerprint = self._record(kind, uid, lock)
            records.append(dict(kind=kind, id=uid, fingerprint=fingerprint))
            if kind == "knowledge":
                origins.extend(self._knowledge_origins(row))
            if kind == "action" and row.knowledge_item_id:
                record_queue.append(("knowledge", str(row.knowledge_item_id)))
            title = getattr(row, "title", None) or getattr(row, "summary", None) or getattr(row, "name", None) or "Brief"
            excerpt = getattr(row, "decision", None) or getattr(row, "description", None) or getattr(row, "summary", None)
            details.append(dict(kind=kind, id=uid, title=title[:300], excerpt=(excerpt or "")[:800]))

        live_sources = {}
        for kind, uid in _pairs(origins):
            ack = seed["acknowledge_sensitive"] and [kind, uid] in seed["sources"]
            live = self._source(kind, uid, ack, lock)
            key = (live.kind, str(live.source_id))
            if key in live_sources:
                continue
            live_sources[key] = live
            sources.append(dict(kind=live.kind, id=key[1], origin_key=live.origin_key, fingerprint=live.fingerprint))
            details.append(dict(kind=live.kind, id=key[1], title=live.title, excerpt=live.text[:800]))
        identities = list(seed["identities"])
        if seed.get("include_source_facts", True):
            identities.extend(self._identities_for_sources([row["origin_key"] for row in sources], project_id))
        identity_ids = _ids(identities)
        for uid in identity_ids:
            ref, value = self._fact(uid, seed, live_sources, lock)
            facts.append(ref)
            values.append(value)
        manifest = dict(contract=CONTRACT, org_id=str(self.org_id), owner_id=str(self.owner_id), seed=seed,
                        sources=sorted(sources, key=lambda row: (row["kind"], row["id"])),
                        records=sorted(records, key=lambda row: (row["kind"], row["id"])), facts=facts)
        return manifest, dict(facts=values, sources=details)

    def capture(self, *, sources=(), records=(), version_ids=(), project_id=None, acknowledge_sensitive=False,
                include_source_facts=True):
        version_ids = _ids(version_ids)
        identities = []
        if version_ids:
            rows = self.db.execute(select(FactVersion.id, FactVersion.identity_id).where(*self._scope(FactVersion),
                FactVersion.id.in_([UUID(uid) for uid in version_ids]), version_status_sql() == "CURRENT",
                FactVersion.redacted_at.is_(None))).all()
            if len(rows) != len(version_ids):
                raise HTTPException(409, STALE)
            identities = _ids(row.identity_id for row in rows)
        seed = dict(sources=[list(row) for row in _pairs(sources)], records=[list(row) for row in _pairs(records)],
                    identities=identities, project_id=str(project_id) if project_id else None,
                    acknowledge_sensitive=bool(acknowledge_sensitive))
        # Existing manifests retain their exact seed and review token. Imported Gmail task
        # suggestions use only the email text; no accepted facts were used or shown.
        if not include_source_facts:
            seed["include_source_facts"] = False
        manifest, _ = self._build(seed)
        captured = {row["version_id"] for row in manifest["facts"]}
        if not captured.issuperset(version_ids):
            raise HTTPException(409, STALE)
        return manifest

    def _locked(self, manifests):
        origins = sorted({row["origin_key"] for manifest in manifests for key in ("sources", "facts") for row in manifest[key]})
        for origin in origins:
            lock_fact_origin(self.db, org_id=self.org_id, owner_id=self.owner_id, origin_key=origin)
        identities = _ids(row["identity_id"] for manifest in manifests for row in manifest["facts"])
        if identities:
            list(self.db.scalars(select(FactIdentity.id).where(*self._scope(FactIdentity),
                FactIdentity.id.in_([UUID(uid) for uid in identities])).order_by(FactIdentity.id).with_for_update()))

    def refresh(self, original, *, lock=False):
        if original.get("contract") != CONTRACT or (original.get("org_id"), original.get("owner_id")) != (
                str(self.org_id), str(self.owner_id)):
            raise HTTPException(409, STALE)
        seed = original["seed"]
        latest, details = self._build(seed)
        if lock:
            self._locked((original, latest))
            locked, details = self._build(seed, lock=True)
            if locked != latest:
                raise HTTPException(409, STALE)
        # Never silently accept a disappeared/redacted dependency by omitting it.
        if not {r["identity_id"] for r in latest["facts"]}.issuperset(r["identity_id"] for r in original["facts"]):
            raise HTTPException(409, STALE)
        if not {(r["kind"], r["id"]) for r in latest["sources"]}.issuperset(
                (r["kind"], r["id"]) for r in original["sources"]):
            raise HTTPException(409, STALE)
        return latest, details

    def is_stale(self, manifest, *, lock=False):
        if manifest is None:
            return False
        try:
            fresh, _ = self.refresh(manifest, lock=lock)
            return fresh != manifest
        except (HTTPException, ValueError, KeyError, TypeError):
            return True

    def require_fresh(self, manifest):
        if self.is_stale(manifest, lock=True):
            raise HTTPException(409, STALE)
