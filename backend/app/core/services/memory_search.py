"""SQL read models for explicitly labelled facts in personal workspace search.

Unlike AI retrieval, this user-facing search preserves raw sources and historic
facts. All pagination/counting remains in SQL across the combined workspace.
"""
from sqlalchemy import String, and_, case, cast, func, literal, or_, select

from app.core.fact_models import (
    FactEvidence, FactEvidenceLink, FactIdentity, FactProposal,
    FactSourceSnapshot, FactVersion,
)
from app.core.models import BusinessEntity
from app.core.services.fact_memory_views import scope, visible_proposals
from app.core.services.fact_effective_period import version_status_sql


METADATA_FIELDS = (
    "project_name", "identity_id", "version_id", "proposal_id", "evidence_id",
    "source_snapshot_id", "source_fingerprint", "source_available",
)


def fact_search_queries(user, term, *, ai_scope=False, project_id=None):
    """Return union-compatible selects for accepted history and visible proposals.

    Purged/redacted content is filtered before searching. Retained evidence from
    an ordinary removal remains discoverable with source_available=false.
    """
    pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def matches(value):
        if not term:
            return True
        return or_(*(cast(column, String).ilike(pattern, escape="\\") for column in (
            FactIdentity.canonical_key, FactIdentity.occurrence_key, BusinessEntity.name,
            case((FactIdentity.fact_type == "DEADLINE", "deadline"),
                 (FactIdentity.fact_type == "PROJECT_STATUS", "project status"),
                 (FactIdentity.fact_type == "DECISION", "decision"),
                 (FactIdentity.fact_type == "RESPONSIBLE_PERSON", "responsible person"), else_=""),
            FactSourceSnapshot.source_title, FactEvidence.excerpt, value,
        )))

    def fields(model, title, value, date, view):
        title = case(
            (FactIdentity.fact_type == "DEADLINE", literal("Deadline for ") + title),
            (FactIdentity.fact_type == "PROJECT_STATUS", literal("Status of ") + title),
            (FactIdentity.fact_type == "DECISION", literal("Decision for ") + title),
            (FactIdentity.fact_type == "RESPONSIBLE_PERSON", literal("Responsible for ") + title),
            else_=title,
        )
        return select(
            cast(model.id, String).label("id"), literal("fact").label("kind"),
            title.label("title"),
            (func.coalesce(value, "") + literal(" · ") + func.coalesce(FactEvidence.excerpt, "")).label("content"),
            (version_status_sql() if model is FactVersion else model.status).label("status"), date.label("updated_at"),
            literal(f"/workspace/knowledge?memory={view}&fact={'version' if model is FactVersion else 'proposal'}:").label("path_root"),
            BusinessEntity.name.label("project_name"), cast(FactIdentity.id, String).label("identity_id"),
            (cast(model.id, String) if model is FactVersion else literal(None, String)).label("version_id"),
            (cast(model.id, String) if model is FactProposal else literal(None, String)).label("proposal_id"),
            cast(FactEvidence.id, String).label("evidence_id"),
            cast(FactSourceSnapshot.id, String).label("source_snapshot_id"),
            FactSourceSnapshot.source_fingerprint.label("source_fingerprint"),
            FactSourceSnapshot.available.label("source_available"),
        ).select_from(model).join(FactIdentity, and_(FactIdentity.id == model.identity_id, *scope(FactIdentity, user)))\
         .join(BusinessEntity, and_(BusinessEntity.id == FactIdentity.project_id, *scope(BusinessEntity, user)))

    # One deterministic, retained evidence passage per version prevents support
    # links from duplicating records and distorting global counts/pagination.
    from app.core.services.memory_retrieval import snapshot_allowed
    live_source = snapshot_allowed(user.organization_id, user.id) if ai_scope else True
    project = FactIdentity.project_id == project_id if project_id else True
    support_id = (select(FactEvidence.id).select_from(FactEvidenceLink)
        .join(FactEvidence, and_(FactEvidence.id == FactEvidenceLink.evidence_id, *scope(FactEvidence, user)))
        .join(FactSourceSnapshot, and_(FactSourceSnapshot.id == FactEvidence.snapshot_id, *scope(FactSourceSnapshot, user)))
        .where(*scope(FactEvidenceLink, user), FactEvidenceLink.version_id == FactVersion.id,
            FactEvidence.redacted_at.is_(None), FactSourceSnapshot.purged_at.is_(None), live_source)
        .order_by(case((or_(FactEvidence.excerpt.ilike(pattern, escape="\\"),
            FactSourceSnapshot.source_title.ilike(pattern, escape="\\")), 0), else_=1),
            FactEvidenceLink.created_at, FactEvidenceLink.id).limit(1).correlate(FactVersion).scalar_subquery())
    def display_value(model):
        value = model.value_json
        # People are validated as names without commas or double quotes.
        people = func.replace(value["people"].as_string(), '", "', ", ")
        people = func.replace(people, '","', ", ")
        people = func.replace(func.replace(people, '["', ""), '"]', "")
        return func.coalesce(value["datetime"].as_string(), value["date"].as_string(),
            func.lower(func.replace(value["status"].as_string(), "_", " ")),
            value["choice"].as_string(), people)

    value = display_value(FactVersion)
    versions = (fields(FactVersion, FactIdentity.canonical_key, value, FactVersion.approved_at, "history")
        .join(FactEvidence, FactEvidence.id == support_id)
        .join(FactSourceSnapshot, and_(FactSourceSnapshot.id == FactEvidence.snapshot_id, *scope(FactSourceSnapshot, user)))
        .where(*scope(FactVersion, user), FactVersion.redacted_at.is_(None), project,
            FactVersion.status.in_(["CURRENT", "SUPERSEDED"]), matches(value)))

    value = display_value(FactProposal)
    title = case((FactIdentity.canonical_key.startswith("candidate:"),
        func.coalesce(FactProposal.extraction_context["subject"].as_string(), FactSourceSnapshot.source_title, "Fact candidate")),
        else_=FactIdentity.canonical_key)
    proposals = (fields(FactProposal, title, value, FactProposal.updated_at, "needs_review")
        .join(FactEvidence, and_(FactEvidence.id == FactProposal.evidence_id, *scope(FactEvidence, user)))
        .join(FactSourceSnapshot, and_(FactSourceSnapshot.id == FactEvidence.snapshot_id, *scope(FactSourceSnapshot, user)))
        .where(*scope(FactProposal, user), visible_proposals(user), FactProposal.redacted_at.is_(None),
            FactProposal.status.in_(["PENDING", "UNRESOLVED"]), FactEvidence.redacted_at.is_(None),
            FactSourceSnapshot.purged_at.is_(None), live_source, project, matches(value)))
    return [versions, proposals]
