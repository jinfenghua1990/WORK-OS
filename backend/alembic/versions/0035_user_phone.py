"""Add optional phone to existing user accounts.

Revision ID: 0035_user_phone
Revises: 0034_advance_split
"""
from alembic import op
import sqlalchemy as sa

revision = "0035_user_phone"
down_revision = "0034_advance_split"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "phone")
