"""AI-assisted Gmail draft lifecycle with duplicate-send guards (M6.6, Req 32).

:class:`EmailDraftService` owns the full lifecycle of an AI-assisted Gmail
draft: assembling permission-filtered confirmed context, calling the provider's
``generate_email_draft``, persisting the suggested draft, editing/approving/
rejecting it, materializing a real Gmail draft, and — only after a *separate*
explicit confirmation — initiating one local send attempt.

Design invariants (carried from the Core Engine / CWI services):

* **The backend resolves and validates recipients; the LLM never invents them.**
  ``generate_email_draft`` returns no recipient address at all. The service
  resolves recipients from the thread (or the explicitly-provided, validated
  addresses) and stores them in ``to_recipients_json`` (Requirement 32.2).
* **Every referenced fact is grounded.** The provider's ``referenced_facts`` are
  re-validated against the ids present in the supplied context; any fabricated
  id is dropped before persistence (Requirement 32.1, mirroring Property 19).
* **``gmail.compose`` is incremental, never at sign-in.** Compose/send actions
  require the connection to carry the incrementally-granted ``gmail.compose``
  scope; otherwise the service refuses with ``403`` and directs the user to the
  incremental-authorization flow (Requirement 32.3).
* **Send is a separate explicit confirmation with duplicate-send guards.** Sending
  requires ``confirm=True`` (distinct from approving content, Requirement 32.7)
  and performs a single-row atomic status compare-and-set into ``SENDING``
  guarded by ``send_idempotency_key``. Any attempt that observes ``SENDING`` or
  ``SENT`` returns the existing ``gmail_sent_message_id`` **without** calling
  Gmail again. If the Gmail transport outcome is ambiguous, the draft becomes
  terminal ``FAILED`` and the user is told to check Gmail Sent rather than
  blindly retrying. Email is never sent automatically.
* **Org + user scoping.** Every lookup is org-scoped; a cross-org draft id is
  indistinguishable from a missing one and yields ``404`` (Requirement 32.12 /
  Property 13).
* **One audit per external effect, same transaction.** Creating a Gmail draft
  and sending each write exactly one ``AuditLog`` (``CREATE_GMAIL_DRAFT`` /
  ``SEND_EMAIL``) in the caller's transaction (Requirement 32.9 / Property 20).
* **AI content is never confirmed knowledge.** A draft is content the user
  reviews and sends; it is never promoted into business memory here
  (Requirement 32.11).

Gmail I/O is performed exclusively through an injected
:class:`~app.modules.cwi.services.gmail_client.GmailClient`, so tests use a
deterministic fake and no real Gmail call — and no real email — ever occurs
(Requirement 34).
"""

from __future__ import annotations
from datetime import datetime, timezone
from dataclasses import asdict, replace
import logging
from sqlalchemy.exc import SQLAlchemyError

import re
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.models import (
    ActionItem,
    ActionStatus,
    BusinessEntity,
    DecisionRecord,
    KnowledgeItem,
    SourceItem,
    SuggestionStatus,
)
from app.core.ownership import scope_owned_select
from app.core.services.ai_provider import (
    AIProvider,
    ActionView,
    DecisionView,
    EmailDraftContext,
    EmailDraftOutput,
    GmailMessageView,
    KnowledgeView,
    RecipientIdentity,
)
from app.core.services.audit_service import AuditService
from app.core.services.memory_retrieval import (
    MemoryRetrieval, digest, general_knowledge_allowed, source_allowed, terms,
)
from app.core.services.work_dependencies import WorkDependencies
from app.dependencies import call_with_fallback, not_found, scope_select
from app.modules.cwi.models import (
    ConnectionStatus,
    EmailDraft,
    EmailDraftStatus,
    EmailMessageRecord,
    IntegrationConnection,
    IntegrationProvider,
    IntegrationService as IntegrationServiceEnum,
)
from app.modules.cwi.schemas import EmailDraftEdit, EmailDraftRequest, EmailDraftView
from app.modules.cwi.services.external_operations import ExternalOperations
from app.modules.cwi.services.gmail_client import (
    GmailClient,
    GmailClientError,
    GmailDraftMessage,
)
from app.modules.cwi.services.google_oauth import (
    GMAIL_COMPOSE_SCOPE,
    GoogleOAuthError,
)
from app.modules.cwi.services.integration_service import IntegrationService

# Audit action types recorded per external effect (Requirement 32.9 / P20).
CREATE_GMAIL_DRAFT = "CREATE_GMAIL_DRAFT"
SEND_EMAIL = "SEND_EMAIL"

#: Audit action type recorded when a local email draft is permanently deleted.
DELETE_EMAIL_DRAFT = "DELETE_EMAIL_DRAFT"

_TARGET_TYPE = "EmailDraft"

# Bounded context caps so the provider never sees every historical record.
_MAX_CONTEXT_ITEMS = 8
_MAX_THREAD_MESSAGES = 20

# A pragmatic email-address validator: recipients are only ever accepted when
# they look like an address, so the backend never stores (nor the LLM ever
# supplies) a malformed recipient.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# The statuses from which an atomic compare-and-set into SENDING may win.
_SENDABLE_STATUSES = (
    EmailDraftStatus.USER_APPROVED,
    EmailDraftStatus.GMAIL_DRAFT_CREATED,
)


class EmailDraftSendError(RuntimeError):
    """A send failure whose safe persisted state should still commit."""


class EmailDraftCreateError(RuntimeError):
    """An ambiguous Gmail-draft creation whose terminal state must commit."""


def _conflict(detail: str) -> HTTPException:
    """Build the ``409 Conflict`` used when a lifecycle precondition fails."""

    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _forbidden(detail: str) -> HTTPException:
    """Build the ``403`` used when an incremental scope is missing."""

    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _bad_request(detail: str) -> HTTPException:
    """Build the ``400`` used when explicit send confirmation is missing."""

    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    """Build the ``422`` used when a user-supplied recipient is malformed."""

    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail
    )


