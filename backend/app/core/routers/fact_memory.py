"""Controlled fact review API; no client-supplied relationship classification.

The workspace endpoints require the feature flag for the current runtime mode.
Every fact read, including history and evidence, is scoped to the signed-in user.
"""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.fact_models import (
    FactEvidence, FactEvidenceLink, FactIdentity, FactProposal, FactReview,
    FactSourceSnapshot, FactVersion,
)
from app.core.models import User
from app.core.services import fact_memory_views as views
from app.core.services.fact_effective_period import version_status_sql
from app.core.services.fact_decision import MAX_DECISION_CHARS
from app.core.services.fact_extraction_contract import ResponsiblePeople, StatusValue
from app.database import get_db
from app.dependencies import get_current_user


def require_workspace_facts(settings: Settings = Depends(get_settings)) -> None:
    if not settings.fact_memory_available:
        raise HTTPException(404, "Not found.")


def require_development_facts(settings: Settings = Depends(get_settings)) -> None:
    if settings.mode != "DEVELOPMENT" or not settings.fact_memory_enabled:
        raise HTTPException(404, "Not found.")


workspace_router = APIRouter()


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    value_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    value_datetime: str | None = Field(default=None, max_length=40)
    value_status: StatusValue | None = None
    value_choice: str | None = Field(default=None, min_length=1, max_length=MAX_DECISION_CHARS)
    value_people: ResponsiblePeople | None = None
    excerpt: str = Field(min_length=1, max_length=4000)
    request_key: str = Field(min_length=1, max_length=128)


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    # Required, including explicit null for a NEW fact, to bind the review.
    expected_head_id: UUID | None
    expected_source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["APPROVE", "REJECT", "KEEP_UNRESOLVED"]
    request_key: str = Field(min_length=1, max_length=128)
    resolution_reason: str | None = Field(default=None, min_length=1, max_length=2000)


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    expected_source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    project_id: UUID
    identity_id: UUID | None = None
    confirm_alias: bool = False
    canonical_key: str | None = Field(default=None, min_length=1, max_length=160)
    occurrence_key: str = Field(default="", max_length=160)
    request_key: str = Field(min_length=1, max_length=128)


class AdviceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    expected_head_id: UUID | None
    expected_source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class CompareRequest(AdviceRequest):
    request_key: str = Field(min_length=1, max_length=128)


def _scope(model, user):
    return (model.organization_id == user.organization_id,
            model.workspace_owner_id == user.id)


def _owned(db, user, model, item_id):
    row = db.scalar(select(model).where(model.id == item_id, *_scope(model, user)))
    if row is None:
        raise HTTPException(404, "Fact record not found.")
    return row


def _fields(row, names):
    return {name: getattr(row, name) for name in names.split()}


def _proposal(row):
    return views.proposal(row)


def _version(row):
    return _fields(row, "id identity_id version_number value_json normalization_version status predecessor_id approved_by approved_at redacted_at")


def _review(row):
    # Request hashes are internal replay guards, not user-facing evidence.
    return _fields(row, "id identity_id proposal_id proposal_revision decision result_version_id detail redacted_at created_at")


def _evidence(db, user, evidence_id):
    evidence = _owned(db, user, FactEvidence, evidence_id)
    snapshot = _owned(db, user, FactSourceSnapshot, evidence.snapshot_id)
    return {
        **_fields(evidence, "id excerpt locator_json redacted_at"),
        "source": _fields(snapshot, "id source_kind source_id source_fingerprint source_title source_time captured_at available purged_at"),
    }


