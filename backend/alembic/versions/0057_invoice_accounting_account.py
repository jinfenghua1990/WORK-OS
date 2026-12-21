"""Add nullable accounting_account_id to invoices for subject selection and traceability.

Additive only: preserves full backwards compatibility with deployed revisions.
"""
from alembic import op

revision = "0057_invoice_accounting_account"
down_revision = "0056_historical_draft_reviews"
branch_labels = depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE invoices
        ADD COLUMN IF NOT EXISTS accounting_account_id BIGINT REFERENCES accounts(id)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_invoices_accounting_account_id
        ON invoices (accounting_account_id)
        """
    )


def downgrade() -> None:
    # Additive migration: intentionally no-op to preserve data safely.
    pass