def _validate_recipients(candidates: list[str]) -> list[str]:
    """Validate + de-duplicate user-supplied recipient addresses (Req 32.2).

    The user may set/override recipients, but the *backend* is the validator:
    each address must match the basic email regex or the whole edit is rejected
    with ``422`` (no partial write). Order is preserved and case-insensitive
    duplicates are collapsed. The LLM never supplies addresses; this only ever
    validates what a human explicitly typed.
    """

    seen: set[str] = set()
    valid: list[str] = []
    for raw in candidates:
        address = (raw or "").strip()
        if not address:
            raise _unprocessable("A recipient address must not be empty.")
        if _EMAIL_RE.match(address) is None:
            raise _unprocessable(f"'{address}' is not a valid email address.")
        key = address.lower()
        if key in seen:
            continue
        seen.add(key)
        valid.append(address)
    return valid


def _valid_recipients(candidates: list[str]) -> list[str]:
    """Return the well-formed, de-duplicated recipient addresses (Req 32.2).

    Deterministic: preserves first-seen order and drops anything that does not
    look like an address, so the backend never stores a malformed recipient.
    """

    seen: set[str] = set()
    valid: list[str] = []
    for raw in candidates:
        address = (raw or "").strip()
        key = address.lower()
        if not address or key in seen:
            continue
        if _EMAIL_RE.match(address) is None:
            continue
        seen.add(key)
        valid.append(address)
    return valid


