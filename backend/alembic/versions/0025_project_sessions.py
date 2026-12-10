"""Add meeting sessions so one project can hold several scheduled sessions.

The project row keeps the contract and money records; sessions only carry the
schedule facts. Existing projects are backfilled with one session so the ledger
and calendar keep reading a single schedule source.
"""
from alembic import op
import sqlalchemy as sa

revision = "0025_project_sessions"
down_revision = "0024_meeting_fields"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "exhibition_project_sessions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("session_on", sa.Date(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=True),
        sa.Column("end_time", sa.Time(), nullable=True),
        sa.Column("meeting_mode", sa.String(length=8), nullable=True),
        sa.Column("city", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("venue", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["exhibition_projects.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "meeting_mode IS NULL OR meeting_mode IN ('online', 'offline')",
            name="ck_exhibition_session_meeting_mode",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_exhibition_session_project_date",
        "exhibition_project_sessions",
        ["project_id", "session_on"],
    )
    op.execute(sa.text(
        "INSERT INTO exhibition_project_sessions "
        "(project_id, session_on, start_time, end_time, meeting_mode, city, venue, note) "
        "SELECT id, starts_on, start_time, end_time, meeting_mode, city, venue, '' "
        "FROM exhibition_projects WHERE starts_on IS NOT NULL"
    ))


def downgrade():
    op.drop_index("ix_exhibition_session_project_date", table_name="exhibition_project_sessions")
    op.drop_table("exhibition_project_sessions")
