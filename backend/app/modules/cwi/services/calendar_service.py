"""Google Calendar event creation from confirmed actions (Requirement 28).

:class:`CalendarService` turns a **confirmed** :class:`~app.core.models.ActionItem`
into a Google Calendar event through an explicit, auditable, idempotent flow.
The ``ActionItem`` remains the source of truth; a
:class:`~app.modules.cwi.models.CalendarEventLink` records the externally-created
event and its sync state (Requirement 28.5).

Design invariants carried from the Core Engine services:

* **Explicit request only, confirmed action only.** An event is never
  auto-added (Requirement 28.4); the caller must make an explicit
  "Add to Google Calendar" request, and the referenced action must be confirmed
  — a non-confirmed (withdrawn/``CANCELLED``) action is rejected with ``409``
  and no event is created (Requirement 28.2).
* **Idempotent creation (Requirement 28.7 / Property 16).** A stable
  ``idempotency_key`` derived from ``(action_item_id, google_calendar_id)`` is
  used *both* as the Google request idempotency key *and*, via the unique
  constraint on ``(organization_id, action_item_id, integration_connection_id,
  google_calendar_id)``, as a structural guard. Repeatedly adding the same
  confirmed action to the same calendar yields **at most one**
  ``CalendarEventLink`` and **at most one** ``google_event_id``.
* **One audit per mutation, same transaction (Requirement 28.8 / Property 20).**
  Each successful create/update/cancel writes exactly one ``AuditLog``
  (``ADD_CALENDAR_EVENT`` / ``UPDATE_CALENDAR_EVENT`` / ``CANCEL_CALENDAR_EVENT``)
  in the caller's transaction and updates ``sync_status``.
* **Org + user scoping.** Every lookup is org-scoped; a cross-tenant
  ``CalendarEventLink`` or ``ActionItem`` id is indistinguishable from a missing
  one and yields ``404`` (Requirement 28.10 / Property 13).
* **No self-commit.** The service ``add``/``flush``es within the caller's
  transaction and never commits, so the event mutation and its audit row commit
  atomically.

Google I/O is performed exclusively through an injected
:class:`~app.modules.cwi.services.calendar_client.CalendarClient`, so tests use a
deterministic fake and no real Calendar call ever occurs (Requirement 34).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.models import ActionItem, ActionStatus
from app.core.ownership import scope_owned_select
from app.core.services.audit_service import AuditService
from app.core.services.memory_retrieval import digest
from app.core.services.work_dependencies import WorkDependencies
from app.dependencies import not_found, scope_select
from app.modules.cwi.models import (
    CalendarSource,
    CalendarEventLink,
    CalendarSyncStatus,
    ConnectionStatus,
    IntegrationConnection,
    IntegrationProvider,
    IntegrationService as IntegrationServiceEnum,
)
from app.modules.cwi.schemas import (
    CalendarAddRequest,
    CalendarDailyBriefBlockRequest,
    CalendarEventLinkView,
    CalendarEventPreview,
    CalendarPreviewView,
    CalendarUpdateRequest,
)
from app.modules.cwi.services.calendar_client import (
    CalendarClient,
    CalendarClientError,
    CalendarEventInput,
    CalendarInfo,
    _approval, _approval_marker, _event_body, _event_id_for_idempotency_key,
)
from app.modules.cwi.services.google_oauth import (
    CALENDAR_CALENDARLIST_READONLY_SCOPE,
    CALENDAR_EVENTS_SCOPE,
    GoogleOAuthError,
)
from app.modules.cwi.services.integration_service import IntegrationService
from app.modules.cwi.services.external_operations import ExternalOperations

# Audit action types recorded per calendar mutation (Requirement 28.8 / P20).
ADD_CALENDAR_EVENT = "ADD_CALENDAR_EVENT"
UPDATE_CALENDAR_EVENT = "UPDATE_CALENDAR_EVENT"
CANCEL_CALENDAR_EVENT = "CANCEL_CALENDAR_EVENT"

_TARGET_TYPE = "CalendarEventLink"

# An ActionItem may be scheduled only while it is an active, confirmed
# commitment. A ``CANCELLED`` action has been withdrawn and is treated as "not
# confirmed" for the purpose of adding it to a calendar (Requirement 28.2).
_ADDABLE_ACTION_STATUSES: frozenset[ActionStatus] = frozenset(
    {ActionStatus.OPEN, ActionStatus.IN_PROGRESS, ActionStatus.DONE}
)


def _conflict(detail: str) -> HTTPException:
    """Build the ``409 Conflict`` used when a precondition fails."""

    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def derive_idempotency_key(action_item_id: UUID, google_calendar_id: str) -> str:
    """Return a stable idempotency key for ``(action, calendar)`` (Req 28.7).

    The key is deterministic in its inputs, so repeated "Add to Calendar"
    requests for the same confirmed action and calendar resolve to the same key
    — the basis for both the Google request-idempotency guarantee and the local
    unique constraint. A ``sha256`` digest keeps the key stable and bounded
    (<= 128 chars) even when ``google_calendar_id`` is a long address.
    """

    basis = f"action|{action_item_id}|{google_calendar_id}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def _brief_idempotency_key(user_id: UUID, google_calendar_id: str) -> str:
    """Return a stable idempotency key for a user's Daily Brief block."""

    basis = f"daily-brief|{user_id}|{google_calendar_id}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def _link_token(link: CalendarEventLink) -> str:
    synced = link.last_synced_at
    if synced is not None:
        if synced.tzinfo is not None:
            synced = synced.astimezone(timezone.utc).replace(tzinfo=None)
        synced = synced.isoformat()
    return digest([link.id, link.integration_connection_id, link.google_calendar_id,
                   link.google_event_id, link.action_item_id, link.sync_status.value,
                   synced, link.pending_event_json, link.dependency_manifest])


