"""Read-only, evidence-bound assistance requested by a fact reviewer."""
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.core.fact_models import FactEvidence, FactEvidenceLink, FactIdentity, FactProposal, FactSourceSnapshot
from app.core.services.ai_provider import AIProviderError
from app.core.services.fact_comparison_contract import ADVICE_REASONS, FactComparisonAdvice
from app.core.services.fact_memory_views import owned, scope
from app.core.services.fact_resolution_service import RULE_VERSION, FactResolutionService, active_resolution
from app.core.services.fact_sources import read_fact_source
from app.dependencies import get_ai_provider


def _stale():
    raise HTTPException(409, "Refresh and compare the matched proposal before requesting advice.")


def _read_source(db, user, evidence, snapshot):
    if evidence.redacted_at or snapshot.purged_at or not snapshot.available or not evidence.excerpt:
        raise HTTPException(409, "Source evidence is unavailable.")
    source = read_fact_source(db, user, snapshot.source_kind, snapshot.source_id, lock=False,
        acknowledge_sensitive=bool(evidence.locator_json.get("sensitive_acknowledged")))
    if (source.fingerprint != snapshot.source_fingerprint or source.origin_key != snapshot.origin_key
            or evidence.excerpt not in source.text):
        raise HTTPException(409, "The source evidence changed. Refresh the comparison.")
    return source


def _passage(source, evidence, value):
    return {"value": value, "evidence_id": str(evidence.id), "excerpt": evidence.excerpt,
        "source_time": source.source_time.isoformat() if source.source_time else None}


def _current_passage(db, user, head):
    # Use the same bounded first page of accepted evidence as the review screen.
    query = (select(FactEvidence, FactSourceSnapshot).select_from(FactEvidenceLink)
        .join(FactEvidence, FactEvidence.id == FactEvidenceLink.evidence_id)
        .join(FactSourceSnapshot, FactSourceSnapshot.id == FactEvidence.snapshot_id)
        .where(*scope(FactEvidenceLink, user), *scope(FactEvidence, user), *scope(FactSourceSnapshot, user),
            FactEvidenceLink.version_id == head.id)
        .order_by(FactEvidenceLink.created_at, FactEvidenceLink.id).limit(25))
    for evidence, snapshot in db.execute(query):
        try:
            source = _read_source(db, user, evidence, snapshot)
        except HTTPException as exc:
            if exc.status_code in {403, 404, 409}:
                continue
            raise
        return _passage(source, evidence, head.value_json)
    raise HTTPException(409, "Current-version evidence is unavailable for comparison.")


def _context(db, user, proposal_id, expected):
    service = FactResolutionService(db, owner_id=user.id, org_id=user.organization_id)
    proposal = owned(db, user, FactProposal, proposal_id)
    lineage = active_resolution(db, user.organization_id, user.id, proposal.id)
    if not lineage or not lineage.active:
        _stale()
    original = owned(db, user, FactProposal, lineage.candidate_id)
    head = service._head(proposal.identity_id)
    extraction = proposal.extraction_context or {}
    result = proposal.comparison_json or {}
    if (proposal.status not in {"PENDING", "UNRESOLVED"} or proposal.redacted_at
            or original.status not in {"PENDING", "UNRESOLVED"} or original.redacted_at
            or lineage.candidate_revision != original.revision or extraction.get("requires_revalidation")
            or not proposal.comparison_ready or result.get("rule_version") != RULE_VERSION
            or expected.expected_revision != proposal.revision or (head and head.redacted_at)
            or expected.expected_head_id != (head.id if head else None)
            or expected.expected_head_id != proposal.expected_head_id):
        _stale()
    evidence = owned(db, user, FactEvidence, proposal.evidence_id)
    snapshot = owned(db, user, FactSourceSnapshot, evidence.snapshot_id)
    if expected.expected_source_fingerprint != snapshot.source_fingerprint:
        _stale()
    source = _read_source(db, user, evidence, snapshot)
    fresh = service.assess(proposal, head, source, evidence, snapshot)
    if (fresh.pop("relationship") != proposal.relationship or fresh != result):
        _stale()
    identity = owned(db, user, FactIdentity, proposal.identity_id)
    return {"fact_type": identity.fact_type, "subject": identity.canonical_key,
        "occurrence": identity.occurrence_key, "modality": extraction.get("modality"),
        "source_context": extraction.get("source_context"), "rule_relationship": proposal.relationship,
        "rule_reason_codes": result["reason_codes"], "evidence_supported": result["evidence_supported"],
        "proposed": _passage(source, evidence, proposal.value_json),
        "current": _current_passage(db, user, head) if head else None}


def _validate_advice(output, context):
    advice = FactComparisonAdvice.model_validate(
        output.model_dump() if isinstance(output, FactComparisonAdvice) else output)
    passages = {item["evidence_id"]: item["excerpt"] for item in (context["proposed"], context["current"]) if item}
    cited = {entry.evidence_id for entry in advice.citations}
    relationship, reason = ADVICE_REASONS[advice.basis]
    if (cited != set(passages) or len(cited) != len(advice.citations)
            or any(not entry.quote.strip() or entry.quote not in passages[entry.evidence_id] for entry in advice.citations)
            or (context["current"] is None and relationship not in {"NEW", "UNCLEAR"})
            or (context["current"] is not None and relationship == "NEW")
            or (not context["evidence_supported"] and relationship != "UNCLEAR")):
        raise ValueError("Invalid advice references or relationship")
    return relationship, reason, [entry.model_dump() for entry in advice.citations]


def comparison_advice(db, user, proposal_id, expected, settings):
    context = _context(db, user, proposal_id, expected)
    if settings.ai_provider == "llm" and not settings.llm_api_key:
        raise HTTPException(503, "The comparison provider is unavailable. Retry when it is configured.")
    try:
        output = get_ai_provider(settings).advise_fact_comparison(context)
        relationship, reason, citations = _validate_advice(output, context)
    except (AIProviderError, ValidationError, ValueError) as exc:
        raise HTTPException(503, "Evidence-backed comparison advice is unavailable. You can retry.") from exc

    # A provider response can arrive after a source edit, expiry, rematch or head replacement.
    db.expire_all()
    if _context(db, user, proposal_id, expected) != context:
        _stale()
    return {"relationship": relationship, "rule_relationship": context["rule_relationship"],
        "agrees_with_rules": relationship == context["rule_relationship"], "reason": reason,
        "citations": citations, "provider": settings.ai_provider, "proposal_revision": expected.expected_revision,
        "head_id": expected.expected_head_id, "source_fingerprint": expected.expected_source_fingerprint}
