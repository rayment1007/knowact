"""Index source removal records by organization."""

from alembic import op

revision = "0025_source_removal_org_index"
down_revision = "0024_source_removals"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_source_removals_organization_id", "source_removals", ["organization_id"])


def downgrade():
    op.drop_index("ix_source_removals_organization_id", table_name="source_removals")