def calendar_link_view(db: Session, link: CalendarEventLink) -> CalendarEventLinkView:
    view = CalendarEventLinkView.model_validate(link)
    if link.dependency_manifest is not None:
        work = WorkDependencies(db, link.organization_id, link.user_id)
        view.dependency_stale = work.is_stale(link.dependency_manifest)
        view.review_token = _link_token(link)
    return view


def _snapshot(raw: dict) -> dict:
    return {key: raw[key] for key in ("summary", "description", "start", "end", "recurrence", "reminders") if key in raw}


def _preview_event(raw: dict) -> CalendarEventPreview:
    start, end = raw.get("start") or {}, raw.get("end") or {}
    reminders = raw.get("reminders") or {"useDefault": True}
    overrides = reminders.get("overrides") or []
    return CalendarEventPreview(
        summary=raw.get("summary") or "(Untitled)", description=raw.get("description") or "",
        start=start.get("dateTime"), end=end.get("dateTime"), start_zone=start.get("timeZone"),
        end_zone=end.get("timeZone"), all_day=bool(start.get("date")),
        all_day_date=start.get("date"), all_day_end=end.get("date"),
        recurrence=" · ".join(raw.get("recurrence") or []) or None,
        reminder_minutes=[item["minutes"] for item in overrides],
        reminder_detail=(["Calendar default"] if reminders.get("useDefault") else
                         [f"{item['method']} {item['minutes']} min before" for item in overrides]),
    )


@dataclass
class CalendarChange:
    preview: CalendarPreviewView
    payload: dict
    manifest: dict | None
    connection: IntegrationConnection
    link: CalendarEventLink | None
    action: ActionItem | None
    event: CalendarEventInput | None
    identity: str


