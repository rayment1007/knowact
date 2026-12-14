"""Owner-scoped, explicitly refreshed semantic index for workspace search and Copilot.

Vectors have no stored excerpts. A query can score only a matching passage from the
live, authorized corpus with the original fingerprint and embedding model.
"""
from __future__ import annotations

import hashlib
import json
import math
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import Float, String, and_, cast, delete, exists, func, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.models import KnowledgeItem, SourceItem
from app.core.services.memory_retrieval import general_knowledge_allowed, source_allowed
from app.core.services.memory_search import METADATA_FIELDS, fact_search_queries
from app.modules.cwi.models import (
    CalendarSource, DocumentAsset, DocumentChunk, EmailMessageRecord,
    IntegrationConnection, WorkspaceSearchVector,
)
from app.modules.cwi.services.embedding import FakeEmbeddingProvider, OpenAIEmbeddingProvider

PASSAGE = 3600
STEP = 3300
# Cosine similarity below this threshold is too weak to add a non-keyword hit.
MIN_SIMILARITY = 0.30
RAW_KINDS = {"email", "calendar", "note", "file"}
KINDS = RAW_KINDS | {"knowledge", "fact"}


def source_in_project(kind, source_id, org_id, owner_id, project_id):
    from app.core.fact_models import FactEvidence, FactIdentity, FactProposal, FactSourceSnapshot
    # Only a live, non-redacted evidence link can establish membership.
    return exists(select(FactIdentity.id).join(FactProposal, FactProposal.identity_id == FactIdentity.id)
        .join(FactEvidence, FactEvidence.id == FactProposal.evidence_id)
        .join(FactSourceSnapshot, FactSourceSnapshot.id == FactEvidence.snapshot_id).where(
            FactIdentity.organization_id == org_id, FactIdentity.workspace_owner_id == owner_id,
            FactIdentity.project_id == project_id, FactProposal.organization_id == org_id,
            FactProposal.workspace_owner_id == owner_id, FactProposal.redacted_at.is_(None),
            FactEvidence.organization_id == org_id, FactEvidence.workspace_owner_id == owner_id,
            FactEvidence.redacted_at.is_(None), FactSourceSnapshot.organization_id == org_id,
            FactSourceSnapshot.workspace_owner_id == owner_id, FactSourceSnapshot.available.is_(True),
            FactSourceSnapshot.purged_at.is_(None), FactSourceSnapshot.source_kind == kind,
            FactSourceSnapshot.source_id == source_id))


def _join_text(*columns):
    text = func.coalesce(columns[0], "")
    for column in columns[1:]:
        text = text + literal("\n") + func.coalesce(column, "")
    return text


