"""Add dedup_archived status to import_batches for automatic duplicate archival.

Revision ID: 0003_evidence_auto_dedup
Revises: 0002_stage1_l1_foundation
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0003_evidence_auto_dedup"
down_revision = "0002_stage1_l1_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_import_batches_import_batch_status_valid", "import_batches", type_="check")
    op.create_check_constraint(
        "ck_import_batches_import_batch_status_valid",
        "import_batches",
        "status IN ('uploaded', 'mapped', 'validated', 'confirmed', 'posted', 'dedup_archived', 'rejected')",
    )


def downgrade() -> None:
    op.execute("UPDATE import_batches SET status = 'validated' WHERE status = 'dedup_archived'")
    op.drop_constraint("ck_import_batches_import_batch_status_valid", "import_batches", type_="check")
    op.create_check_constraint(
        "ck_import_batches_import_batch_status_valid",
        "import_batches",
        "status IN ('uploaded', 'mapped', 'validated', 'confirmed', 'posted', 'rejected')",
    )