class EmailDraftService:
    """Manage the AI-assisted Gmail draft lifecycle (Requirement 32)."""

    def __init__(
        self,
        db: Session,
        ai_provider: AIProvider,
        gmail_client: GmailClient,
        *,
        integration_service: IntegrationService | None = None,
        settings: Settings | None = None,
        audit: AuditService | None = None,
    ) -> None:
        """Bind the service to the request transaction and injected providers.

        Args:
            db: Request-scoped session (transaction owned by the caller/route).
            ai_provider: The resolved :class:`AIProvider` (mock or LLM).
            gmail_client: The Gmail transport (a fake in tests — no network).
            integration_service: Used to obtain a valid access token; when
                omitted a transient empty token is used (the fake ignores it).
            settings: Application settings (for the provider fallback policy).
            audit: The :class:`AuditService` for one-audit-per-effect writes.
        """

        self.db = db
        self.ai_provider = ai_provider
        self.gmail = gmail_client
        self.settings = settings or get_settings()
        self._integration_service = integration_service
        self.audit = audit or AuditService(db)

    # -- Scoped lookups -----------------------------------------------------

    def _get_scoped(
        self, org_id: UUID, user_id: UUID, draft_id: UUID, *, for_update: bool = False
    ) -> EmailDraft:
        """Return an org-and-user-scoped draft or ``404``."""

        stmt = scope_select(select(EmailDraft), EmailDraft, org_id).where(
            EmailDraft.id == draft_id,
            EmailDraft.user_id == user_id,
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        draft = self.db.execute(stmt).scalar_one_or_none()
        if draft is None:
            raise not_found("Email draft not found.")
        return draft

    def _get_connection(
        self, org_id: UUID, connection_id: UUID, user_id: UUID | None = None
    ) -> IntegrationConnection:
        stmt = scope_select(
            select(IntegrationConnection), IntegrationConnection, org_id
        ).where(IntegrationConnection.id == connection_id)
        if user_id is not None:
            stmt = stmt.where(IntegrationConnection.user_id == user_id)
        connection = self.db.execute(stmt).scalar_one_or_none()
        if connection is None:
            raise not_found("Integration connection not found.")
        if (
            connection.provider != IntegrationProvider.GOOGLE
            or connection.service != IntegrationServiceEnum.GMAIL
            or connection.status != ConnectionStatus.CONNECTED
        ):
            raise _forbidden(
                "A connected Gmail account is required. Reconnect Gmail and try again."
            )
        return connection

    def _access_token(
        self, org_id: UUID, user_id: UUID, connection_id: UUID
    ) -> str:
        """Obtain a valid (refreshed) access token, or a transient empty one.

        The token exists only transiently in memory for the outbound Gmail call
        and is never persisted or logged. When no :class:`IntegrationService`
        is injected (tests with the fake client), an empty string is returned.
        """

        if self._integration_service is not None:
            return self._integration_service.get_valid_access_token(
                org_id,
                user_id,
                connection_id,
                expected_service=IntegrationServiceEnum.GMAIL,
                required_scopes=(GMAIL_COMPOSE_SCOPE,),
            )
        return ""

    def _require_compose_scope(self, connection: IntegrationConnection) -> None:
        """Ensure the connection carries the incremental ``gmail.compose`` scope.

        Compose/send is gated on the scope the user grants *incrementally* (via
        the integrations authorization flow), never at basic sign-in
        (Requirement 32.3). A connection without it is refused with ``403`` so
        the frontend can direct the user to authorize compose.
        """

        granted = set(connection.granted_scopes_json or [])
        if GMAIL_COMPOSE_SCOPE not in granted:
            raise _forbidden(
                "Gmail compose authorization is required. Grant the gmail.compose "
                "scope from Integrations before creating or sending a draft."
            )

    @property
    def _track_new(self) -> bool:
        return self.settings.fact_memory_available

    @staticmethod
    def _review_token(draft: EmailDraft) -> str:
        # Cover the full reviewed content, including recipients from another tab.
        return digest([draft.id, draft.dependency_manifest, draft.subject, draft.body_text,
                       draft.tone, draft.purpose, draft.to_recipients_json,
                       draft.integration_connection_id, draft.gmail_thread_id])

    def view(self, draft: EmailDraft) -> EmailDraftView:
        view = EmailDraftView.from_draft(draft)
        view.review_token = self._review_token(draft)
        view.approval_required = draft.status in _SENDABLE_STATUSES and draft.approved_review_token != view.review_token
        op = self._ledger(draft).pending("GMAIL", draft.id)
        view.pending_operation = op.operation if op else None
        if draft.dependency_manifest is not None:
            work = WorkDependencies(self.db, draft.organization_id, draft.user_id)
            view.dependency_stale = work.is_stale(draft.dependency_manifest["work"])
        return view

    def _check_review(self, draft: EmailDraft, expected: str | None) -> None:
        if draft.dependency_manifest is not None:
            work = WorkDependencies(self.db, draft.organization_id, draft.user_id)
            work.require_fresh(draft.dependency_manifest["work"])
        if (expected or draft.dependency_manifest is not None) and self._review_token(draft) != expected:
            raise _conflict("The draft changed. Open its latest review before confirming.")

    def _ledger(self, draft: EmailDraft) -> ExternalOperations:
        return ExternalOperations(self.db, draft.organization_id, draft.user_id)

    def _require_no_pending(self, draft: EmailDraft) -> None:
        if self._ledger(draft).pending("GMAIL", draft.id):
            raise _conflict("Check the previous Gmail operation before changing this draft.")

    def _require_approval(self, draft: EmailDraft) -> None:
        if draft.approved_review_token != self._review_token(draft):
            raise _conflict("Review and approve the current draft before continuing.")

    def _begin_write(self, draft, operation, message, *, key, changes=None):
        review = self._review_token(draft)
        expected_status = draft.status
        payload = {"message": asdict(message), "changes": changes or {}, "review_token": review}
        ledger = self._ledger(draft)
        op = ledger.begin(channel="GMAIL", operation=operation, target_id=draft.id,
                          connection_id=draft.integration_connection_id, key=key, reviewed_payload=payload,
                          provider_ref=draft.gmail_draft_id, dependencies=draft.dependency_manifest)
        # begin() released the original locks. Lock the draft and its evidence
        # again before the first outbound write, including a concurrent purge.
        try:
            current = self._get_scoped(ledger.org_id, ledger.user_id, op.target_id, for_update=True)
            if ledger.pending("GMAIL", current.id, lock=True) != op or op.reviewed_payload is None:
                raise _conflict("The operation changed. Open the latest review.")
            self._check_review(current, review)
            if current.status != expected_status:
                raise _conflict("The draft status changed. Open the latest review.")
            connection = self._get_connection(ledger.org_id, op.connection_id, ledger.user_id)
            self.db.refresh(connection, with_for_update=True)
            self._require_compose_scope(self._get_connection(ledger.org_id, op.connection_id, ledger.user_id))
        except HTTPException:
            if operation == "SEND" and draft.status == EmailDraftStatus.SENDING:
                draft.status = EmailDraftStatus.USER_APPROVED if not draft.gmail_draft_id else EmailDraftStatus.GMAIL_DRAFT_CREATED
            ledger.fail(op, "REVIEW_CHANGED", uncertain=False)
            raise
        return op, replace(message, message_id=f"<{op.id}@knowact.invalid>")

    def regenerate(self, org_id: UUID, user_id: UUID, draft_id: UUID) -> EmailDraft:
        original = self._get_scoped(org_id, user_id, draft_id)
        if not original.dependency_manifest:
            raise _conflict("This draft has no saved generation context.")
        if not self._track_new:
            raise _conflict("Dependency-aware draft generation is disabled.")
        scope = original.dependency_manifest["request"]
        recipients = original.to_recipients_json if original.dependency_manifest["explicit_recipients"] else []
        req = EmailDraftRequest(connection_id=original.integration_connection_id,
                               to_recipients=list(recipients or []),
                               purpose=original.purpose, tone=original.tone, **scope)
        return self.request_draft(org_id, user_id, req)

    # -- Context assembly ---------------------------------------------------

    def _thread_messages(
        self, org_id: UUID, user_id: UUID, source_item_id: UUID | None, connection_id: UUID
    ) -> tuple[list[GmailMessageView], str | None, list[UUID]]:
        """Build the Gmail thread view + thread id for a source item (bounded).

        Returns the thread messages (each grounded by ``source_id`` = the
        derived ``SourceItem`` id, so the provider may cite them) and the shared
        ``gmail_thread_id``. When no source item is supplied, returns an empty
        thread.
        """

        if source_item_id is None:
            return [], None, []

        stmt = (
            scope_select(select(EmailMessageRecord), EmailMessageRecord, org_id)
            .join(
                IntegrationConnection,
                IntegrationConnection.id
                == EmailMessageRecord.integration_connection_id,
            )
            .where(EmailMessageRecord.source_item_id == source_item_id,
                   EmailMessageRecord.integration_connection_id == connection_id)
            .where(
                IntegrationConnection.organization_id == org_id,
                IntegrationConnection.user_id == user_id,
            )
            .order_by(
                EmailMessageRecord.received_at.asc(),
                EmailMessageRecord.id.asc(),
            )
            .limit(_MAX_THREAD_MESSAGES)
        )
        if self._track_new:
            stmt = stmt.with_for_update(of=EmailMessageRecord).execution_options(populate_existing=True)
        records = list(self.db.execute(stmt).scalars().all())
        views: list[GmailMessageView] = []
        thread_id: str | None = None
        for record in records:
            thread_id = record.gmail_thread_id or thread_id
            views.append(
                GmailMessageView(
                    source_id=record.source_item_id,
                    gmail_message_id=record.gmail_message_id,
                    sender=record.sender,
                    recipients=list(record.recipients_json or []),
                    subject=record.subject,
                    body_text=record.subject,
                    timestamp=record.received_at,
                )
            )
        return views, thread_id, [record.id for record in records]

    def _confirmed_knowledge(
        self, org_id: UUID, user_id: UUID, business_entity_id: UUID | None
    ) -> tuple[list[KnowledgeView], list[KnowledgeView]]:
        """Return (client knowledge, meeting memories) — confirmed only, bounded."""

        stmt = (
            scope_owned_select(select(KnowledgeItem), KnowledgeItem, org_id, user_id)
            .where(KnowledgeItem.status == SuggestionStatus.CONFIRMED)
            .order_by(KnowledgeItem.created_at.desc(), KnowledgeItem.id.desc())
            .limit(_MAX_CONTEXT_ITEMS * 2)
        )
        if business_entity_id is not None:
            stmt = stmt.where(
                KnowledgeItem.business_entity_id == business_entity_id
            )
        if self._track_new:
            stmt = stmt.where(general_knowledge_allowed(org_id, user_id)).with_for_update(of=KnowledgeItem).execution_options(populate_existing=True)
        rows = list(self.db.execute(stmt).scalars().all())

        knowledge: list[KnowledgeView] = []
        memories: list[KnowledgeView] = []
        for row in rows:
            view = KnowledgeView(
                id=row.id,
                summary=row.summary,
                evidence_text=row.evidence_text or "",
                knowledge_type=row.knowledge_type,
                timestamp=row.created_at,
            )
            if (row.knowledge_type or "").upper() == "MEMORY":
                if len(memories) < _MAX_CONTEXT_ITEMS:
                    memories.append(view)
            elif len(knowledge) < _MAX_CONTEXT_ITEMS:
                knowledge.append(view)
        return knowledge, memories

    def _open_actions(
        self, org_id: UUID, user_id: UUID, business_entity_id: UUID | None
    ) -> list[ActionView]:
        stmt = (
            scope_owned_select(select(ActionItem), ActionItem, org_id, user_id)
            .where(ActionItem.status == ActionStatus.OPEN)
            .order_by(ActionItem.created_at.desc(), ActionItem.id.desc())
            .limit(_MAX_CONTEXT_ITEMS)
        )
        if business_entity_id is not None:
            stmt = stmt.where(ActionItem.business_entity_id == business_entity_id)
        if self._track_new:
            stmt = stmt.with_for_update(of=ActionItem).execution_options(populate_existing=True)
        rows = list(self.db.execute(stmt).scalars().all())
        if self._track_new:
            work = WorkDependencies(self.db, org_id, user_id)
            rows = [row for row in rows if row.dependency_manifest is None or not work.is_stale(row.dependency_manifest)]
        return [
            ActionView(
                id=row.id,
                title=row.title,
                status=row.status.value if hasattr(row.status, "value") else str(row.status),
                due_date=row.due_date,
            )
            for row in rows
        ]

    def _confirmed_decisions(
        self, org_id: UUID, user_id: UUID, business_entity_id: UUID | None
    ) -> list[DecisionView]:
        stmt = (
            scope_owned_select(select(DecisionRecord), DecisionRecord, org_id, user_id)
            .order_by(DecisionRecord.decided_at.desc(), DecisionRecord.id.desc())
            .limit(_MAX_CONTEXT_ITEMS)
        )
        if business_entity_id is not None:
            stmt = stmt.where(
                DecisionRecord.business_entity_id == business_entity_id
            )
        if self._track_new:
            stmt = stmt.with_for_update(of=DecisionRecord).execution_options(populate_existing=True)
        rows = list(self.db.execute(stmt).scalars().all())
        return [
            DecisionView(
                id=row.id,
                title=row.title,
                decision=row.decision,
                rationale=row.rationale,
                timestamp=row.decided_at,
            )
            for row in rows
        ]

    def _resolve_recipients(
        self,
        req_recipients: list[str],
        thread_messages: list[GmailMessageView],
    ) -> tuple[list[str], RecipientIdentity]:
        """Resolve + validate recipients on the backend (Requirement 32.2).

        Prefers explicitly-provided, validated addresses; otherwise replies to
        the sender of the latest inbound thread message. The returned
        :class:`RecipientIdentity` is what the provider sees (name only), while
        the validated address list is what the backend stores. The provider is
        never asked for — and never returns — an address.
        """

        recipients = _valid_recipients(req_recipients)
        if not recipients and thread_messages:
            sender = (thread_messages[-1].sender or "").strip()
            recipients = _valid_recipients([sender])

        primary = recipients[0] if recipients else None
        display_name = None
        if primary is not None:
            display_name = primary.split("@", 1)[0]
        identity = RecipientIdentity(display_name=display_name, email=primary)
        return recipients, identity

    def _ground_referenced_facts(
        self, output: EmailDraftOutput, context: EmailDraftContext
    ) -> list[dict]:
        """Drop any referenced fact whose id is not present in the context.

        The provider must ground every fact in a supplied ``source_id``; this
        re-validates each returned id against the ids the backend actually
        supplied, so a fabricated id never gets persisted (Requirement 32.1).
        """

        valid_ids: set[UUID] = set()
        for msg in context.thread_messages:
            if msg.source_id is not None:
                valid_ids.add(msg.source_id)
        for item in context.confirmed_client_knowledge:
            valid_ids.add(item.id)
        for memory in context.confirmed_meeting_memories:
            valid_ids.add(memory.id)
        for action in context.open_action_items:
            valid_ids.add(action.id)
        for decision in context.relevant_confirmed_decisions:
            valid_ids.add(decision.id)

        structured_ids = {item.id for item in context.confirmed_client_knowledge
                          if item.knowledge_type == "FACT_VERSION"}
        grounded: list[dict] = []
        for fact in output.referenced_facts:
            if fact.source_id not in valid_ids:
                continue
            grounded.append(
                {
                    "source_type": "FACT_VERSION" if fact.source_id in structured_ids else fact.source_type,
                    "source_id": str(fact.source_id),
                    "evidence": fact.evidence,
                    "timestamp": (
                        fact.timestamp.isoformat()
                        if fact.timestamp is not None
                        else None
                    ),
                }
            )
        return grounded

    # -- Public API ---------------------------------------------------------

    def request_draft(
        self, org_id: UUID, user_id: UUID, req: EmailDraftRequest
    ) -> EmailDraft:
        """Retrieve context, call the provider, and persist ``AI_SUGGESTED`` (32.4).

        Assembles ONLY permission-filtered confirmed context, resolves and
        validates recipients on the backend, calls ``generate_email_draft``, and
        persists a new :class:`EmailDraft` with status ``AI_SUGGESTED`` whose
        referenced facts are all grounded in the supplied context. No external
        Gmail call happens here.
        """

        connection = self._get_connection(org_id, req.connection_id, user_id)
        if connection.service != IntegrationServiceEnum.GMAIL:
            raise _conflict("A Gmail connection is required to draft email.")

        # Validate references before assembling context or calling the model.
        # Same-organization records still belong to independent workspaces.
        for model, reference in (
            (SourceItem, req.source_item_id),
            (BusinessEntity, req.business_entity_id),
        ):
            if reference is not None:
                stmt = scope_owned_select(select(model.id), model, org_id, user_id).where(
                    model.id == reference
                )
                if self._track_new and model is SourceItem:
                    stmt = stmt.where(source_allowed(SourceItem.id, org_id, user_id))
                if self.db.execute(stmt).scalar_one_or_none() is None:
                    raise not_found("Draft source or project not found.")

        thread_messages, thread_id, email_ids = self._thread_messages(
            org_id, user_id, req.source_item_id, req.connection_id
        )
        knowledge, memories = self._confirmed_knowledge(
            org_id, user_id, req.business_entity_id
        )
        open_actions = self._open_actions(org_id, user_id, req.business_entity_id)
        decisions = self._confirmed_decisions(org_id, user_id, req.business_entity_id)
        recipients, identity = self._resolve_recipients(
            req.to_recipients, thread_messages
        )

        manifest = None
        if self._track_new:
            facts = []
            if req.business_entity_id or terms(req.purpose):
                facts = MemoryRetrieval(self.db, org_id, user_id).retrieve(
                    query="" if req.business_entity_id else req.purpose,
                    project_id=req.business_entity_id, limit=_MAX_CONTEXT_ITEMS,
                ).items
            records = [("knowledge", item.id) for item in knowledge + memories]
            records.extend(("action", item.id) for item in open_actions)
            records.extend(("decision", item.id) for item in decisions)
            sources = [("email", email_id) for email_id in email_ids]
            if req.source_item_id:
                sources.append(("source", req.source_item_id))
            work = WorkDependencies(self.db, org_id, user_id)
            dependencies = work.capture(sources=sources, records=records,
                                        version_ids=[item.version_id for item in facts],
                                        project_id=req.business_entity_id)
            work.require_fresh(dependencies)
            manifest = {"work": dependencies, "explicit_recipients": bool(req.to_recipients), "request": {
                "source_item_id": str(req.source_item_id) if req.source_item_id else None,
                "business_entity_id": str(req.business_entity_id) if req.business_entity_id else None,
            }}
            knowledge = [KnowledgeView(id=item.version_id, summary=item.excerpt,
                                       evidence_text=item.excerpt, knowledge_type="FACT_VERSION",
                                       timestamp=item.timestamp) for item in facts] + knowledge

        context = EmailDraftContext(
            thread_messages=thread_messages,
            recipient_identity=identity,
            confirmed_client_knowledge=knowledge,
            confirmed_meeting_memories=memories,
            open_action_items=open_actions,
            relevant_confirmed_decisions=decisions,
            requested_purpose=req.purpose or "",
            requested_tone=req.tone or "professional",
        )

        def _run(provider: AIProvider) -> EmailDraftOutput:
            return provider.generate_email_draft(context)

        output = call_with_fallback(self.ai_provider, self.settings, _run)
        grounded_facts = self._ground_referenced_facts(output, context)

        draft = EmailDraft(
            organization_id=org_id,
            user_id=user_id,
            integration_connection_id=connection.id,
            source_item_id=req.source_item_id,
            business_entity_id=req.business_entity_id,
            gmail_thread_id=thread_id,
            to_recipients_json=recipients,
            subject=output.subject,
            body_text=output.body_text,
            tone=output.tone,
            purpose=output.purpose,
            referenced_facts_json=grounded_facts,
            dependency_manifest=manifest,
            warnings_json=list(output.warnings),
            status=EmailDraftStatus.AI_SUGGESTED,
            gmail_draft_id=None,
            gmail_sent_message_id=None,
            send_idempotency_key=uuid4().hex,
        )
        self.db.add(draft)
        self.db.flush()
        return draft

    def edit_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID, edits: EmailDraftEdit
    ) -> EmailDraft:
        """Apply human edits to a draft before it is sent (Requirement 32.5).

        Only explicitly-provided fields are applied; ``to_recipients`` is
        re-validated on the backend. Editing is refused once the draft is in a
        terminal or in-flight send state.
        """

        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)
        self._require_no_pending(draft)
        if draft.status in (
            EmailDraftStatus.SENDING,
            EmailDraftStatus.SENT,
            EmailDraftStatus.REJECTED,
            EmailDraftStatus.FAILED,
        ):
            raise _conflict(
                f"A draft in status {draft.status.value} can no longer be edited."
            )

        self._check_review(draft, edits.expected_review_token)

        # Validate any user-supplied recipients *before* mutating the row so a
        # malformed address rejects the whole edit with 422 and never leaves a
        # partial write (Requirement 32.2).
        new_recipients: list[str] | None = None
        if edits.to_recipients is not None:
            new_recipients = _validate_recipients(edits.to_recipients)

        changes = {
            field: getattr(edits, field)
            for field in ("subject", "body_text", "tone", "purpose")
            if getattr(edits, field) is not None
        }
        if new_recipients is not None:
            changes["to_recipients_json"] = new_recipients
        changes = {key: value for key, value in changes.items() if getattr(draft, key) != value}
        if not changes:
            return draft

        op = None
        if draft.gmail_draft_id is not None:
            connection = self._get_connection(org_id, draft.integration_connection_id, user_id)
            self._require_compose_scope(connection)
            message = GmailDraftMessage(
                to_recipients=changes.get("to_recipients_json", list(draft.to_recipients_json or [])),
                subject=changes.get("subject", draft.subject),
                body_text=changes.get("body_text", draft.body_text),
                thread_id=draft.gmail_thread_id,
            )
            try:
                token = self._access_token(org_id, user_id, connection.id)
                op, message = self._begin_write(draft, "UPDATE", message, key=uuid4().hex, changes=changes)
                self.gmail.update_draft(
                    access_token=token, draft_id=draft.gmail_draft_id, message=message,
                )
            except (GmailClientError, GoogleOAuthError) as exc:
                if op is not None:
                    self._ledger(draft).fail(op, "PROVIDER_REJECTED" if exc.rejected else "UPDATE_UNCONFIRMED",
                                             uncertain=not exc.rejected)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Could not confirm the Gmail draft update. Check its outcome.",
                ) from exc
        for key, value in changes.items():
            setattr(draft, key, value)
        if "to_recipients_json" in changes and draft.dependency_manifest is not None:
            draft.dependency_manifest = {**draft.dependency_manifest, "explicit_recipients": True}
        # Previous approval covered different content. Materialization is kept
        # via gmail_draft_id, but the edited draft needs fresh human approval.
        draft.status = EmailDraftStatus.AI_SUGGESTED
        draft.approved_review_token = None
        if op is not None:
            self._ledger(draft).succeed(op, draft.gmail_draft_id)
        self.db.add(draft)
        self.db.flush()
        return draft

    def approve_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID, *, expected_review_token: str | None = None
    ) -> EmailDraft:
        """Approve the draft content → ``USER_APPROVED`` (Requirement 32.5).

        Idempotent on an already-approved draft. Approving content is distinct
        from the separate explicit send confirmation (Requirement 32.7).
        """

        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)
        self._require_no_pending(draft)
        self._check_review(draft, expected_review_token)
        if expected_review_token != self._review_token(draft):
            raise _conflict("Open the current review before approving this draft.")
        if draft.status not in (*_SENDABLE_STATUSES, EmailDraftStatus.AI_SUGGESTED):
            raise _conflict(
                f"A draft in status {draft.status.value} cannot be approved."
            )
        if draft.status == EmailDraftStatus.AI_SUGGESTED:
            draft.status = EmailDraftStatus.USER_APPROVED
        draft.approved_review_token = expected_review_token
        self.db.add(draft)
        self.db.flush()
        return draft

    def reject_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID
    ) -> EmailDraft:
        """Reject the draft → ``REJECTED`` (Requirement 32.5).

        A rejected draft is never created in Gmail or sent. Refused once the
        draft is in-flight or already sent.
        """

        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)
        self._require_no_pending(draft)
        if draft.status == EmailDraftStatus.REJECTED:
            return draft
        if draft.status in (EmailDraftStatus.SENDING, EmailDraftStatus.SENT):
            raise _conflict(
                f"A draft in status {draft.status.value} cannot be rejected."
            )
        draft.status = EmailDraftStatus.REJECTED
        self.db.add(draft)
        self.db.flush()
        return draft

    def create_gmail_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID, *, expected_review_token: str | None = None
    ) -> EmailDraft:
        """Materialize a real Gmail draft → ``GMAIL_DRAFT_CREATED`` (Req 32.6).

        Requires an approved draft and the incremental ``gmail.compose`` scope.
        Calls ``users.drafts.create``, stores ``gmail_draft_id``, and writes
        exactly one ``CREATE_GMAIL_DRAFT`` audit row in the same transaction
        (Requirement 32.9). An already-confirmed local Gmail draft is returned
        without another create. Because Gmail's create API provides no
        idempotency guarantee, an ambiguous transport failure is terminal
        locally and instructs the user to check Gmail Drafts before proceeding.
        """

        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)
        self._require_no_pending(draft)
        if (
            draft.status == EmailDraftStatus.GMAIL_DRAFT_CREATED
            and draft.gmail_draft_id is not None
        ):
            return draft
        self._check_review(draft, expected_review_token)
        self._require_approval(draft)
        if draft.status != EmailDraftStatus.USER_APPROVED:
            raise _conflict(
                "The draft must be approved before a Gmail draft is created."
            )

        connection = self._get_connection(
            org_id, draft.integration_connection_id, user_id
        )
        self._require_compose_scope(connection)

        token = self._access_token(org_id, user_id, connection.id)
        message = self._to_gmail_message(draft)
        kind = "UPDATE" if draft.gmail_draft_id else "CREATE"
        key = uuid4().hex if draft.gmail_draft_id else f"draft-{draft.send_idempotency_key}"
        op, message = self._begin_write(draft, kind, message, key=key)
        if draft.gmail_draft_id is not None:
            # Re-approved edits reuse the existing provider draft, never create
            # a second draft merely because content approval was invalidated.
            try:
                self.gmail.update_draft(
                    access_token=token, draft_id=draft.gmail_draft_id, message=message,
                )
            except GmailClientError as exc:
                self._ledger(draft).fail(op, "PROVIDER_REJECTED" if exc.rejected else "UPDATE_UNCONFIRMED",
                                         uncertain=not exc.rejected)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Could not confirm the Gmail draft update. Check its outcome.",
                ) from exc
            draft.status = EmailDraftStatus.GMAIL_DRAFT_CREATED
            self._ledger(draft).succeed(op, draft.gmail_draft_id)
            self.db.flush()
            return draft
        try:
            gmail_draft_id = self.gmail.create_draft(
                access_token=token,
                message=message,
                idempotency_key=key,
            )
        except GmailClientError as exc:
            if exc.rejected:
                self._ledger(draft).fail(op, "PROVIDER_REJECTED", uncertain=False)
                raise EmailDraftCreateError("Gmail rejected the draft. Check the account and its permissions.") from exc
            warning = (
                "Gmail draft creation could not be confirmed. "
                "Check Gmail Drafts before creating another draft."
            )
            draft.status = EmailDraftStatus.FAILED
            current_warnings = list(draft.warnings_json or [])
            if warning not in current_warnings:
                current_warnings.append(warning)
            draft.warnings_json = current_warnings
            self._ledger(draft).fail(op, "CREATE_UNCONFIRMED", uncertain=True)
            self.db.add(draft)
            self.db.flush()
            raise EmailDraftCreateError(warning) from exc

        draft.gmail_draft_id = gmail_draft_id
        draft.status = EmailDraftStatus.GMAIL_DRAFT_CREATED
        self._ledger(draft).succeed(op, gmail_draft_id)
        self.db.add(draft)
        self.db.flush()

        self.audit.record(
            org_id=org_id,
            actor_id=user_id,
            action_type=CREATE_GMAIL_DRAFT,
            target_type=_TARGET_TYPE,
            target_id=draft.id,
            detail={"gmail_draft_id": gmail_draft_id},
        )
        self.db.flush()
        return draft

    def update_gmail_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID, edits: EmailDraftEdit
    ) -> EmailDraft:
        """Apply edits and update the materialized Gmail draft (Req 32.6).

        Requires an existing ``gmail_draft_id``. Applies the edits locally and
        calls ``users.drafts.update`` so the Gmail draft reflects the change.
        """

        draft = self._get_scoped(org_id, user_id, draft_id)
        if draft.gmail_draft_id is None:
            raise _conflict("No Gmail draft exists to update.")
        return self.edit_draft(org_id, user_id, draft_id, edits)

    def send_draft(
        self,
        org_id: UUID,
        user_id: UUID,
        draft_id: UUID,
        *,
        confirm: bool,
        expected_review_token: str | None = None,
    ) -> EmailDraft:
        """Send the draft after a separate explicit confirmation (32.7/8).

        ``confirm`` must be ``True`` (the separate confirmation distinct from
        approving content). A single-row atomic
        compare-and-set moves the draft into ``SENDING`` before any Gmail call;
        any attempt that observes ``SENDING``/``SENT`` returns the existing
        ``gmail_sent_message_id`` without sending again. If authorization fails
        before the Gmail call, the prior sendable status is restored so the user
        can reconnect and retry. If the Gmail call itself fails, its external
        outcome may be ambiguous, so the draft becomes terminal ``FAILED`` and
        cannot be blindly retried. On the
        winning send the draft becomes ``SENT`` with its
        ``gmail_sent_message_id`` set and exactly one ``SEND_EMAIL`` audit row is
        written in the same transaction (Requirement 32.9). Email is never sent
        automatically (Requirement 32.10).
        """

        if not confirm:
            raise _bad_request(
                "Sending requires a separate explicit confirmation (confirm=true)."
            )

        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)

        # Any attempt observing an in-flight or completed send returns the
        # current local state WITHOUT calling Gmail again.
        if draft.status in (EmailDraftStatus.SENDING, EmailDraftStatus.SENT):
            return draft
        self._require_no_pending(draft)
        self._check_review(draft, expected_review_token)
        self._require_approval(draft)
        if draft.status not in _SENDABLE_STATUSES:
            raise _conflict(
                "The draft must be approved before it can be sent."
            )

        connection = self._get_connection(
            org_id, draft.integration_connection_id, user_id
        )
        self._require_compose_scope(connection)
        prior_status = draft.status

        # Atomic status compare-and-set into SENDING: only one caller can win
        # the transition out of USER_APPROVED/GMAIL_DRAFT_CREATED (Req 32.8).
        result = self.db.execute(
            update(EmailDraft)
            .where(
                EmailDraft.id == draft.id,
                EmailDraft.organization_id == org_id,
                EmailDraft.user_id == user_id,
                EmailDraft.status.in_(_SENDABLE_STATUSES),
            )
            .values(status=EmailDraftStatus.SENDING)
        )
        self.db.flush()
        if result.rowcount != 1:
            # Someone else won the transition; return the current row (which is
            # SENDING/SENT) with the existing sent message id — no second send.
            self.db.refresh(draft)
            return draft

        self.db.refresh(draft)  # draft.status is now SENDING

        try:
            token = self._access_token(org_id, user_id, connection.id)
            message = self._to_gmail_message(draft)
            op, message = self._begin_write(draft, "SEND", message, key=draft.send_idempotency_key)
            if draft.gmail_draft_id is not None:
                try:
                    # Synchronize the materialized draft. The send itself
                    # also carries these same approved bytes.
                    self.gmail.update_draft(
                        access_token=token, draft_id=draft.gmail_draft_id, message=message,
                    )
                except GmailClientError as exc:
                    draft.status = prior_status
                    self._ledger(draft).fail(op, "PRE_SEND_UPDATE_FAILED", uncertain=False)
                    raise EmailDraftSendError(
                        "The Gmail draft could not be synchronized. Nothing was sent; please retry."
                    ) from exc
            sent_message_id = self.gmail.send_draft(
                access_token=token,
                message=message,
                idempotency_key=draft.send_idempotency_key,
                draft_id=draft.gmail_draft_id,
            )
        except GoogleOAuthError as exc:
            # Token acquisition failed before Gmail was called, so no external
            # send can have happened. Restore the exact prior sendable state and
            # allow a deliberate retry after reconnecting the integration.
            draft.status = prior_status
            self.db.add(draft)
            self.db.flush()
            raise EmailDraftSendError(
                "Gmail authorization expired. Please reconnect Gmail and retry."
            ) from exc
        except GmailClientError as exc:
            if exc.rejected:
                draft.status = prior_status
                self._ledger(draft).fail(op, "PROVIDER_REJECTED", uncertain=False)
                raise EmailDraftSendError("Gmail rejected the send. Check the account and its permissions.") from exc
            # The request may have reached Gmail even though the client received
            # an error (for example, a lost response). Treat this as terminal
            # locally and require reconciliation before another message is made.
            warning = (
                "The send outcome could not be confirmed. "
                "Check Gmail Sent before creating another message."
            )
            draft.status = EmailDraftStatus.FAILED
            current_warnings = list(draft.warnings_json or [])
            if warning not in current_warnings:
                current_warnings.append(warning)
            draft.warnings_json = current_warnings
            self._ledger(draft).fail(op, "SEND_UNCONFIRMED", uncertain=True)
            self.db.add(draft)
            self.db.flush()
            raise EmailDraftSendError(warning) from exc

        draft.status = EmailDraftStatus.SENT
        draft.gmail_sent_message_id = sent_message_id
        self._ledger(draft).succeed(op, sent_message_id)
        self.db.add(draft)
        self.db.flush()

        # Capture the confirmed send using Gmail's actual message ID. A later
        # sync resolves this same evidence instead of proposing another task.
        from app.modules.cwi.services.gmail_sync_service import GmailSyncService, SyncRun
        from app.modules.cwi.services.gmail_client import GmailMessage
        from app.modules.cwi.schemas import InitialSyncOptions
        try:
            with self.db.begin_nested():
                GmailSyncService(self.db, gmail_client=self.gmail)._ingest_message_race_safe(org_id, connection,
                    GmailMessage(gmail_message_id=sent_message_id,
                        gmail_thread_id=draft.gmail_thread_id or "", sender=connection.account_email,
                        subject=draft.subject, body_text=draft.body_text,
                        received_at=datetime.now(timezone.utc), recipients=list(draft.to_recipients_json), labels=["SENT"]),
                    InitialSyncOptions(include_sent=True), SyncRun())
        except SQLAlchemyError:
            # A supplementary local snapshot must not undo an acknowledged
            # send. The next sync reconciles it using the saved provider ID.
            logging.getLogger(__name__).warning("Sent email snapshot deferred until the next sync.")

        self.audit.record(
            org_id=org_id,
            actor_id=user_id,
            action_type=SEND_EMAIL,
            target_type=_TARGET_TYPE,
            target_id=draft.id,
            detail={
                "gmail_sent_message_id": sent_message_id,
                "gmail_thread_id": draft.gmail_thread_id,
            },
        )
        self.db.flush()
        return draft

    def reconcile(self, org_id: UUID, user_id: UUID, draft_id: UUID) -> EmailDraft:
        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)
        ledger = self._ledger(draft)
        op = ledger.pending("GMAIL", draft.id, lock=True)
        if op is None:
            return draft
        if op.reviewed_payload is None:
            raise _conflict("The reviewed content was removed. Check the connected Gmail account.")
        connection = self._get_connection(org_id, op.connection_id, user_id)
        message = GmailDraftMessage(**{**op.reviewed_payload["message"], "message_id": f"<{op.id}@knowact.invalid>"})
        try:
            token = self._access_token(org_id, user_id, connection.id)
            ref = self.gmail.find_receipt(access_token=token, message=message, sent=op.operation == "SEND",
                                         draft_id=op.provider_ref)
        except (GoogleOAuthError, GmailClientError) as exc:
            raise HTTPException(502, "Gmail could not be checked. Verify the connected account and its read access.") from exc
        if ref is None:
            ledger.fail(op, "NO_MATCHING_RECEIPT", uncertain=True)
            raise _conflict("Gmail has no unique matching result yet. Check Gmail again later.")
        if op.operation == "SEND":
            draft.status = EmailDraftStatus.SENT
            draft.gmail_sent_message_id = ref
            self.audit.record(org_id=org_id, actor_id=user_id, target_type=_TARGET_TYPE,
                             target_id=draft.id, action_type=SEND_EMAIL,
                             detail={"gmail_sent_message_id": ref, "reconciled": True})
        else:
            draft.gmail_draft_id = ref
            changes = op.reviewed_payload["changes"]
            if changes:
                for field in ("subject", "body_text", "tone", "purpose", "to_recipients_json"):
                    if field in changes:
                        setattr(draft, field, changes[field])
                if "to_recipients_json" in changes and draft.dependency_manifest is not None:
                    draft.dependency_manifest = {**draft.dependency_manifest, "explicit_recipients": True}
                draft.status = EmailDraftStatus.AI_SUGGESTED
                draft.approved_review_token = None
            else:
                draft.status = EmailDraftStatus.GMAIL_DRAFT_CREATED
            if op.operation == "CREATE":
                self.audit.record(org_id=org_id, actor_id=user_id, target_type=_TARGET_TYPE, target_id=draft.id,
                                  action_type=CREATE_GMAIL_DRAFT, detail={"gmail_draft_id": ref, "reconciled": True})
        # Remove only transport warnings superseded by the positive receipt.
        draft.warnings_json = [warning for warning in (draft.warnings_json or [])
                               if warning not in (
                                   "The send outcome could not be confirmed. Check Gmail Sent before creating another message.",
                                   "Gmail draft creation could not be confirmed. Check Gmail Drafts before creating another draft.",
                               )]
        ledger.succeed(op, ref)
        return draft

    # -- Reads --------------------------------------------------------------

    def list_drafts(self, org_id: UUID, user_id: UUID) -> list[EmailDraft]:
        """Return the user's email drafts, newest first (org + user scoped)."""

        stmt = (
            scope_select(select(EmailDraft), EmailDraft, org_id)
            .where(EmailDraft.user_id == user_id)
            .order_by(EmailDraft.created_at.desc(), EmailDraft.id.desc())
        )
        return list(self.db.execute(stmt).scalars().all())

    def get_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID
    ) -> EmailDraft:
        """Return a single org-and-user-scoped draft or ``404``."""

        return self._get_scoped(org_id, user_id, draft_id)

    # -- Delete -------------------------------------------------------------

    def delete_draft(
        self, org_id: UUID, user_id: UUID, draft_id: UUID
    ) -> None:
        """Permanently delete the LOCAL email draft row (Requirement 32.12).

        This deletes only the local :class:`EmailDraft` record — it does **not**
        call Gmail, so any materialized Gmail draft or sent message is left
        untouched. Org-scoped: a cross-org/missing id is indistinguishable from
        a missing one and yields ``404``. Records exactly one
        ``DELETE_EMAIL_DRAFT`` audit row in the same transaction.

        Args:
            org_id: The tenant the draft must belong to.
            user_id: The user performing the delete (audit actor).
            draft_id: The draft to delete.

        Raises:
            HTTPException: ``404`` if the draft does not exist for the org.
        """

        draft = self._get_scoped(org_id, user_id, draft_id, for_update=True)
        self._require_no_pending(draft)
        deleted_id = draft.id
        self.db.delete(draft)
        self.db.flush()

        self.audit.record(
            org_id=org_id,
            actor_id=user_id,
            action_type=DELETE_EMAIL_DRAFT,
            target_type=_TARGET_TYPE,
            target_id=deleted_id,
            detail={},
        )
        self.db.flush()

    # -- Helpers ------------------------------------------------------------

    def _to_gmail_message(self, draft: EmailDraft) -> GmailDraftMessage:
        """Build the outbound Gmail payload from the persisted draft.

        Recipients come ONLY from the backend-resolved ``to_recipients_json``
        (Requirement 32.2); the LLM never contributes an address.
        """

        return GmailDraftMessage(
            to_recipients=list(draft.to_recipients_json or []),
            subject=draft.subject,
            body_text=draft.body_text,
            thread_id=draft.gmail_thread_id,
        )


__all__ = [
    "EmailDraftService",
    "EmailDraftCreateError",
    "EmailDraftSendError",
    "DELETE_EMAIL_DRAFT",
    "CREATE_GMAIL_DRAFT",
    "SEND_EMAIL",
]
