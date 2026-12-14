"""Rank possible identities and look up reviewer-approved, evidence-backed names."""
from __future__ import annotations

import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import case, exists, func, or_, select

from app.core.fact_models import FactIdentity, FactProposal, FactResolution, FactReview
from app.core.models import BusinessEntity
from app.core.services.fact_timestamps import _meeting_scope


_RESULT_LIMIT = 6
_POOL_LIMIT = 120
_STOP = {"a", "an", "the", "for", "of", "on", "and", "to"}
_VOCABULARY = {
    "uat": ("user", "acceptance", "testing"), "qa": ("quality", "assurance"),
    "db": ("database",), "ui": ("user", "interface"), "ux": ("user", "experience"),
    "kickoff": ("kick", "off"), "launch": ("release",), "delivery": ("handoff",),
    "sync": ("meeting",), "checkin": ("meeting",), "tests": ("testing",),
    "test": ("testing",), "owners": ("owner",),
}


def name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _words(name: str) -> list[str]:
    return [word for word in re.findall(r"[^\W_]+", name.casefold()) if word not in _STOP]


def _expanded(words):
    return {term for word in words for term in _VOCABULARY.get(word, (word,))}


def _scope(model, org_id, owner_id):
    return model.organization_id == org_id, model.workspace_owner_id == owner_id


def _alias_support(org_id, owner_id, alias_key):
    # APPROVED proposals keep their reviewer, evidence and active resolution.
    # Purge clears their extracted context. Other proposals using that alias
    # do not independently authorize it without an explicit reviewer decision.
    return select(FactProposal.identity_id).join(
        FactResolution, FactResolution.resolved_proposal_id == FactProposal.id
    ).join(
        FactReview, FactReview.proposal_id == FactProposal.id
    ).where(*_scope(FactProposal, org_id, owner_id), *_scope(FactResolution, org_id, owner_id),
        *_scope(FactReview, org_id, owner_id), FactReview.decision == "APPROVE",
        FactReview.redacted_at.is_(None),
        FactResolution.active.is_(True), FactProposal.status == "APPROVED",
        FactProposal.redacted_at.is_(None),
        FactProposal.extraction_context["reviewed_alias_key"].as_string() == alias_key)


def reviewed_evidence_subject(db, identity, context, normalize=name_key):
    """Return the evidence name that the reviewer may use for this identity."""
    subject = (context.get("subject") or "").strip()
    if not subject or normalize(subject) == normalize(identity.canonical_key):
        return identity.canonical_key
    if identity.fact_type == "DEADLINE" and (
        name_key(subject).removeprefix("the ") == name_key(identity.canonical_key).removeprefix("the ")
    ):
        return identity.canonical_key
    if identity.fact_type == "MEETING_TIME":
        # Extraction may return "UAT review for Release 2" while the reviewer
        # separates the same name and release into the two identity fields.
        base, occurrence = _meeting_scope(subject)
        canonical_base, _ = _meeting_scope(identity.canonical_key)
        if occurrence and base and base == canonical_base:
            return identity.canonical_key
    key = name_key(subject)
    if context.get("reviewed_alias_key") == key:
        return subject
    support = _alias_support(identity.organization_id, identity.workspace_owner_id, key)
    if db.scalar(support.where(FactProposal.identity_id == identity.id).limit(1)):
        return subject
    return None


def _rank(query_name, name, query_words, query_terms):
    if name_key(name) == name_key(query_name):
        return 1.0, "EXACT_NAME"
    words = _words(name)
    if not query_words or not words:
        return 0.0, ""
    # Acronyms are only a discovery aid. Retain semantic punctuation such as
    # C++ in exact identity and alias keys even when tokens overlap.
    initials = "".join(word[0] for word in words)
    query_initials = "".join(word[0] for word in query_words)
    if ((len(initials) >= 2 and query_words == [initials]) or
            (len(query_initials) >= 2 and words == [query_initials])):
        return .90, "ABBREVIATION"
    terms = _expanded(words)
    shared = len(terms & query_terms)
    if not shared:
        return 0.0, ""
    score = 2 * shared / (len(terms) + len(query_terms))
    return min(.88, score), "RELATED_WORDS"


