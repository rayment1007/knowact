"""Apply the owner's raw-email policy at import and before showing retained records."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.modules.cwi.models import EmailMessageRecord, IntegrationConnection, RawEmailRetentionPolicy


def retention_policy(db, org_id, user_id):
    return db.scalar(select(RawEmailRetentionPolicy).where(RawEmailRetentionPolicy.organization_id == org_id,
        RawEmailRetentionPolicy.user_id == user_id))


def apply_retention(db, org_id, user_id, policy):
    if policy is None:
        return
    owned_connections = select(IntegrationConnection.id).where(IntegrationConnection.organization_id == org_id,
        IntegrationConnection.user_id == user_id)
    records = update(EmailMessageRecord).where(EmailMessageRecord.organization_id == org_id,
        EmailMessageRecord.integration_connection_id.in_(owned_connections), EmailMessageRecord.stored_raw.is_(True))
    if policy.mode != "EXTRACTED_ONLY":
        if policy.retention_window_days is None:
            return
        cutoff = datetime.now(timezone.utc) - timedelta(days=policy.retention_window_days)
        records = records.where(EmailMessageRecord.received_at < cutoff)
    db.execute(records.values(stored_raw=False).execution_options(synchronize_session="fetch"))
