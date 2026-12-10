"""Add meeting time window and customer / association names.

Dates stay in starts_on / ends_on so calendar and duration logic is unchanged.
start_time and end_time hold the daily meeting window. Customer and association
names are captured on the project until they are linked to the party archive.
"""
from alembic import op
import sqlalchemy as sa

revision = "0024_meeting_fields"
down_revision = "0023_meeting_mode"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("exhibition_projects", sa.Column("start_time", sa.Time(), nullable=True))
    op.add_column("exhibition_projects", sa.Column("end_time", sa.Time(), nullable=True))
    op.add_column("exhibition_projects", sa.Column("customer_name", sa.String(length=128), nullable=True))
    op.add_column("exhibition_projects", sa.Column("association_name", sa.String(length=128), nullable=True))


def downgrade():
    op.drop_column("exhibition_projects", "association_name")
    op.drop_column("exhibition_projects", "customer_name")
    op.drop_column("exhibition_projects", "end_time")
    op.drop_column("exhibition_projects", "start_time")
