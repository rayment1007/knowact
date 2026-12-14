"""Persist external write intent before dispatch; never infer success from absence."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.cwi.models import ExternalOperation


class ExternalOperations:
    def __init__(self, db: Session, org_id: UUID, user_id: UUID):
        self.db = db
        self.org_id = org_id
        self.user_id = user_id

    def pending(self, channel: str, target_id: UUID, *, lock: bool = False) -> ExternalOperation | None:
        query = select(ExternalOperation).where(
            ExternalOperation.organization_id == self.org_id, ExternalOperation.user_id == self.user_id,
            ExternalOperation.channel == channel, ExternalOperation.target_id == target_id,
            ExternalOperation.status.in_(("DISPATCHED", "UNCERTAIN")),
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return self.db.scalar(query)

    def begin(self, *, channel: str, operation: str, target_id: UUID, connection_id: UUID,
              key: str, reviewed_payload: dict, provider_ref: str | None = None,
              dependencies: dict | None = None) -> ExternalOperation:
        attempt = ExternalOperation(
            organization_id=self.org_id, user_id=self.user_id, target_id=target_id,
            connection_id=connection_id, channel=channel, operation=operation, request_key=key,
            reviewed_payload=reviewed_payload, provider_ref=provider_ref, dependencies=dependencies,
            status="DISPATCHED",
        )
        self.db.add(attempt)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(409, "This operation was already recorded. Check its outcome before continuing.") from exc
        # The next network call can succeed even if every subsequent local
        # write rolls back. A savepoint alone would lose this receipt.
        self.db.commit()
        return attempt

    def succeed(self, op: ExternalOperation, provider_ref: str | None = None) -> None:
        op.status = "SUCCEEDED"
        if provider_ref is not None:
            op.provider_ref = provider_ref
        op.error_code = None
        op.completed_at = datetime.now(timezone.utc)
        self.db.flush()

    def fail(self, op: ExternalOperation, code: str, *, uncertain: bool) -> None:
        op.status = "UNCERTAIN" if uncertain else "FAILED"
        op.error_code = code
        op.completed_at = None if uncertain else datetime.now(timezone.utc)
        self.db.flush()
        self.db.commit()
