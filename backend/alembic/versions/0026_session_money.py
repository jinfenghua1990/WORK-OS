"""Let payments and expenses belong to the session they were spent in.

The project still keeps one income contract; the money records now carry the
meeting session so one contract can be matched with several dated sessions of
spending. Deleting a session never deletes money records, it only detaches them.
"""
from alembic import op
import sqlalchemy as sa

revision = "0026_session_money"
down_revision = "0025_project_sessions"
branch_labels = None
depends_on = None

TABLES = (("exhibition_payments", "ex_payment"), ("exhibition_expenses", "ex_expense"))


def upgrade():
    for table, short in TABLES:
        op.add_column(table, sa.Column("session_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            f"fk_{short}_session",
            table,
            "exhibition_project_sessions",
            ["session_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(f"ix_{table}_session_id", table, ["session_id"])


def downgrade():
    for table, short in TABLES:
        op.drop_index(f"ix_{table}_session_id", table_name=table)
        op.drop_constraint(f"fk_{short}_session", table, type_="foreignkey")
        op.drop_column(table, "session_id")
