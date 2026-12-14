"""Bind Copilot confirmations to persisted suggestions and context manifests."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0018_copilot_artifacts"
down_revision = "0017_fact_resolution"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("copilot_answer_logs", sa.Column("memory_context_json", postgresql.JSONB(),
        nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_table("copilot_artifacts",
        sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
        sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("manifest_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default="SUGGESTED"),
        sa.Column("result_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"], name="fk_copilot_artifact_owner"),
        sa.CheckConstraint("revision > 0", name="ck_copilot_artifact_revision"),
        sa.CheckConstraint("(status = 'SUGGESTED' AND result_id IS NULL) OR (status = 'CONFIRMED' AND result_id IS NOT NULL)", name="ck_copilot_artifact_result"))
    op.create_index("ix_copilot_artifacts_organization_id", "copilot_artifacts", ["organization_id"])
    op.create_index("ix_copilot_artifact_owner_status", "copilot_artifacts", ["organization_id", "user_id", "status"])


def downgrade():
    op.drop_table("copilot_artifacts")
    op.drop_column("copilot_answer_logs", "memory_context_json")
