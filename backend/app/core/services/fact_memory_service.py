"""Human-reviewed atomic memory. No extraction, provider write or implicit approval.

Phase 2 accepts controlled date candidates through Python only. Comparison is
server-side preparation, not a client-supplied permission to replace history.
The caller owns the outer transaction; each mutation has a rollback savepoint.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timezone
import hashlib
import json
import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.fact_models import (
    FactEvidence, FactEvidenceLink, FactIdentity, FactProposal, FactReview,
    FactSourceSnapshot, FactVersion,
)
from app.core.models import BusinessEntity, User
from app.core.services.audit_service import AuditService
from app.core.services.fact_lifecycle import lock_fact_origin
from app.core.services.fact_decision import (
    MAX_DECISION_CHARS, decision_attribution_reason, decision_excerpt_has_choice,
    decision_subject_key, normalize_decision_choice,
)
from app.core.services.fact_evidence_attribution import date_fact_attribution_reason, rescheduled_meeting
from app.core.services.fact_effective_period import MESSAGES as PERIOD_MESSAGES, period_problem, source_bounds
from app.core.services.fact_modality import evidence_modality
from app.core.services.fact_occurrence import occurrence_review_reason
from app.core.services.fact_project_status import status_attribution_reason, status_excerpt_has_value, status_subject_key
from app.core.services.fact_responsible_person import (
    normalize_responsible_people, responsible_person_attribution_reason,
    responsible_person_excerpt_has_people, responsible_person_subject_key,
)
from app.core.services.fact_source_context import evidence_source_context
from app.core.services.fact_sources import read_fact_source
from app.core.services.fact_timestamps import (
    canonical_datetime, date_has_clock, datetime_attribution_reason, datetime_change_matches,
    datetime_occurrence_evidence, timestamp_in_excerpt,
)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), default=str).encode()).hexdigest()


def _fail(message):
    raise HTTPException(409, message)


def _date_value(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise HTTPException(422, "A complete ISO date (YYYY-MM-DD) is required.")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, "The date is invalid.") from None
    return {"date": value, "precision": "DATE"}


FACT_VALUE_FIELDS = {
    "MEETING_TIME": "date", "DEADLINE": "date", "PROJECT_STATUS": "status",
    "DECISION": "choice", "RESPONSIBLE_PERSON": "people",
}
DATE_FACT_TYPES = {"MEETING_TIME", "DEADLINE"}
SCOPED_SUBJECT_KEYS = {
    "PROJECT_STATUS": status_subject_key, "DECISION": decision_subject_key,
    "RESPONSIBLE_PERSON": responsible_person_subject_key,
}


def _fact_value(value_date, value_status, value_choice, value_people, value_datetime):
    if sum(value is not None for value in (value_date, value_status, value_choice, value_people, value_datetime)) != 1:
        raise HTTPException(422, "Provide exactly one value for the selected fact type.")
    if value_datetime is not None:
        timestamp = canonical_datetime(value_datetime)
        if timestamp is None:
            raise HTTPException(422, "A complete timestamp with an explicit UTC offset is required.")
        return {"datetime": timestamp, "precision": "DATETIME"}
    if value_date is not None:
        return _date_value(value_date)
    if value_status is not None:
        if value_status not in ("NOT_STARTED", "IN_PROGRESS", "BLOCKED", "COMPLETED"):
            raise HTTPException(422, "Choose a supported project status.")
        return {"status": value_status}
    if value_people is not None:
        people = normalize_responsible_people(value_people)
        if people is None:
            raise HTTPException(422, "Enter distinct names for the people responsible.")
        return {"people": people}
    if not isinstance(value_choice, str) or len(value_choice) > MAX_DECISION_CHARS:
        raise HTTPException(422, "Enter a decision choice within the allowed length.")
    choice = normalize_decision_choice(value_choice)
    if not choice:
        raise HTTPException(422, "Enter the selected choice.")
    return {"choice": choice}


def _check_value_type(value, fact_type):
    field = FACT_VALUE_FIELDS.get(fact_type)
    if field == "date" and isinstance(value, dict) and "datetime" in value:
        field = "datetime"
    if field is None or not isinstance(value, dict) or set(value).intersection(
            {*FACT_VALUE_FIELDS.values(), "datetime"}) != {field}:
        raise HTTPException(422, "The value must match the selected fact type.")


def scoped_attribution_reason(fact_type, source, excerpt, value, subject):
    if fact_type == "PROJECT_STATUS":
        return status_attribution_reason(source.text, excerpt, value.get("status"), subject, kind=source.kind)
    if fact_type == "DECISION":
        return decision_attribution_reason(source.text, excerpt, value.get("choice"), subject, kind=source.kind)
    if fact_type == "RESPONSIBLE_PERSON":
        return responsible_person_attribution_reason(
            source.text, excerpt, value.get("people"), subject, kind=source.kind)
    raise ValueError("Expected a scoped project fact")


def _date_pattern(value):
    d = date.fromisoformat(value["date"])
    months = ("January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December")
    month = months[d.month - 1]
    month_pattern = f"(?:{month}|{month[:3]})"
    return (rf"(?:{re.escape(d.isoformat())}|0?{d.day}\s+{month_pattern}\s+{d.year}"
            rf"|{month_pattern}\s+0?{d.day},?\s+{d.year})")


def temporal_change_matches(excerpt, previous, current):
    if "datetime" in previous or "datetime" in current:
        return datetime_change_matches(excerpt, previous.get("datetime"), current.get("datetime"))
    scheduled = rescheduled_meeting(excerpt)
    if scheduled:
        return bool(re.fullmatch(_date_pattern(previous), scheduled["old"], re.I)
                    and re.fullmatch(_date_pattern(current), scheduled["new"], re.I))
    return bool(re.search(r"\b(?:rescheduled|moved|changed)\s+from\s+" + _date_pattern(previous)
        + r"\s+to\s+" + _date_pattern(current) + r"(?!\w)", excerpt, re.I))


def temporal_attribution_reason(fact_type, source, excerpt, value, subject):
    if "datetime" in value:
        return datetime_attribution_reason(
            source.text, excerpt, value["datetime"], subject, kind=source.kind, fact_type=fact_type)
    if date_has_clock(source.text, excerpt, value["date"], kind=source.kind):
        return "TIME_PRECISION_UNSUPPORTED"
    return date_fact_attribution_reason(
        source.text, excerpt, value["date"], subject, kind=source.kind, fact_type=fact_type)


def temporal_occurrence_evidence(source, excerpt, value):
    if "datetime" in value:
        return datetime_occurrence_evidence(source.text, excerpt, value["datetime"])
    return source.text, excerpt, value["date"]


def _time(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


class FactMemoryService:
    def __init__(self, db, *, owner_id: UUID, org_id: UUID):
        self.db, self.owner_id, self.org_id = db, owner_id, org_id
        if not isinstance(owner_id, UUID) or not isinstance(org_id, UUID):
            raise ValueError("An explicit organization and workspace owner are required.")
        self.user = db.scalar(select(User).where(User.id == owner_id, User.organization_id == org_id))
        if self.user is None:
            raise HTTPException(404, "Workspace not found.")

    def _scope(self, model):
        return select(model).where(model.organization_id == self.org_id,
            model.workspace_owner_id == self.owner_id)

    def _get(self, model, item_id, *, lock=False):
        query = self._scope(model).where(model.id == item_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        item = self.db.scalar(query)
        if item is None:
            raise HTTPException(404, "Fact record not found.")
        return item

    @contextmanager
    def _mutation(self):
        try:
            with self.db.begin_nested():
                yield
                self.db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "The fact changed during review. Reload it and try again.") from exc

    def _head(self, identity_id):
        return self.db.scalar(self._scope(FactVersion).where(
            FactVersion.identity_id == identity_id, FactVersion.status == "CURRENT"
        ).execution_options(populate_existing=True))

    def _locked_proposal(self, proposal_id):
        # A source-origin advisory lock also serializes purge versus new
        # proposals on different identities. Discover it without row locks.
        peek = self._get(FactProposal, proposal_id)
        evidence = self._get(FactEvidence, peek.evidence_id)
        snapshot = self._get(FactSourceSnapshot, evidence.snapshot_id)
        lock_fact_origin(self.db, org_id=self.org_id, owner_id=self.owner_id,
            origin_key=snapshot.origin_key)
        self._get(FactIdentity, peek.identity_id, lock=True)
        proposal = self._get(FactProposal, proposal_id, lock=True)
        # Another edit may have changed the quote, but cannot change its origin.
        return proposal

    @staticmethod
    def _editable(proposal, revision):
        if proposal.redacted_at is not None:
            _fail("This proposal's evidence was deleted.")
        if proposal.status not in {"PENDING", "UNRESOLVED"}:
            _fail("This proposal has already been reviewed.")
        if proposal.revision != revision:
            _fail("This proposal was edited. Reload before reviewing.")

    def _fresh_source(self, proposal, expected_fingerprint=None):
        evidence = self._get(FactEvidence, proposal.evidence_id)
        snapshot = self._get(FactSourceSnapshot, evidence.snapshot_id)
        self.db.refresh(snapshot)
        self.db.refresh(evidence)
        if not snapshot.available or snapshot.purged_at or evidence.redacted_at:
            _fail("The original source is unavailable. Select a fresh source before reviewing.")
        if expected_fingerprint is not None and expected_fingerprint != snapshot.source_fingerprint:
            _fail("The displayed source revision is stale.")
        try:
            source = read_fact_source(self.db, self.user, snapshot.source_kind,
                snapshot.source_id, lock=True,
                acknowledge_sensitive=bool(evidence.locator_json.get("sensitive_acknowledged")))
        except HTTPException as exc:
            if exc.status_code == 404:
                _fail("The original source was removed. Select a fresh source before reviewing.")
            raise
        if source.fingerprint != snapshot.source_fingerprint or source.origin_key != snapshot.origin_key:
            _fail("The source changed. Extract and review a fresh proposal.")
        return source, evidence, snapshot

    @staticmethod
    def _quote(source, excerpt, value):
        if not isinstance(excerpt, str) or not 1 <= len(excerpt.strip()) <= 4000:
            raise HTTPException(422, "Choose an evidence passage of 1 to 4,000 characters.")
        start = source.text.find(excerpt)
        if start < 0:
            raise HTTPException(422, "Evidence must be an exact passage from this source.")
        if "status" in value:
            if not status_excerpt_has_value(excerpt, value["status"]):
                raise HTTPException(422, "The evidence must state the proposed status and its scope.")
        elif "choice" in value:
            if not decision_excerpt_has_choice(excerpt, value["choice"]):
                raise HTTPException(422, "The evidence must contain the proposed choice.")
        elif "people" in value:
            if not responsible_person_excerpt_has_people(excerpt, value["people"]):
                raise HTTPException(422, "The evidence must contain all proposed names.")
        elif "datetime" in value:
            if not timestamp_in_excerpt(excerpt, value["datetime"]):
                raise HTTPException(422, "The evidence must contain the complete timestamp and time zone.")
        elif re.search(r"(?<!\w)" + _date_pattern(value) + r"(?!\w)", excerpt, re.I) is None:
            raise HTTPException(422, "The evidence must contain the complete proposed date.")
        # This proves location and date presence, not semantic entailment.
        # Semantic/modality classification belongs to the next phase.
        return start

    def _evidence(self, source, excerpt, value, acknowledge_sensitive=False):
        start = self._quote(source, excerpt, value)
        snapshot = self.db.scalar(self._scope(FactSourceSnapshot).where(
            FactSourceSnapshot.source_kind == source.kind,
            FactSourceSnapshot.source_id == source.source_id,
            FactSourceSnapshot.source_fingerprint == source.fingerprint))
        if snapshot is None:
            snapshot = FactSourceSnapshot(organization_id=self.org_id, workspace_owner_id=self.owner_id,
                source_kind=source.kind, source_id=source.source_id, origin_key=source.origin_key,
                source_fingerprint=source.fingerprint, source_title=source.title,
                source_time=source.source_time, available=True)
            self.db.add(snapshot)
            self.db.flush()
        elif snapshot.purged_at or not snapshot.available:
            _fail("This source revision was removed. Import it again before making a new proposal.")
        quote_hash = _hash(excerpt)
        evidence = self.db.scalar(self._scope(FactEvidence).where(
            FactEvidence.snapshot_id == snapshot.id, FactEvidence.excerpt_hash == quote_hash))
        if evidence is None:
            evidence = FactEvidence(organization_id=self.org_id, workspace_owner_id=self.owner_id,
                snapshot_id=snapshot.id, excerpt=excerpt, excerpt_hash=quote_hash,
                locator_json={**source.locator, "start": start, "end": start + len(excerpt),
                    "sensitive_acknowledged": acknowledge_sensitive})
            self.db.add(evidence)
            self.db.flush()
        elif evidence.redacted_at:
            _fail("This evidence was deleted. Select a fresh source.")
        elif acknowledge_sensitive and not evidence.locator_json.get("sensitive_acknowledged"):
            evidence.locator_json = {**evidence.locator_json, "sensitive_acknowledged": True}
        return evidence

    def propose(self, *, project_id, canonical_key, source_kind, source_id,
                excerpt, value_date=None, value_status=None, value_choice=None, value_people=None,
                occurrence_key="", acknowledge_sensitive=False, fact_type="MEETING_TIME", value_datetime=None):
        """Internal controlled-candidate entry; creates no accepted knowledge."""
        value = _fact_value(value_date, value_status, value_choice, value_people, value_datetime)
        _check_value_type(value, fact_type)
        if fact_type != "MEETING_TIME" and occurrence_key:
            raise HTTPException(422, "Use the named scope as the fact identity.")
        if not isinstance(canonical_key, str) or not canonical_key.strip() or len(canonical_key) > 160:
            raise HTTPException(422, "Choose an explicit fact identity within this project.")
        if not isinstance(occurrence_key, str) or len(occurrence_key) > 160:
            raise HTTPException(422, "Invalid occurrence identity.")
        key, occurrence = canonical_key.strip().casefold(), occurrence_key.strip().casefold()
        if fact_type in SCOPED_SUBJECT_KEYS and not key.startswith("candidate:"):
            key = SCOPED_SUBJECT_KEYS[fact_type](canonical_key)
        if not key or len(key) > 160 or len(occurrence) > 160:
            raise HTTPException(422, "The normalized fact identity is too long.")
        with self._mutation():
            source = read_fact_source(self.db, self.user, source_kind, source_id, lock=False,
                acknowledge_sensitive=acknowledge_sensitive)
            lock_fact_origin(self.db, org_id=self.org_id, owner_id=self.owner_id, origin_key=source.origin_key)
            project = self.db.scalar(select(BusinessEntity).where(BusinessEntity.id == project_id,
                BusinessEntity.organization_id == self.org_id, BusinessEntity.workspace_owner_id == self.owner_id
            ).with_for_update().execution_options(populate_existing=True))
            if project is None:
                raise HTTPException(404, "Project not found.")
            if project.entity_type != "PROJECT":
                raise HTTPException(422, "Structured facts require an explicitly selected project.")
            identity = self.db.scalar(self._scope(FactIdentity).where(
                FactIdentity.project_id == project.id, FactIdentity.fact_type == fact_type,
                FactIdentity.canonical_key == key, FactIdentity.occurrence_key == occurrence).with_for_update())
            if identity is None:
                identity = FactIdentity(organization_id=self.org_id, workspace_owner_id=self.owner_id,
                    project_id=project.id, fact_type=fact_type, canonical_key=key, occurrence_key=occurrence)
                self.db.add(identity)
                self.db.flush()
            fresh = read_fact_source(self.db, self.user, source.kind, source.source_id, lock=True,
                acknowledge_sensitive=acknowledge_sensitive)
            if fresh.fingerprint != source.fingerprint or fresh.origin_key != source.origin_key:
                _fail("The source changed while preparing evidence. Try again.")
            evidence = self._evidence(fresh, excerpt, value, acknowledge_sensitive)
            value = {**value, **(source_bounds(fresh.text, excerpt, kind=fresh.kind) or {})}
            candidates = self.db.scalars(self._scope(FactProposal).where(
                FactProposal.identity_id == identity.id, FactProposal.evidence_id == evidence.id,
                FactProposal.status.in_(["PENDING", "UNRESOLVED"])))
            for existing in candidates:
                if existing.value_json == value and existing.redacted_at is None:
                    return existing
            head = self._head(identity.id)
            proposal = FactProposal(organization_id=self.org_id, workspace_owner_id=self.owner_id,
                identity_id=identity.id, evidence_id=evidence.id, value_json=value,
                revision=1, relationship="UNCLEAR", comparison_ready=False,
                expected_head_id=head.id if head else None, status="PENDING")
            self.db.add(proposal)
            self.db.flush()
            return proposal

    @staticmethod
    def _check_head(head, expected_head_id):
        if (head.id if head else None) != expected_head_id:
            _fail("The accepted fact changed. Compare against its current version again.")
        if head and head.redacted_at:
            _fail("The current fact's evidence was deleted. Resolve it before replacing it.")

    def _supported(self, proposal, head, source, evidence, snapshot, relationship):
        context = proposal.extraction_context or {}
        problem = period_problem(source.text, evidence.excerpt, proposal.value_json, kind=source.kind)
        if problem:
            _fail(PERIOD_MESSAGES[problem])
        if context.get("identity_unverified") or context.get("requires_revalidation"):
            _fail("Confirm this candidate's identity and evidence before comparing or approving it.")
        if context and (context.get("modality") != "ASSERTION" or context.get("source_context") != "DIRECT"):
            _fail("This candidate's statement needs clarification before approval.")
        if evidence_source_context(source.text, evidence.excerpt or "") != "DIRECT":
            _fail("Quoted, forwarded or ambiguous source text needs a fresh direct assertion before approval.")
        identity = self._get(FactIdentity, proposal.identity_id)
        _check_value_type(proposal.value_json, identity.fact_type)
        if identity.fact_type in SCOPED_SUBJECT_KEYS:
            if identity.occurrence_key or scoped_attribution_reason(
                    identity.fact_type, source, evidence.excerpt or "", proposal.value_json, identity.canonical_key):
                _fail("Choose evidence that directly supports the proposed value for the selected scope.")
        else:
            value = proposal.value_json
            quote = evidence.excerpt or ""
            subject = identity.canonical_key if identity.fact_type == "DEADLINE" or "datetime" in value else (
                context.get("subject") or identity.canonical_key)
            if temporal_attribution_reason(identity.fact_type, source, quote, value, subject):
                _fail("Choose evidence that clearly ties the time or date to the selected fact before approving.")
            if "date" in value and evidence_modality(source.text, quote, value["date"],
                    kind=source.kind, fact_type=identity.fact_type) != "ASSERTION":
                _fail("Use a direct assertion that establishes the date before approving it.")
            if identity.fact_type == "MEETING_TIME":
                if occurrence_review_reason(
                    *temporal_occurrence_evidence(source, quote, value),
                    context.get("subject") or identity.canonical_key, identity.occurrence_key,
                    kind=source.kind, identity_name=identity.canonical_key,
                    calendar_occurrence=source.locator.get("calendar_occurrence"),
                ):
                    _fail("Check the meeting occurrence and its source passage before approving this date.")
        if relationship == "NEW":
            if head is not None:
                _fail("This identity already has an accepted version.")
        elif relationship == "SAME":
            if head is None or proposal.value_json != head.value_json:
                _fail("Same evidence must support the exact current value.")
        elif relationship == "REVISION":
            if identity.fact_type not in DATE_FACT_TYPES:
                _fail("Compare different values in the scoped review flow.")
            if head is None or proposal.value_json == head.value_json:
                _fail("Replacement requires a different current value.")
            # Deliberately narrow M1 gate: complete explicit from/to dates,
            # replacement wording, and source chronology. Not a five-class AI.
            quote = evidence.excerpt or ""
            if not temporal_change_matches(quote, head.value_json, proposal.value_json):
                _fail("The passage must explicitly replace the current value with the proposed value.")
            previous_times = list(self.db.scalars(select(FactSourceSnapshot.source_time)
                .join(FactEvidence, FactEvidence.snapshot_id == FactSourceSnapshot.id)
                .join(FactEvidenceLink, FactEvidenceLink.evidence_id == FactEvidence.id)
                .where(FactEvidenceLink.version_id == head.id,
                    FactEvidenceLink.organization_id == self.org_id,
                    FactEvidenceLink.workspace_owner_id == self.owner_id,
                    FactEvidence.redacted_at.is_(None))))
            if not snapshot.source_time or not previous_times or any(t is None for t in previous_times):
                _fail("Reliable source chronology is required for this replacement.")
            if _time(snapshot.source_time) <= max(_time(t) for t in previous_times):
                _fail("An older or simultaneous statement cannot replace the current fact automatically.")
        else:
            _fail("Conflict or unclear proposals need further resolution before approval.")

    def record_comparison(self, proposal_id, *, revision, expected_head_id, relationship):
        """Internal preparation for controlled M1 candidates; not exposed by HTTP."""
        if relationship not in {"NEW", "SAME", "REVISION", "CONFLICT", "UNCLEAR"}:
            raise HTTPException(422, "Invalid fact relationship.")
        with self._mutation():
            proposal = self._locked_proposal(proposal_id)
            if (proposal.extraction_context or {}).get("resolved_candidate_id"):
                _fail("Use the server comparison flow for resolved candidates.")
            self._editable(proposal, revision)
            head = self._head(proposal.identity_id)
            self._check_head(head, expected_head_id)
            source, evidence, snapshot = self._fresh_source(proposal)
            if relationship not in {"CONFLICT", "UNCLEAR"}:
                self._supported(proposal, head, source, evidence, snapshot, relationship)
            proposal.relationship, proposal.expected_head_id = relationship, expected_head_id
            proposal.comparison_ready = True
            proposal.revision += 1
            self.db.flush()
            return proposal

    def _replay(self, request_key, payload):
        if not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 128:
            raise HTTPException(422, "A request key of 1 to 128 characters is required.")
        review = self.db.scalar(self._scope(FactReview).where(FactReview.request_key == request_key))
        if review:
            if review.request_hash != _hash(payload):
                _fail("This request key was already used for a different review.")
            return review
        return None

    def _record(self, proposal, *, revision, decision, request_key, payload, detail):
        review = FactReview(organization_id=self.org_id, workspace_owner_id=self.owner_id,
            identity_id=proposal.identity_id, proposal_id=proposal.id,
            proposal_revision=revision, decision=decision, request_key=request_key,
            request_hash=_hash(payload), result_version_id=proposal.result_version_id, detail=detail)
        self.db.add(review)
        self.db.flush()
        AuditService(self.db).record(self.org_id, self.owner_id, "FACT_" + decision,
            "FactProposal", proposal.id, {"review_id": str(review.id),
                "proposal_revision": revision, "identity_id": str(proposal.identity_id),
                "version_id": str(review.result_version_id) if review.result_version_id else None})
        return review

    def edit(self, proposal_id, *, expected_revision, excerpt, request_key,
             value_date=None, value_status=None, value_choice=None, value_people=None, value_datetime=None):
        value = _fact_value(value_date, value_status, value_choice, value_people, value_datetime)
        payload = dict(proposal_id=str(proposal_id), revision=expected_revision,
            decision="EDIT", value=value, excerpt=excerpt)
        with self._mutation():
            replay = self._replay(request_key, payload)
            if replay:
                return replay
            proposal = self._locked_proposal(proposal_id)
            replay = self._replay(request_key, payload)
            if replay:
                return replay
            self._editable(proposal, expected_revision)
            from app.core.services.fact_resolution_service import validate_lineage, invalidate_candidate_resolutions
            validate_lineage(self, proposal)
            invalidate_candidate_resolutions(self, proposal, for_edit=True)
            source, old_evidence, _ = self._fresh_source(proposal)
            identity = self._get(FactIdentity, proposal.identity_id)
            _check_value_type(value, identity.fact_type)
            evidence = self._evidence(source, excerpt, value,
                bool(old_evidence.locator_json.get("sensitive_acknowledged")))
            value = {**value, **(source_bounds(source.text, excerpt, kind=source.kind) or {})}
            detail = {"before": proposal.value_json, "after": value,
                "before_evidence_id": str(proposal.evidence_id), "evidence_id": str(evidence.id)}
            proposal.value_json, proposal.evidence_id = value, evidence.id
            subject = (proposal.extraction_context or {}).get("subject") or identity.canonical_key
            if (proposal.extraction_context or {}).get("resolved_candidate_id"):
                from app.core.services.fact_identity_matching import name_key, reviewed_evidence_subject
                subject = reviewed_evidence_subject(self.db, identity, proposal.extraction_context,
                    SCOPED_SUBJECT_KEYS.get(identity.fact_type, name_key)) or identity.canonical_key
            if identity.fact_type in SCOPED_SUBJECT_KEYS:
                attribution = scoped_attribution_reason(identity.fact_type, source, excerpt, value, subject)
            else:
                attribution = temporal_attribution_reason(identity.fact_type, source, excerpt, value, subject)
            if proposal.extraction_context:
                proposal.extraction_context = {**proposal.extraction_context, "requires_revalidation": True,
                    "attribution_reason": attribution, "occurrence_grounded": False}
            detail["attribution_reason"] = attribution
            proposal.revision += 1
            proposal.status, proposal.relationship, proposal.comparison_ready = "PENDING", "UNCLEAR", False
            proposal.comparison_json = {}
            return self._record(proposal, revision=expected_revision, decision="EDIT",
                request_key=request_key, payload=payload, detail=detail)

    def _link(self, version, evidence, snapshot):
        # Do not use a local source/connection UUID in the deduplication key:
        # deleting and reimporting the same Google message must not add evidence.
        key = _hash([snapshot.origin_key, snapshot.source_fingerprint, evidence.excerpt_hash])
        existing = self.db.scalar(self._scope(FactEvidenceLink).where(
            FactEvidenceLink.version_id == version.id, FactEvidenceLink.evidence_key == key))
        if existing is None:
            self.db.add(FactEvidenceLink(organization_id=self.org_id, workspace_owner_id=self.owner_id,
                identity_id=version.identity_id, version_id=version.id,
                evidence_id=evidence.id, evidence_key=key))

    def review(self, proposal_id, *, expected_revision, expected_head_id,
               expected_source_fingerprint, decision, request_key, resolution_reason=None):
        if decision not in {"APPROVE", "REJECT", "KEEP_UNRESOLVED"}:
            raise HTTPException(422, "Invalid review decision.")
        if resolution_reason is not None:
            if not isinstance(resolution_reason, str) or len(resolution_reason) > 2000:
                raise HTTPException(422, "Use at most 2,000 characters for the resolution reason.")
            resolution_reason = resolution_reason.strip() or None
        payload = dict(proposal_id=str(proposal_id), revision=expected_revision,
            head_id=str(expected_head_id) if expected_head_id else None,
            source_fingerprint=expected_source_fingerprint, decision=decision)
        if resolution_reason is not None:
            payload["resolution_reason"] = resolution_reason
        with self._mutation():
            replay = self._replay(request_key, payload)
            if replay:
                return replay
            proposal = self._locked_proposal(proposal_id)
            replay = self._replay(request_key, payload)
            if replay:
                return replay
            self._editable(proposal, expected_revision)
            from app.core.services.fact_resolution_service import (
                FactResolutionService, validate_lineage, invalidate_candidate_resolutions,
            )
            lineage = validate_lineage(self, proposal)
            if decision == "APPROVE":
                if not proposal.comparison_ready:
                    _fail("Compare this proposal again before approving it.")
                head = self._head(proposal.identity_id)
                self._check_head(head, expected_head_id)
                if proposal.expected_head_id != expected_head_id:
                    _fail("The displayed comparison is stale. Reload it before approving.")
                if not expected_source_fingerprint:
                    raise HTTPException(422, "The displayed source fingerprint is required.")
                source, evidence, snapshot = self._fresh_source(proposal, expected_source_fingerprint)
                if lineage:
                    FactResolutionService(self.db, owner_id=self.owner_id, org_id=self.org_id).check_approval(
                        proposal, head, source, evidence, snapshot, resolution_reason)
                else:
                    self._supported(proposal, head, source, evidence, snapshot, proposal.relationship)
                if proposal.relationship == "SAME":
                    version = head
                else:
                    number = (head.version_number + 1) if head else 1
                    if head:
                        head.status = "SUPERSEDED"
                        self.db.flush()
                    version = FactVersion(organization_id=self.org_id, workspace_owner_id=self.owner_id,
                        identity_id=proposal.identity_id, version_number=number,
                        value_json=dict(proposal.value_json), status="CURRENT",
                        predecessor_id=head.id if head else None, approved_by=self.owner_id)
                    if "datetime" in proposal.value_json:
                        version.normalization_version = "ZONED_DATETIME_V1"
                    self.db.add(version)
                    self.db.flush()
                self._link(version, evidence, snapshot)
                proposal.status, proposal.result_version_id = "APPROVED", version.id
            elif decision == "REJECT":
                invalidate_candidate_resolutions(self, proposal)
                proposal.status = "REJECTED"
            else:
                invalidate_candidate_resolutions(self, proposal)
                proposal.status = "UNRESOLVED"
                # Another tab must reload after a deliberate defer decision;
                # an old Approve must not silently undo that newer review.
                proposal.revision += 1
            return self._record(proposal, revision=expected_revision, decision=decision,
                request_key=request_key, payload=payload,
                detail={"value": proposal.value_json, "evidence_id": str(proposal.evidence_id),
                    "relationship": proposal.relationship,
                    "expected_head_id": str(expected_head_id) if expected_head_id else None,
                    "comparison": proposal.comparison_json or {},
                    **({"reviewed_alias_key": proposal.extraction_context["reviewed_alias_key"]}
                       if decision == "APPROVE" and (proposal.extraction_context or {}).get("reviewed_alias_key") else {}),
                    "resolution_reason": resolution_reason,
                    "candidate_id": str(lineage.candidate_id) if lineage else None})
