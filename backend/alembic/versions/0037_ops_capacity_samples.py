"""Daily, non-business capacity telemetry; retains no credentials or payloads."""
from alembic import op
import sqlalchemy as sa

revision = "0037_ops_capacity_samples"
down_revision = "0036_raw_payload_archive"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ops_capacity_samples",
        sa.Column("target_key", sa.String(64), nullable=False),
        sa.Column("sample_day", sa.Date(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_bytes", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("target_key", "sample_day"),
        sa.CheckConstraint("used_bytes >= 0", name="ops_capacity_nonnegative"),
    )


def downgrade():
    op.drop_table("ops_capacity_samples")
