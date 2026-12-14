"""Persist content-free source removal lineage and recoverable binary receipts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0024_source_removals"
down_revision = "0023_external_operations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("source_removals",
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_kind", sa.String(16), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("origin_key", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64)),
        sa.Column("related_ids", postgresql.JSONB(), nullable=False),
        sa.Column("pending_storage_key", sa.String(512)),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "source_kind", "source_id"))
    op.create_index("ix_source_removals_origin_key", "source_removals", ["origin_key"])


def downgrade():
    op.drop_table("source_removals")