def identity_suggestions(db, user, candidate_id: UUID, project_id: UUID):
    org, owner = user.organization_id, user.id
    candidate = db.scalar(select(FactProposal).where(
        *_scope(FactProposal, org, owner), FactProposal.id == candidate_id,
        FactProposal.status.in_(("PENDING", "UNRESOLVED")), FactProposal.redacted_at.is_(None)))
    if candidate is None:
        raise HTTPException(404, "Fact candidate not found.")
    context = candidate.extraction_context or {}
    if not context.get("identity_unverified"):
        raise HTTPException(422, "Select the original extracted candidate.")
    project = db.scalar(select(BusinessEntity.id).where(
        *_scope(BusinessEntity, org, owner), BusinessEntity.id == project_id,
        BusinessEntity.entity_type == "PROJECT"))
    if project is None:
        raise HTTPException(404, "Project not found.")
    kind = db.scalar(select(FactIdentity.fact_type).where(
        *_scope(FactIdentity, org, owner), FactIdentity.id == candidate.identity_id))
    name = (context.get("subject") or "").strip()
    if not name:
        return {"items": [], "restricted": False}
    alias_matches = FactIdentity.id.in_(_alias_support(org, owner, name_key(name)))
    exact_match = func.lower(FactIdentity.canonical_key) == name_key(name)
    words = _words(name)
    terms = _expanded(words)
    spellings = set(words) | terms
    spellings.update(word for word, expansion in _VOCABULARY.items() if terms.intersection(expansion))
    if len(words) > 1:
        spellings.add("".join(word[0] for word in words))
    overlap = [FactIdentity.canonical_key.ilike(f"%{term}%") for term in sorted(spellings) if term]
    direct = or_(exact_match, alias_matches)
    inactive_child = exists(select(FactResolution.id).where(
        *_scope(FactResolution, org, owner), FactResolution.resolved_proposal_id == FactProposal.id,
        FactResolution.active.is_(False)))
    supported = exists(select(FactProposal.id).where(
        *_scope(FactProposal, org, owner), FactProposal.identity_id == FactIdentity.id,
        FactProposal.redacted_at.is_(None), ~inactive_child,
        FactProposal.status.in_(("APPROVED", "PENDING", "UNRESOLVED"))))
    stmt = select(FactIdentity, alias_matches.label("is_alias")).where(
        *_scope(FactIdentity, org, owner), FactIdentity.project_id == project_id,
        FactIdentity.fact_type == kind, ~FactIdentity.canonical_key.startswith("candidate:"), supported,
    ).order_by(case((direct, 0), (or_(*overlap), 1), else_=2) if overlap else case((direct, 0), else_=1),
        FactIdentity.canonical_key, FactIdentity.occurrence_key, FactIdentity.id).limit(_POOL_LIMIT + 1)
    rows = db.execute(stmt).all()
    items = []
    for identity, is_alias in rows[:_POOL_LIMIT]:
        score, reason = _rank(name, identity.canonical_key, words, terms)
        if is_alias and reason != "EXACT_NAME":
            score, reason = .99, "REVIEWED_ALIAS"
        if score < .45:
            continue
        items.append({"id": identity.id, "canonical_key": identity.canonical_key,
            "occurrence_key": identity.occurrence_key, "fact_type": identity.fact_type,
            "reason": reason, "score": round(score, 3)})
    occurrence = name_key(context.get("occurrence") or "")
    items.sort(key=lambda row: (-row["score"], row["occurrence_key"] != occurrence,
        row["canonical_key"], row["occurrence_key"], str(row["id"])))
    return {"items": items[:_RESULT_LIMIT], "restricted": len(rows) > _POOL_LIMIT or len(items) > _RESULT_LIMIT}