def _source_selects(org, owner, kinds, project):
    def columns(kind, entry_id, item_id, title, body, status, date, path, suffix=""):
        return select(literal(kind).label("kind"), cast(entry_id, String).label("entry_id"),
            cast(item_id, String).label("item_id"), title.label("title"), body.label("body"),
            cast(status, String).label("status"), date.label("stamp"),
            literal(path).label("root"), (literal(suffix) if isinstance(suffix, str) else suffix).label("suffix"))

    def scope(kind, model):
        if project is None:
            return True
        return source_in_project(kind, model.id, org, owner, project)

    connection = (IntegrationConnection.user_id == owner, IntegrationConnection.organization_id == org)
    if "email" in kinds:
        yield columns("email", EmailMessageRecord.id, EmailMessageRecord.id, EmailMessageRecord.subject,
            _join_text(EmailMessageRecord.sender, SourceItem.content), literal("Original email"),
            EmailMessageRecord.received_at, "/emails/").select_from(EmailMessageRecord).join(IntegrationConnection).join(
                SourceItem, SourceItem.id == EmailMessageRecord.source_item_id).where(
                EmailMessageRecord.organization_id == org, *connection, source_allowed(SourceItem.id, org, owner),
                scope("email", EmailMessageRecord))
    if "note" in kinds:
        yield columns("note", SourceItem.id, SourceItem.id, SourceItem.title, SourceItem.content,
            SourceItem.status, SourceItem.received_at, "/source-inbox/").where(
                SourceItem.organization_id == org, SourceItem.created_by == owner,
                source_allowed(SourceItem.id, org, owner),
                ~exists(select(EmailMessageRecord.id).where(EmailMessageRecord.source_item_id == SourceItem.id)),
                scope("source", SourceItem))
    if "calendar" in kinds:
        yield columns("calendar", CalendarSource.id, CalendarSource.id, CalendarSource.title,
            _join_text(CalendarSource.description, CalendarSource.location, CalendarSource.starts_at, CalendarSource.ends_at),
            literal("Original event"), CalendarSource.updated_at, "/calendar-sources/").join(IntegrationConnection).where(
                CalendarSource.organization_id == org, *connection, scope("calendar", CalendarSource))
    if "file" in kinds:
        membership = True if project is None else or_(
            DocumentChunk.metadata_json["business_entity_id"].as_string() == str(project), scope("file", DocumentAsset))
        yield columns("file", DocumentChunk.id, DocumentAsset.id, DocumentAsset.filename, DocumentChunk.text,
            DocumentAsset.processing_status, DocumentAsset.created_at, "/documents/",
            literal("#chunk-") + cast(DocumentChunk.chunk_index, String)).select_from(DocumentChunk).join(DocumentAsset).where(
                DocumentAsset.organization_id == org, DocumentChunk.organization_id == org,
                DocumentAsset.uploaded_by == owner, DocumentAsset.processing_status == "INDEXED",
                DocumentAsset.source_deleted.is_(False), DocumentAsset.sensitivity != "HIGHLY_SENSITIVE", membership)
    if "knowledge" in kinds:
        yield columns("knowledge", KnowledgeItem.id, KnowledgeItem.id, KnowledgeItem.summary,
            KnowledgeItem.evidence_text, KnowledgeItem.status, KnowledgeItem.updated_at, "/knowledge/").where(
                KnowledgeItem.organization_id == org, KnowledgeItem.workspace_owner_id == owner,
                KnowledgeItem.status == "CONFIRMED", general_knowledge_allowed(org, owner),
                KnowledgeItem.business_entity_id == project if project else True)
    if "fact" in kinds:
        user = SimpleNamespace(id=owner, organization_id=org)
        for fact in fact_search_queries(user, "", ai_scope=True, project_id=project):
            row = fact.subquery().c
            yield select(literal("fact").label("kind"), row.id.label("entry_id"), row.id.label("item_id"),
                row.title, row.content.label("body"), cast(row.status, String).label("status"),
                row.updated_at.label("stamp"), row.path_root.label("root"), literal("").label("suffix"))


class EmbeddingUnavailable(Exception):
    """The provider could not embed a query or batch."""


