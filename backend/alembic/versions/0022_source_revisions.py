"""Keep immutable editions of edited manual notes."""
from alembic import op
import sqlalchemy as sa

revision = "0022_source_revisions"
down_revision = "0021_semantic_sources"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("source_items", sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("classification_results", sa.Column("source_revision", sa.Integer(), nullable=False, server_default="1"))
    for table in ("source_proposals", "knowledge_items"):
        op.add_column(table, sa.Column("source_revision", sa.Integer(), nullable=True))
    op.create_table("manual_note_revisions",
        sa.Column("source_item_id", sa.Uuid(), sa.ForeignKey("source_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_manual_note_revisions_organization_id", "manual_note_revisions", ["organization_id"])


def downgrade():
    op.drop_table("manual_note_revisions")
    for table in ("source_proposals", "knowledge_items"):
        op.drop_column(table, "source_revision")
    op.drop_column("classification_results", "source_revision")
    op.drop_column("source_items", "revision")