class CalendarService:
    """Create, update, cancel, and retry Google Calendar events (Req 28)."""

    def __init__(
        self,
        db: Session,
        calendar_client: CalendarClient,
        *,
        integration_service: IntegrationService | None = None,
        settings: Settings | None = None,
    ) -> None:
        """Bind the service to a session and an injected Calendar transport.

        Args:
            db: Request-scoped session (transaction owned by the caller).
            calendar_client: The Calendar transport (a fake in tests).
            integration_service: Used to obtain a valid access token for the
                connection; when omitted a transient empty token is used (the
                fake client ignores it, so tests need no OAuth wiring).
            settings: Optional settings; process settings are used if omitted.
        """

        self.db = db
        self.calendar = calendar_client
        self.settings = settings or get_settings()
        self._integration_service = integration_service
        self.audit = AuditService(db)

    # -- Scoped lookups -----------------------------------------------------

    def _get_connection(
        self,
        org_id: UUID,
        connection_id: UUID,
        user_id: UUID | None = None,
        *,
        required_scopes: tuple[str, ...] = (CALENDAR_EVENTS_SCOPE,),
    ) -> IntegrationConnection:
        stmt = scope_select(
            select(IntegrationConnection), IntegrationConnection, org_id
        ).where(IntegrationConnection.id == connection_id)
        if user_id is not None:
            stmt = stmt.where(IntegrationConnection.user_id == user_id)
        connection = self.db.execute(stmt).scalar_one_or_none()
        if connection is None:
            raise not_found("Integration connection not found.")
        missing_scopes = set(required_scopes).difference(
            connection.granted_scopes_json or []
        )
        if (
            connection.provider != IntegrationProvider.GOOGLE
            or connection.service != IntegrationServiceEnum.GOOGLE_CALENDAR
            or connection.status != ConnectionStatus.CONNECTED
            or missing_scopes
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "A connected Google Calendar account with the required "
                    "authorization is needed. Reconnect Calendar and try again."
                ),
            )
        return connection

    def _get_action(self, org_id: UUID, user_id: UUID, action_id: UUID, *, lock: bool = False) -> ActionItem:
        stmt = scope_owned_select(select(ActionItem), ActionItem, org_id, user_id).where(
            ActionItem.id == action_id
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        action = self.db.execute(stmt).scalar_one_or_none()
        if action is None:
            raise not_found("Action item not found.")
        return action

    def _get_link(
        self, org_id: UUID, user_id: UUID, link_id: UUID, *, lock: bool = False
    ) -> CalendarEventLink:
        """Return an org-and-user-scoped link or ``404``."""

        stmt = scope_select(
            select(CalendarEventLink), CalendarEventLink, org_id
        ).where(
            CalendarEventLink.id == link_id,
            CalendarEventLink.user_id == user_id,
        )
        if lock:
            item_id = self.db.scalar(stmt.with_only_columns(CalendarEventLink.action_item_id))
            if item_id:
                self._get_action(org_id, user_id, item_id, lock=True)
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        link = self.db.execute(stmt).scalar_one_or_none()
        if link is None:
            raise not_found("Calendar event link not found.")
        return link

    def _find_link_identity(
        self,
        org_id: UUID,
        action_item_id: UUID | None,
        connection_id: UUID,
        google_calendar_id: str,
        *, brief_key: str | None = None,
    ) -> CalendarEventLink | None:
        stmt = scope_select(
            select(CalendarEventLink), CalendarEventLink, org_id
        ).where(
            CalendarEventLink.integration_connection_id == connection_id,
            CalendarEventLink.google_calendar_id == google_calendar_id,
        )
        if action_item_id is None:
            stmt = stmt.where(CalendarEventLink.action_item_id.is_(None),
                              CalendarEventLink.idempotency_key == brief_key)
        else:
            stmt = stmt.where(
                CalendarEventLink.action_item_id == action_item_id
            )
        return self.db.execute(stmt).scalars().first()

    def _access_token(
        self,
        org_id: UUID,
        user_id: UUID,
        connection_id: UUID,
        *,
        required_scopes: tuple[str, ...] = (CALENDAR_EVENTS_SCOPE,),
    ) -> str:
        """Obtain a valid (refreshed) access token, or a transient empty one.

        The token exists only transiently in memory for the outbound Calendar
        call and is never persisted or logged. When no
        :class:`IntegrationService` is injected (tests with the fake client),
        an empty string is returned — the fake ignores it.
        """

        if self._integration_service is not None:
            return self._integration_service.get_valid_access_token(
                org_id,
                user_id,
                connection_id,
                expected_service=IntegrationServiceEnum.GOOGLE_CALENDAR,
                required_scopes=required_scopes,
            )
        return ""

    # -- Event payload building ---------------------------------------------

    def sync_sources(self, org_id: UUID, user_id: UUID, connection_id: UUID) -> int:
        from app.modules.cwi.services.sync_preferences import preferences
        window = preferences(self.db, org_id, user_id)
        now = datetime.now(timezone.utc)
        time_min = now - timedelta(days=window.calendar_past_days)
        time_max = now + timedelta(days=window.calendar_future_days)
        connection = self._get_connection(org_id, connection_id, user_id)
        # Serialize snapshots per connection, including requests from other tabs.
        self.db.execute(select(IntegrationConnection).where(
            IntegrationConnection.id == connection.id
        ).with_for_update()).scalar_one()
        try:
            token = self._access_token(org_id, user_id, connection_id)
            events = self.calendar.list_events(access_token=token, time_min=time_min, time_max=time_max)
        except (CalendarClientError, GoogleOAuthError):
            connection.last_error = "Calendar sync failed. Please retry or reconnect."
            self.db.flush()
            raise

        existing = {row.google_event_id: row for row in self.db.scalars(
            select(CalendarSource).where(
                CalendarSource.organization_id == org_id,
                CalendarSource.integration_connection_id == connection_id,
                CalendarSource.google_calendar_id.in_(["primary", connection.account_email]),
            )
        )}
        seen = set()
        now = datetime.now(timezone.utc)
        for event in events:
            if event.get("status") == "cancelled":
                continue
            event_id = str(event["id"])
            seen.add(event_id)
            row = existing.get(event_id)
            if row is None:
                row = CalendarSource(organization_id=org_id,
                    integration_connection_id=connection_id, google_event_id=event_id)
                existing[event_id] = row
                self.db.add(row)
            values = {
                "is_recurring_instance": bool(event.get("recurringEventId")),
                "title": str(event.get("summary") or "Untitled event"),
                "description": str(event.get("description") or ""),
                "location": str(event.get("location") or ""),
                "starts_at": str((event.get("start") or {}).get("dateTime") or (event.get("start") or {}).get("date") or ""),
                "ends_at": str((event.get("end") or {}).get("dateTime") or (event.get("end") or {}).get("date") or ""),
                "html_link": str(event.get("htmlLink") or ""),
            }
            if any(getattr(row, field) != value for field, value in values.items()):
                for field, value in values.items():
                    setattr(row, field, value)
                row.updated_at = now
        # Remove local snapshots only after the entire provider read succeeds.
        for event_id, row in existing.items():
            if event_id not in seen and self._in_window(row, time_min, time_max):
                self.db.refresh(row, with_for_update=True)
                from app.core.services.fact_lifecycle import mark_fact_sources_removed
                from app.modules.cwi.services.source_proposal_service import discard_unapproved
                mark_fact_sources_removed(self.db, org_id=org_id, owner_id=user_id,
                    source_kind="calendar", source_ids=[row.id])
                discard_unapproved(self.db, org_id, "calendar", [row.id])
                self.db.delete(row)
        connection.last_sync_at = now
        connection.last_error = None
        self.db.flush()
        return len(seen)

    @staticmethod
    def _in_window(row, time_min, time_max):
        try:
            start = datetime.fromisoformat(row.starts_at.replace("Z", "+00:00"))
            end = datetime.fromisoformat(row.ends_at.replace("Z", "+00:00"))
            return (end.replace(tzinfo=timezone.utc) if end.tzinfo is None else end) > time_min and (start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start) < time_max
        except ValueError:
            return False

    def _save_created_source(self, link, body):
        """Reflect an explicitly approved Calendar write immediately, by provider ID."""
        row = self.db.scalar(select(CalendarSource).where(
            CalendarSource.organization_id == link.organization_id,
            CalendarSource.integration_connection_id == link.integration_connection_id,
            CalendarSource.google_event_id == link.google_event_id))
        if row is None:
            row = CalendarSource(organization_id=link.organization_id,
                integration_connection_id=link.integration_connection_id,
                google_event_id=link.google_event_id)
            self.db.add(row)
        row.google_calendar_id = link.google_calendar_id
        row.title, row.description = body.get("summary") or "Untitled event", body.get("description") or ""
        row.location = row.location or ""
        row.starts_at = body["start"].get("date") or body["start"].get("dateTime", "")
        row.ends_at = body["end"].get("date") or body["end"].get("dateTime", "")
        row.html_link = row.html_link or ""
        row.updated_at = datetime.now(timezone.utc)
        self.db.flush()

    @staticmethod
    def _validate_event_times(req, all_day_date):
        if req.all_day:
            if not all_day_date:
                raise HTTPException(422, detail="Choose a date for the all-day event.")
        elif req.start is None or req.end is None:
            raise HTTPException(422, detail="Choose a start and end time.")
        elif req.start.tzinfo is None or req.end.tzinfo is None:
            raise HTTPException(422, detail="Event times must include a time zone.")
        elif req.end <= req.start:
            raise HTTPException(422, detail="The end time must be after the start time.")

    def _event_from_action(
        self, action: ActionItem, req: CalendarAddRequest
    ) -> CalendarEventInput:
        """Build the create payload from the action and the (edited) request.

        The request carries the user's edit-before-confirm choices (summary,
        description, times, all-day, reminders); anything omitted falls back to
        the action's own fields, so a due-date-only action can be scheduled as
        an all-day event (Requirement 28.3).
        """

        summary = (req.summary or action.title or "Action").strip() or "Action"
        description = (
            req.description
            if req.description is not None
            else (action.description or "")
        )
        all_day_date = req.all_day_date.isoformat() if req.all_day_date else None
        if req.all_day and all_day_date is None and action.due_date is not None:
            all_day_date = action.due_date.isoformat()
        self._validate_event_times(req, all_day_date)
        return CalendarEventInput(
            summary=summary,
            description=description or "",
            start=req.start,
            end=req.end,
            all_day=req.all_day,
            all_day_date=all_day_date,
            reminder_minutes=list(req.reminder_minutes or []),
        )

    # -- Public API ---------------------------------------------------------

    def list_writable_calendars(
        self, org_id: UUID, user_id: UUID, connection_id: UUID
    ) -> list[CalendarInfo]:
        """Return the writable calendars for a connection (Requirement 28.3).

        Only calendars the user can write to are surfaced, since an event can be
        created only on a writable calendar. A cross-org/missing connection
        yields ``404``.
        """

        list_scope = (CALENDAR_CALENDARLIST_READONLY_SCOPE,)
        self._get_connection(
            org_id,
            connection_id,
            user_id,
            required_scopes=list_scope,
        )
        token = self._access_token(
            org_id,
            user_id,
            connection_id,
            required_scopes=list_scope,
        )
        return self.calendar.list_calendars(access_token=token)

    def _read_event(self, org_id, user_id, link, event_id):
        try:
            token = self._access_token(org_id, user_id, link.integration_connection_id)
            return self.calendar.get_event(access_token=token, calendar_id=link.google_calendar_id, event_id=event_id)
        except (GoogleOAuthError, CalendarClientError) as exc:
            raise HTTPException(502, "Unable to verify the Google event. Retry or reconnect Calendar.") from exc

    def _change(self, org_id, user_id, operation, action, link, connection, calendar_id, identity,
                *, event=None, before=None, patch=None):
        if action is not None and action.status not in _ADDABLE_ACTION_STATUSES:
            raise _conflict("Review the status of this action before changing Calendar.")
        manifest = None
        if action is not None and (action.dependency_manifest is not None or
                                   (link and link.dependency_manifest is not None) or
                                   self.settings.fact_memory_available):
            work = WorkDependencies(self.db, org_id, user_id)
            if action.dependency_manifest is not None:
                work.require_fresh(action.dependency_manifest)
            manifest = work.capture(records=[("action", action.id)])
            work.require_fresh(manifest)
        elif link and link.dependency_manifest is not None:
            raise _conflict("The original action is unavailable for review.")
        old = _snapshot(before) if before is not None else None
        new = _event_body(event) if event is not None else ({**old, **(patch or {})} if operation == "UPDATE" else None)
        event_id = _event_id_for_idempotency_key(identity) if operation == "CREATE" else link.google_event_id
        payload = {"operation": operation, "calendar_id": calendar_id, "event_id": event_id,
                   "account_email": connection.account_email, "before": old, "after": new,
                   "etag": before["etag"] if before else None, "patch": patch or {}}
        token = digest([org_id, user_id, connection.id, action.id if action else None,
                        _link_token(link) if link else None, manifest, payload])
        preview = CalendarPreviewView(operation=operation, review_token=token, google_calendar_id=calendar_id,
                                      account_email=connection.account_email, google_event_id=event_id,
                                      before=_preview_event(old) if old is not None else None,
                                      event=_preview_event(new if new is not None else old))
        return CalendarChange(preview, payload, manifest, connection, link, action, event, identity)

    def _create(self, org_id, user_id, action_id, req):
        action = self._get_action(org_id, user_id, action_id, lock=True) if action_id else None
        conn = self._get_connection(org_id, req.connection_id, user_id)
        # Serialize first-time creates, including recurring blocks without an action.
        self.db.refresh(conn, with_for_update=True)
        if action is not None and action.status not in _ADDABLE_ACTION_STATUSES:
            raise _conflict("Cannot add an action that is not confirmed to a calendar.")
        cal = req.google_calendar_id
        identity = derive_idempotency_key(action.id, cal) if action else _brief_idempotency_key(user_id, cal)
        link = self._find_link_identity(org_id, action_id, conn.id, cal, brief_key=identity)
        if link and link.sync_status == CalendarSyncStatus.CANCELLED:
            # Google retains tombstones. A newly approved creation gets a new provider ID.
            identity = digest([link.id, link.last_synced_at, identity])
        elif link:
            identity = link.idempotency_key
        if action:
            event = self._event_from_action(action, req)
        else:
            self._validate_event_times(req, req.all_day_date)
            label = req.label.strip() or "Daily Brief"
            event = CalendarEventInput(summary=label, description=f"{label} — {req.deep_link}",
                start=req.start, end=req.end, all_day=req.all_day,
                all_day_date=req.all_day_date.isoformat() if req.all_day_date else None,
                recurrence=req.recurrence, time_zone=req.time_zone)
        return self._change(org_id, user_id, "CREATE", action, link, conn, cal, identity, event=event)

    def preview_add(self, org_id, user_id, action_item_id, req):
        return self._create(org_id, user_id, action_item_id, req).preview

    def preview_brief(self, org_id, user_id, req):
        return self._create(org_id, user_id, None, req).preview

    def _existing(self, org_id, user_id, link_id, req=None):
        link = self._get_link(org_id, user_id, link_id, lock=True)
        if not link.google_event_id or link.sync_status == CalendarSyncStatus.CANCELLED:
            raise _conflict("This event is unavailable. Check the Calendar operation status.")
        conn = self._get_connection(org_id, link.integration_connection_id, user_id)
        action = self._get_action(org_id, user_id, link.action_item_id) if link.action_item_id else None
        before = self._read_event(org_id, user_id, link, link.google_event_id)
        if before is None:
            raise _conflict("The Google event no longer exists.")
        patch = {}
        if req is not None:
            # Omitted fields preserve the latest Google values, including multi-day dates,
            # default/email reminders and recurring time zones.
            for field in ("summary", "description"):
                if getattr(req, field) is not None:
                    patch[field] = getattr(req, field)
            if {"all_day", "all_day_date", "start", "end"}.intersection(req.model_fields_set):
                day = req.all_day_date or (action.due_date if req.all_day and action else None)
                self._validate_event_times(req, day)
                schedule = _event_body(CalendarEventInput(summary="", start=req.start, end=req.end,
                    all_day=req.all_day, all_day_date=day.isoformat() if day else None))
                for field in ("start", "end"):
                    patch[field] = schedule[field]
                    if not req.all_day and before.get(field, {}).get("timeZone"):
                        patch[field]["timeZone"] = before[field]["timeZone"]
            if "reminder_minutes" in req.model_fields_set:
                patch["reminders"] = _event_body(CalendarEventInput(summary="", reminder_minutes=req.reminder_minutes))["reminders"]
        return self._change(org_id, user_id, "UPDATE" if req is not None else "DELETE",
                            action, link, conn, link.google_calendar_id, link.idempotency_key, before=before, patch=patch)

    def preview_update(self, org_id, user_id, link_id, req):
        return self._existing(org_id, user_id, link_id, req).preview

    def preview_delete(self, org_id, user_id, link_id):
        return self._existing(org_id, user_id, link_id).preview

    def add_action_to_calendar(self, org_id, user_id, action_item_id, req):
        return self._confirm(org_id, user_id, self._create(org_id, user_id, action_item_id, req), req.expected_review_token)

    def create_daily_brief_block(self, org_id, user_id, req):
        return self._confirm(org_id, user_id, self._create(org_id, user_id, None, req), req.expected_review_token)

    def update_event(self, org_id, user_id, link_id, req):
        return self._confirm(org_id, user_id, self._existing(org_id, user_id, link_id, req), req.expected_review_token)

    def cancel_event(self, org_id, user_id, link_id, *, expected_review_token=None):
        link = self._get_link(org_id, user_id, link_id, lock=True)
        if link.sync_status == CalendarSyncStatus.CANCELLED:
            return link
        return self._confirm(org_id, user_id, self._existing(org_id, user_id, link_id), expected_review_token)

    def _confirm(self, org_id, user_id, change, expected):
        link, payload = change.link, change.payload
        operation = payload["operation"]
        if operation == "CREATE" and link and link.sync_status == CalendarSyncStatus.SYNCED:
            return link
        if expected != change.preview.review_token:
            raise _conflict("The Calendar review changed. Preview this operation and confirm again.")
        ledger = ExternalOperations(self.db, org_id, user_id)
        if link and ledger.pending("CALENDAR", link.id):
            raise _conflict("Check the previous Calendar operation before making another change.")
        try:
            token = self._access_token(org_id, user_id, change.connection.id)
        except GoogleOAuthError as exc:
            raise HTTPException(502, "Reconnect Calendar before confirming this operation.") from exc
        if link is None:
            link = CalendarEventLink(organization_id=org_id, user_id=user_id,
                action_item_id=change.action.id if change.action else None, integration_connection_id=change.connection.id,
                google_calendar_id=payload["calendar_id"], idempotency_key=change.identity)
            self.db.add(link)
        if operation == "CREATE":
            if link.google_event_id and link.sync_status != CalendarSyncStatus.CANCELLED:
                raise _conflict("An event already exists. Review the existing event.")
            link.idempotency_key, link.google_event_id = change.identity, None
        link.dependency_manifest = change.manifest
        link.pending_event_json = None
        link.sync_status = {"CREATE": CalendarSyncStatus.PENDING, "UPDATE": CalendarSyncStatus.UPDATE_PENDING,
                            "DELETE": CalendarSyncStatus.CANCEL_PENDING}[operation]
        self.db.flush()
        action_fields = (change.action.title, change.action.description, change.action.due_date,
                         change.action.status) if change.action else None
        op = ledger.begin(channel="CALENDAR", operation=operation, target_id=link.id,
            connection_id=link.integration_connection_id, key=expected, reviewed_payload=payload,
            provider_ref=payload["event_id"], dependencies=change.manifest)
        # begin() committed the crash-recovery receipt and released the previous locks.
        try:
            if change.action:
                current = self._get_action(org_id, user_id, change.action.id, lock=True)
                if (current.title, current.description, current.due_date, current.status) != action_fields:
                    raise _conflict("The action changed. Preview Calendar again.")
            link = self._get_link(org_id, user_id, link.id, lock=True)
            if ledger.pending("CALENDAR", link.id, lock=True) != op or op.reviewed_payload is None:
                raise _conflict("The recorded approval changed. Preview Calendar again.")
            conn = self._get_connection(org_id, link.integration_connection_id, user_id)
            self.db.refresh(conn, with_for_update=True)
            self._get_connection(org_id, conn.id, user_id)
            if conn.account_email != payload["account_email"]:
                raise _conflict("The connected account changed. Preview Calendar again.")
            if change.manifest:
                WorkDependencies(self.db, org_id, user_id).require_fresh(change.manifest)
        except HTTPException:
            link.sync_status = CalendarSyncStatus.FAILED
            link.last_error = "The approval is out of date. Review Calendar again."
            ledger.fail(op, "STALE_APPROVAL", uncertain=False)
            raise
        args = {"access_token": token, "calendar_id": payload["calendar_id"]}
        event_id = payload["event_id"]
        try:
            if operation == "CREATE":
                event_id = self.calendar.create_event(**args, event=change.event,
                    idempotency_key=change.identity, approval_key=expected)
            elif operation == "UPDATE":
                patch = {**payload["patch"], **_approval_marker(expected)}
                self.calendar.update_event(**args, event_id=event_id, patch=patch, etag=payload["etag"])
            else:
                self.calendar.delete_event(**args, event_id=event_id, etag=payload["etag"])
        except CalendarClientError as exc:
            if not exc.uncertain:
                link.sync_status = CalendarSyncStatus.FAILED
            link.last_error = ("Outcome unknown. Check Google Calendar status." if exc.uncertain else
                               "Google declined the change. Review the current event or reconnect.")
            ledger.fail(op, exc.code, uncertain=exc.uncertain)
            if exc.code == "REMOTE_CONFLICT":
                raise _conflict("The Google event changed during confirmation. Preview the current event again.") from exc
            return link
        return self._finish(link, ledger, op, event_id, payload["after"])

    def _finish(self, link, ledger, op, event_id, after):
        if op.operation == "DELETE":
            self._remove_snapshot(link)
            link.sync_status = CalendarSyncStatus.CANCELLED
        else:
            link.google_event_id = event_id
            link.sync_status = CalendarSyncStatus.SYNCED
            self._save_created_source(link, after)
        link.last_error = None
        link.last_synced_at = datetime.now(timezone.utc)
        self.audit.record(org_id=link.organization_id, actor_id=link.user_id,
            action_type={"CREATE": ADD_CALENDAR_EVENT, "UPDATE": UPDATE_CALENDAR_EVENT,
                         "DELETE": CANCEL_CALENDAR_EVENT}[op.operation],
            target_type=_TARGET_TYPE, target_id=link.id,
            detail={"google_calendar_id": link.google_calendar_id, "google_event_id": event_id,
                    "operation_id": str(op.id)})
        ledger.succeed(op, event_id)
        return link

    def _remove_snapshot(self, link):
        snapshot = self.db.scalar(select(CalendarSource).where(
            CalendarSource.organization_id == link.organization_id,
            CalendarSource.integration_connection_id == link.integration_connection_id,
            CalendarSource.google_calendar_id == link.google_calendar_id,
            CalendarSource.google_event_id == link.google_event_id).with_for_update())
        if snapshot is not None:
            from app.core.services.fact_lifecycle import mark_fact_sources_removed
            from app.modules.cwi.services.source_proposal_service import discard_unapproved
            mark_fact_sources_removed(self.db, org_id=link.organization_id, owner_id=link.user_id,
                source_kind="calendar", source_ids=[snapshot.id])
            discard_unapproved(self.db, link.organization_id, "calendar", [snapshot.id])
            self.db.delete(snapshot)

    def retry(self, org_id, user_id, link_id, *, expected_review_token=None):
        """Reconcile a recorded operation by reading Google. Never dispatch a mutation here."""
        link = self._get_link(org_id, user_id, link_id, lock=True)
        ledger = ExternalOperations(self.db, org_id, user_id)
        op = ledger.pending("CALENDAR", link.id, lock=True)
        if op is None:
            if link.sync_status in (CalendarSyncStatus.SYNCED, CalendarSyncStatus.CANCELLED):
                return link
            raise _conflict("Preview and confirm a new Calendar change before trying again.")
        self._get_connection(org_id, link.integration_connection_id, user_id)
        if not op.reviewed_payload or not op.provider_ref:
            raise _conflict("The recorded approval is unavailable for reconciliation.")
        remote = self._read_event(org_id, user_id, link, op.provider_ref)
        if (op.operation == "DELETE" and remote is None) or (
            op.operation != "DELETE" and remote and _approval(remote) == op.request_key
        ):
            return self._finish(link, ledger, op, op.provider_ref, _snapshot(remote) if remote else None)
        link.last_error = "Google has not confirmed this operation. Check its status again."
        ledger.fail(op, "OUTCOME_UNKNOWN", uncertain=True)
        return link

    # -- Reads --------------------------------------------------------------

    def list_links(
        self, org_id: UUID, user_id: UUID
    ) -> list[CalendarEventLink]:
        """Return the user's calendar event links, newest first."""

        stmt = scope_select(
            select(CalendarEventLink), CalendarEventLink, org_id
        ).where(CalendarEventLink.user_id == user_id)
        stmt = stmt.order_by(
            CalendarEventLink.created_at.desc(),
            CalendarEventLink.id.desc(),
        )
        return list(self.db.execute(stmt).scalars().all())

    def get_link(
        self, org_id: UUID, user_id: UUID, link_id: UUID
    ) -> CalendarEventLink:
        """Return a single org-and-user-scoped link or ``404``."""

        return self._get_link(org_id, user_id, link_id)


__all__ = [
    "CalendarService",
    "derive_idempotency_key",
    "ADD_CALENDAR_EVENT",
    "UPDATE_CALENDAR_EVENT",
    "CANCEL_CALENDAR_EVENT",
]