class SemanticSearch:
    def __init__(self, db, org_id, owner_id, embeddings, settings):
        self.db, self.org, self.owner = db, org_id, owner_id
        self.embeddings = embeddings
        self.query_vector = None
        self.dim = getattr(embeddings, "dimension", settings.embedding_dimension)
        if isinstance(embeddings, FakeEmbeddingProvider):
            provider = "mock-hash-v1"
        elif isinstance(embeddings, OpenAIEmbeddingProvider):
            provider = "openai/" + settings.embedding_model
        else:
            provider = type(embeddings).__name__
        self.model = f"{provider}/{self.dim}/passages-v1"
        self.pg = db.get_bind().dialect.name == "postgresql"
        if not self.pg:
            conn = db.connection().connection.driver_connection
            conn.create_function("search_sha256", 1, lambda s: hashlib.sha256(s.encode()).hexdigest(), deterministic=True)
            conn.create_function("search_cosine", 2, _sqlite_cosine, deterministic=True)

    def _corpus(self, kinds, project=None):
        base = union_all(*_source_selects(self.org, self.owner, kinds, project)).cte("search_sources")
        # Split long email/note bodies as well as unusually large imported chunks.
        initial = select(*base.c, literal(1).label("part"))
        parts = initial.cte("search_parts", recursive=True)
        parts = parts.union_all(select(*(parts.c[name] for name in base.c.keys()), parts.c.part + 1)
            .where((parts.c.part - 1) * STEP + PASSAGE < func.length(parts.c.body)))
        passage = _join_text(func.substr(parts.c.title, 1, 1200),
            func.substr(parts.c.body, (parts.c.part - 1) * STEP + 1, PASSAGE))
        fingerprint = (func.encode(func.sha256(func.convert_to(passage, "UTF8")), "hex")
            if self.pg else func.search_sha256(passage))
        return select(*(parts.c[name] for name in ("kind","entry_id","item_id","part","title","status","stamp","root","suffix")),
            passage.label("passage"), fingerprint.label("fingerprint")).subquery()

    @property
    def _scope(self):
        v = WorkspaceSearchVector
        return and_(v.organization_id == self.org, v.owner_id == self.owner)

    def _match(self, corpus):
        v = WorkspaceSearchVector
        return and_(self._scope, v.kind == corpus.c.kind, v.entry_id == corpus.c.entry_id,
            v.part == corpus.c.part, v.fingerprint == corpus.c.fingerprint, v.model_key == self.model)

    def _vectors(self, texts):
        try:
            rows = self.embeddings.embed(texts)
        except Exception as exc:
            raise EmbeddingUnavailable("Embedding service unavailable.") from exc
        if len(rows) != len(texts) or any(len(row) != self.dim or not all(math.isfinite(n) for n in row)
                or not any(row) for row in rows):
            raise EmbeddingUnavailable("The embedding provider returned invalid vectors.")
        return rows

    def refresh(self, limit=32):
        """Maintain one bounded batch. Owner lock serializes concurrent refreshes."""
        limit = max(1, min(limit, 64))
        from app.core.services.fact_lifecycle import lock_fact_origin
        lock_fact_origin(self.db, org_id=self.org, owner_id=self.owner, origin_key="semantic-index")
        corpus = self._corpus(KINDS)
        v = WorkspaceSearchVector
        # Remove orphaned, revoked and changed passages, even when no new work exists.
        self.db.execute(delete(v).where(self._scope, ~exists(select(1).select_from(corpus)
            .where(self._match(corpus)))).execution_options(synchronize_session=False))
        stmt = select(corpus).where(~exists(select(v.entry_id).where(self._match(corpus)))).order_by(
            corpus.c.kind, corpus.c.entry_id, corpus.c.part).limit(limit + 1)
        pending = self.db.execute(stmt).mappings().all()
        batch = pending[:limit]
        if batch:
            vectors = self._vectors([row["passage"] for row in batch])
            values = [dict(organization_id=self.org, owner_id=self.owner, kind=row["kind"],
                entry_id=row["entry_id"], part=row["part"], fingerprint=row["fingerprint"],
                model_key=self.model, embedding=vector) for row, vector in zip(batch, vectors)]
            insert = pg_insert(v) if self.pg else sqlite_insert(v)
            self.db.execute(insert.values(values).on_conflict_do_nothing())
        return {"indexed": len(batch), "has_more": len(pending) > limit}

    def search(self, query, *, kinds=KINDS, project=None, limit=20):
        query = query.strip()
        if not query or not kinds:
            return []
        v = WorkspaceSearchVector
        if not self.db.scalar(select(v.entry_id).where(self._scope, v.model_key == self.model,
                v.kind.in_(kinds)).limit(1)):
            return []
        corpus = self._corpus(kinds, project)
        vector = self.query_vector = self._vectors([query])[0]
        if self.pg:
            from pgvector.sqlalchemy import Vector
            distance = v.embedding.op("<=>", return_type=Float)(literal(vector, type_=Vector(self.dim)))
            score = 1.0 - distance
        else:
            score = func.search_cosine(v.embedding, json.dumps(vector))
        # One best eligible passage per record, before applying the overall limit.
        ranked = select(corpus, score.label("score"), func.row_number().over(
            partition_by=(corpus.c.kind, corpus.c.item_id),
            order_by=(score.desc(), corpus.c.entry_id, corpus.c.part)).label("position")).join(
                v, self._match(corpus)).where(score >= MIN_SIMILARITY).subquery()
        rows = self.db.execute(select(ranked).where(ranked.c.position == 1).order_by(
            ranked.c.score.desc(), ranked.c.kind, ranked.c.item_id).limit(max(1, min(limit, 50)))).mappings()
        hits = list(rows)
        fact_ids = [row["item_id"] for row in hits if row["kind"] == "fact"]
        references = {}
        if fact_ids:
            user = SimpleNamespace(id=self.owner, organization_id=self.org)
            details = union_all(*fact_search_queries(user, "", ai_scope=True, project_id=project)).subquery()
            for fact in self.db.execute(select(details).where(details.c.id.in_(fact_ids))).mappings():
                references[fact["id"]] = {name: str(UUID(fact[name])) if name.endswith("_id") and fact[name] else fact[name]
                    for name in METADATA_FIELDS}
        items = []
        for row in hits:
            item_id = UUID(row["item_id"])
            path = row["root"] + str(item_id) + row["suffix"]
            if row["kind"] == "fact" and row["status"] == "CURRENT":
                path = path.replace("memory=history", "memory=current")
            items.append(dict(kind=row["kind"], id=str(item_id), title=row["title"], status=row["status"],
                excerpt=row["passage"][:600], updated_at=row["stamp"], path=path, **(references.get(row["item_id"], {}) if row["kind"] == "fact" else {})))
        return items


def _sqlite_cosine(left, right):
    a, b = json.loads(left), json.loads(right)
    if len(a) != len(b):
        return -1
    norm = math.sqrt(sum(x*x for x in a) * sum(y*y for y in b))
    return sum(x*y for x, y in zip(a, b)) / norm if norm else -1
