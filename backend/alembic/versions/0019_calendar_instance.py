"""Preserve the provider's recurring-instance marker on Calendar snapshots."""
from alembic import op
import sqlalchemy as sa


revision = "0019_calendar_instance"
down_revision = "0018_copilot_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("calendar_sources", sa.Column("is_recurring_instance", sa.Boolean(),
                                               nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("calendar_sources", "is_recurring_instance")
