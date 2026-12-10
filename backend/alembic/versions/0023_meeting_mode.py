"""Add online/offline meeting mode to conference projects.

The existing project_type keeps "meeting"; meeting_mode only applies to those
rows. Historical meetings default to offline so filters and labels stay stable.
"""
from alembic import op
import sqlalchemy as sa

revision = "0023_meeting_mode"
down_revision = "0022_expense_installments"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("exhibition_projects", sa.Column("meeting_mode", sa.String(length=8), nullable=True))
    op.execute(sa.text(
        "UPDATE exhibition_projects SET meeting_mode='offline' "
        "WHERE project_type='meeting' AND meeting_mode IS NULL"
    ))
    op.create_check_constraint(
        "ck_exhibition_meeting_mode",
        "exhibition_projects",
        "meeting_mode IS NULL OR meeting_mode IN ('online', 'offline')",
    )


def downgrade():
    op.drop_constraint("ck_exhibition_meeting_mode", "exhibition_projects", type_="check")
    op.drop_column("exhibition_projects", "meeting_mode")
