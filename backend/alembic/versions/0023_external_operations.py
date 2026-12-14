"""Durable receipts for reviewed Gmail and Calendar writes."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0023_external_operations"
down_revision = "0022_source_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("email_drafts", sa.Column("approved_review_token", sa.String(64)))
    op.create_table(
        "external_operations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("request_key", sa.String(255), nullable=False),
        sa.Column("reviewed_payload", postgresql.JSONB(none_as_null=True)),
        sa.Column("dependencies", postgresql.JSONB(none_as_null=True)),
        sa.Column("provider_ref", sa.Text()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('DISPATCHED','UNCERTAIN','SUCCEEDED','FAILED')",
                           name="ck_external_operations_status"),
    )
    op.create_index("ix_external_operations_organization_id", "external_operations", ["organization_id"])
    scope = ["organization_id", "user_id"]
    op.create_index("ix_external_operations_actor", "external_operations", scope + ["approved_at"])
    target = scope + ["channel", "target_id"]
    for index, columns, predicate in (
        ("uq_external_operations_pending", target, "status IN ('DISPATCHED','UNCERTAIN')"),
        ("uq_external_operations_request", target + ["operation", "request_key"], "status <> 'FAILED'"),
    ):
        op.create_index(index, "external_operations", columns, unique=True,
                        postgresql_where=sa.text(predicate), sqlite_where=sa.text(predicate))


def downgrade():
    op.drop_table("external_operations")
    op.drop_column("email_drafts", "approved_review_token")
