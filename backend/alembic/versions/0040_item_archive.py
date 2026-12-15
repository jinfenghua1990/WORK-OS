"""Editable item archive attributes."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0040_item_archive"
down_revision = "0039_ops_capacity_samples"
branch_labels = depends_on = None


def upgrade():
    op.add_column("items", sa.Column("archive_fields", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("items", "archive_fields")
