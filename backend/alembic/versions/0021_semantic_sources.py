"""Owner-scoped embeddings for searchable workspace sources and memory."""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from app.config import get_settings


revision = "0021_semantic_sources"
down_revision = "0020_work_dependencies"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("workspace_search_vectors",
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("entry_id", sa.String(36), nullable=False),
        sa.Column("part", sa.Integer(), nullable=False),
        sa.Column("model_key", sa.String(160), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("embedding", Vector(get_settings().embedding_dimension), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "owner_id", "kind", "entry_id", "part"),
    )


def downgrade():
    op.drop_table("workspace_search_vectors")
