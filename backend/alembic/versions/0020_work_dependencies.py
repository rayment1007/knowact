"""Bind reviewed work to the sources and fact versions used to create it."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020_work_dependencies"
down_revision = "0019_calendar_instance"
branch_labels = None
depends_on = None

TABLES = ("source_proposals", "action_items", "email_drafts", "calendar_event_links")


def upgrade():
    for table in TABLES:
        op.add_column(table, sa.Column("dependency_manifest", JSONB(none_as_null=True), nullable=True))


def downgrade():
    for table in reversed(TABLES):
        op.drop_column(table, "dependency_manifest")
