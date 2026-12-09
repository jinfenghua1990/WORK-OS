"""Extend the approval type domain for the redesigned bank transaction claims.

Revision ID: 0011_approval_types_bank_tx
Revises: 0010_bank_tx_accounting_mode
Create Date: 2026-12-09

The direct-account, internal-transfer and suspense-reclassification claims each register a draft
journal entry that must pass dual approval. They therefore need their own approval types; the
original CHECK constraint only allowed the six legacy types, which made every new claim fail at
INSERT time.
"""

from __future__ import annotations

from alembic import op

revision = "0011_approval_types_bank_tx"
down_revision = "0010_bank_tx_accounting_mode"
branch_labels = None
depends_on = None

_LEGACY_TYPES = (
    "'period_close', 'manual_journal', 'opening_journal', 'bank_settlement', "
    "'tax_cert_change', 'personal_advance_post'"
)
_NEW_TYPES = _LEGACY_TYPES + ", 'bank_tx_direct', 'bank_tx_transfer', 'bank_tx_reclass'"

_DROP_EXISTING = """
DO $$
DECLARE
    cname text;
BEGIN
    FOR cname IN
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE rel.relname = 'approval_requests'
          AND con.contype = 'c'
          AND pg_get_constraintdef(con.oid) ILIKE '%approval_type%'
    LOOP
        EXECUTE format('ALTER TABLE approval_requests DROP CONSTRAINT %I', cname);
    END LOOP;
END $$;
"""


def upgrade() -> None:
    op.execute(_DROP_EXISTING)
    op.execute(
        "ALTER TABLE approval_requests ADD CONSTRAINT ck_approval_requests_type_valid "
        f"CHECK (approval_type IN ({_NEW_TYPES}))"
    )


def downgrade() -> None:
    # Rows of the new types cannot be represented in the legacy domain; cancel them explicitly
    # so the downgrade never fails on live data.
    op.execute(
        "UPDATE approval_requests SET status = 'cancelled' "
        "WHERE approval_type IN ('bank_tx_direct', 'bank_tx_transfer', 'bank_tx_reclass') "
        "AND status = 'pending'"
    )
    op.execute(_DROP_EXISTING)
    op.execute(
        "ALTER TABLE approval_requests ADD CONSTRAINT ck_approval_requests_type_valid "
        f"CHECK (approval_type IN ({_LEGACY_TYPES}))"
    )