@workspace_router.get("/counts")
def counts(project_id: UUID | None = None, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    return views.counts(db, user, project_id)


@workspace_router.get("/memory")
def memory(view: Literal["needs_review", "current", "history"] = "needs_review",
           relationship: Literal["NEW", "SAME", "REVISION", "CONFLICT", "UNCLEAR"] | None = None,
           project_id: UUID | None = None, q: str | None = Query(None, max_length=200),
           limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return views.memory_page(db, user, view=view, relationship=relationship,
        project_id=project_id, q=q, limit=limit, offset=offset)


@workspace_router.get("/identities")
def identities(project_id: UUID, q: str | None = Query(None, max_length=200),
               fact_type: Literal["MEETING_TIME", "DEADLINE", "PROJECT_STATUS", "DECISION", "RESPONSIBLE_PERSON"] | None = None,
               limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return views.identity_page(db, user, project_id=project_id, q=q, fact_type=fact_type, limit=limit, offset=offset)


@workspace_router.get("/proposals")
def list_proposals(status: Literal["PENDING", "APPROVED", "REJECTED", "UNRESOLVED"] | None = None,
                   limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    filters = [*_scope(FactProposal, user)]
    if status is not None:
        filters.append(FactProposal.status == status)
    total = db.scalar(select(func.count()).select_from(FactProposal).where(*filters))
    rows = db.scalars(select(FactProposal).where(*filters)
        .order_by(FactProposal.created_at.desc(), FactProposal.id.desc()).limit(limit).offset(offset)).all()
    return {"items": [_proposal(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@workspace_router.get("/proposals/{proposal_id}")
def proposal_detail(proposal_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return views.proposal_detail(db, user, proposal_id)


@workspace_router.get("/identities/{identity_id}/current")
def current(identity_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _owned(db, user, FactIdentity, identity_id)
    row = db.scalar(select(FactVersion).where(*_scope(FactVersion, user),
        FactVersion.identity_id == identity_id, version_status_sql() == "CURRENT"))
    return {"current": _version(row) if row else None}


@workspace_router.get("/identities/{identity_id}/history")
def history(identity_id: UUID, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _owned(db, user, FactIdentity, identity_id)
    filters = [*_scope(FactVersion, user), FactVersion.identity_id == identity_id]
    total = db.scalar(select(func.count()).select_from(FactVersion).where(*filters))
    versions = db.scalars(select(FactVersion).where(*filters)
        .order_by(FactVersion.version_number.desc()).limit(limit).offset(offset)).all()
    return {"items": [views.version(row, user.full_name) for row in versions], "total": total, "limit": limit, "offset": offset}


@workspace_router.get("/versions/{version_id}")
def version_detail(version_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return views.version_detail(db, user, version_id)


@workspace_router.get("/versions/{version_id}/evidence")
def version_evidence(version_id: UUID, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
                     db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return views.version_evidence(db, user, version_id, limit=limit, offset=offset)


@workspace_router.get("/versions/{version_id}/reviews")
def version_reviews(version_id: UUID, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _owned(db, user, FactVersion, version_id)
    filters = [*_scope(FactReview, user), FactReview.result_version_id == version_id]
    total = db.scalar(select(func.count()).select_from(FactReview).where(*filters)) or 0
    rows = db.scalars(select(FactReview).where(*filters).order_by(FactReview.created_at, FactReview.id)
        .limit(limit).offset(offset)).all()
    return {"items": [views.review(row, user.full_name) for row in rows],
            "total": total, "limit": limit, "offset": offset}


@workspace_router.get("/proposals/{proposal_id}/reviews")
def reviews(proposal_id: UUID, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _owned(db, user, FactProposal, proposal_id)
    filters = [*_scope(FactReview, user), FactReview.proposal_id == proposal_id]
    total = db.scalar(select(func.count()).select_from(FactReview).where(*filters))
    rows = db.scalars(select(FactReview).where(*filters)
        .order_by(FactReview.created_at, FactReview.id).limit(limit).offset(offset)).all()
    return {"items": [views.review(row, user.full_name) for row in rows], "total": total, "limit": limit, "offset": offset}


@workspace_router.patch("/proposals/{proposal_id}")
def edit(proposal_id: UUID, body: EditRequest,
         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.services.fact_memory_service import FactMemoryService
    return _review(FactMemoryService(db, owner_id=user.id, org_id=user.organization_id)
        .edit(proposal_id=proposal_id, **body.model_dump()))


@workspace_router.get("/proposals/{candidate_id}/identity-suggestions")
def identity_suggestions(candidate_id: UUID, project_id: UUID,
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.services.fact_identity_matching import identity_suggestions as suggestions
    return suggestions(db, user, candidate_id, project_id)


@workspace_router.post("/proposals/{candidate_id}/resolve")
def resolve(candidate_id: UUID, body: ResolveRequest,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.services.fact_resolution_service import FactResolutionService
    result = FactResolutionService(db, owner_id=user.id, org_id=user.organization_id).resolve(
        candidate_id=candidate_id, **body.model_dump())
    return views.proposal_detail(db, user, result.id)


@workspace_router.post("/proposals/{proposal_id}/compare")
def compare(proposal_id: UUID, body: CompareRequest,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.services.fact_resolution_service import FactResolutionService
    result = FactResolutionService(db, owner_id=user.id, org_id=user.organization_id).compare(
        proposal_id=proposal_id, **body.model_dump())
    return views.proposal_detail(db, user, result.id)


@workspace_router.post("/proposals/{proposal_id}/review")
def review(proposal_id: UUID, body: ReviewRequest,
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.services.fact_memory_service import FactMemoryService
    return _review(FactMemoryService(db, owner_id=user.id, org_id=user.organization_id)
        .review(proposal_id=proposal_id, **body.model_dump()))


@workspace_router.post("/proposals/{proposal_id}/advice")
def advice(proposal_id: UUID, body: AdviceRequest, db: Session = Depends(get_db),
           user: User = Depends(get_current_user), settings: Settings = Depends(get_settings)):
    from app.core.services.fact_comparison_advice import comparison_advice
    return comparison_advice(db, user, proposal_id, body, settings)


# Retain the development router used by existing local workflow tools.
router = APIRouter(prefix="/dev/fact-memory", dependencies=[Depends(require_development_facts)])
router.include_router(workspace_router)
