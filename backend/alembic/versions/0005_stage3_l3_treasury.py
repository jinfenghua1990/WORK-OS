"""Stage 3: L3 financial business layer (bank, invoices, expenses, personal advances, tax reconciliation).

Revision ID: 0005_stage3_l3_treasury
Revises: 0004_stage2_l2_ledger
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_stage3_l3_treasury"
down_revision = "0004_stage2_l2_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. bank_accounts
    op.create_table(
        "bank_accounts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("account_code", sa.String(length=48), nullable=False),
        sa.Column("account_name", sa.String(length=128), nullable=False),
        sa.Column("bank_name", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("account_number_mask", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("gl_account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "account_code", name="uq_bank_accounts_entity_code"),
    )
    op.create_index("ix_bank_accounts_entity_id", "bank_accounts", ["entity_id"])

    # 2. bank_statements
    op.create_table(
        "bank_statements",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("bank_account_id", sa.BigInteger(), sa.ForeignKey("bank_accounts.id"), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("opening_balance", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("closing_balance", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("bank_account_id", "period_ym", name="uq_bank_statements_acct_period"),
        sa.CheckConstraint("status IN ('draft', 'reconciled')", name="ck_bank_statements_status_valid"),
    )

    # 3. bank_transactions (immutable raw fields + mutable processing dimensions locked after period close)
    op.create_table(
        "bank_transactions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("bank_account_id", sa.BigInteger(), sa.ForeignKey("bank_accounts.id"), nullable=False),
        sa.Column("import_batch_id", sa.BigInteger(), sa.ForeignKey("import_batches.id"), nullable=True),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        # Immutable raw 6-column bank statement fields
        sa.Column("tx_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("raw_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("counterparty_raw", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("raw_account_ref", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("source_system", sa.String(length=40), nullable=False, server_default="import"),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        # Financial processing dimensions (separate from raw fields, read-only once period closed)
        sa.Column("claim_status", sa.String(length=24), nullable=False, server_default="unclaimed"),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("claimed_subledger_item_id", sa.BigInteger(), sa.ForeignKey("subledger_items.id"), nullable=True),
        sa.Column("subledger_settlement_id", sa.BigInteger(), sa.ForeignKey("subledger_settlements.id"), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("processing_memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("claimed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "source_system", "source_key", name="uq_bank_tx_entity_source_key"),
        sa.CheckConstraint("direction IN ('in', 'out')", name="ck_bank_tx_direction_valid"),
        sa.CheckConstraint("amount > 0", name="ck_bank_tx_amount_positive"),
        sa.CheckConstraint(
            "claim_status IN ('unclaimed', 'pending_approval', 'claimed_subledger', 'claimed_suspense', 'ignored')",
            name="ck_bank_tx_claim_status_valid",
        ),
    )
    op.create_index("ix_bank_tx_entity_period", "bank_transactions", ["entity_id", "period_ym"])
    op.create_index("ix_bank_tx_claim_status", "bank_transactions", ["claim_status"])
    op.create_index("ix_bank_tx_bank_account", "bank_transactions", ["bank_account_id"])

    # DB Trigger enforcing immutability of raw bank transaction columns
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_bank_tx_raw_mutation()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.entity_id <> OLD.entity_id
               OR NEW.bank_account_id <> OLD.bank_account_id
               OR NEW.tx_date <> OLD.tx_date
               OR NEW.direction <> OLD.direction
               OR NEW.amount <> OLD.amount
               OR NEW.currency_code <> OLD.currency_code
               OR NEW.raw_summary <> OLD.raw_summary
               OR NEW.source_system <> OLD.source_system
               OR NEW.source_key <> OLD.source_key THEN
                RAISE EXCEPTION 'raw bank transaction columns are immutable; only financial processing dimensions may be updated';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_bank_transactions_raw_immutable
        BEFORE UPDATE ON bank_transactions
        FOR EACH ROW EXECUTE FUNCTION prevent_bank_tx_raw_mutation();
        """
    )

    # 4. invoices (strict input/output isolation, blue/red linkage, optional source_order_refs)
    op.create_table(
        "invoices",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("direction", sa.String(length=12), nullable=False),
        sa.Column("invoice_no", sa.String(length=64), nullable=False),
        sa.Column("invoice_code", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("invoice_type", sa.String(length=64), nullable=False, server_default="数电普通发票"),
        sa.Column("is_red", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("original_invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id"), nullable=True),
        sa.Column("original_invoice_no", sa.String(length=64), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("counterparty_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("exchange_rate", sa.Numeric(20, 8), nullable=False, server_default="1"),
        sa.Column("amount_excl_tax", sa.Numeric(20, 4), nullable=False),
        sa.Column("tax_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("total_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("base_amount_excl_tax", sa.Numeric(20, 4), nullable=False),
        sa.Column("base_tax_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("base_total_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("tax_status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("tax_cert_period_ym", sa.String(length=7), nullable=True),
        sa.Column("tax_cert_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("tax_cert_evidence_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "source_order_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        sa.Column("import_batch_id", sa.BigInteger(), sa.ForeignKey("import_batches.id"), nullable=True),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("source_system", sa.String(length=40), nullable=False, server_default="import"),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "direction", "invoice_no", name="uq_invoices_entity_dir_no"),
        sa.CheckConstraint("direction IN ('input', 'output')", name="ck_invoices_direction_valid"),
        sa.CheckConstraint(
            "tax_status IN ('pending', 'verified_deductible', 'non_deductible', 'void')",
            name="ck_invoices_tax_status_valid",
        ),
        sa.CheckConstraint("exchange_rate > 0", name="ck_invoices_rate_positive"),
        sa.CheckConstraint("(is_red = false AND total_amount > 0) OR (is_red = true AND total_amount < 0)", name="ck_invoices_red_sign"),
    )
    op.create_index("ix_invoices_entity_dir_period", "invoices", ["entity_id", "direction", "period_ym"])
    op.create_index("ix_invoices_party_id", "invoices", ["party_id"])
    op.create_index("ix_invoices_tax_status", "invoices", ["tax_status"])

    # 5. invoice_lines (multi-tax-rate single invoice support)
    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("item_name", sa.String(length=255), nullable=False, server_default="默认应税明细"),
        sa.Column("tax_rate", sa.Numeric(10, 6), nullable=False, server_default="0.130000"),
        sa.Column("amount_excl_tax", sa.Numeric(20, 4), nullable=False),
        sa.Column("tax_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("total_amount", sa.Numeric(20, 4), nullable=False),
        sa.UniqueConstraint("invoice_id", "line_no", name="uq_invoice_lines_inv_lineno"),
        sa.CheckConstraint("tax_rate >= 0 AND tax_rate <= 1", name="ck_invoice_lines_tax_rate_range"),
    )
    op.create_index("ix_invoice_lines_invoice_id", "invoice_lines", ["invoice_id"])

    # 6. invoice_tax_events
    op.create_table(
        "invoice_tax_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=False),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("tax_period_ym", sa.String(length=7), nullable=False),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("approval_request_id", sa.BigInteger(), sa.ForeignKey("approval_requests.id"), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_invoice_tax_events_invoice_id", "invoice_tax_events", ["invoice_id"])

    # 7. invoice_subledger_links (M:N; invoice link != payment != tax deduction)
    op.create_table(
        "invoice_subledger_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subledger_item_id", sa.BigInteger(), sa.ForeignKey("subledger_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("linked_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("linked_amount > 0", name="ck_inv_subledger_links_amt_pos"),
    )
    op.create_index("ix_inv_subledger_links_invoice", "invoice_subledger_links", ["invoice_id"])
    op.create_index("ix_inv_subledger_links_subledger", "invoice_subledger_links", ["subledger_item_id"])

    # 8. operating_expenses
    op.create_table(
        "operating_expenses",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("expense_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id"), nullable=True),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("allocated_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("allocation_status", sa.String(length=16), nullable=False, server_default="unallocated"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_operating_expenses_amount_positive"),
        sa.CheckConstraint("allocated_amount >= 0 AND allocated_amount <= amount", name="ck_operating_expenses_alloc_range"),
        sa.CheckConstraint(
            "allocation_status IN ('unallocated', 'partial', 'allocated')",
            name="ck_operating_expenses_alloc_status",
        ),
    )
    op.create_index("ix_operating_expenses_entity_period", "operating_expenses", ["entity_id", "period_ym"])

    # 9. expense_allocations (dimension reclassification in open period; supports recall)
    op.create_table(
        "expense_allocations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("allocation_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("expense_id", sa.BigInteger(), sa.ForeignKey("operating_expenses.id"), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("allocation_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("target_business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("target_project_id", sa.BigInteger(), nullable=True),
        sa.Column("allocation_ratio", sa.Numeric(10, 6), nullable=False),
        sa.Column("allocated_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("recall_journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recalled_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("recalled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("allocated_amount > 0", name="ck_expense_allocations_amt_positive"),
        sa.CheckConstraint("allocation_ratio > 0 AND allocation_ratio <= 1", name="ck_expense_allocations_ratio_range"),
        sa.CheckConstraint("status IN ('active', 'recalled')", name="ck_expense_allocations_status"),
    )
    op.create_index("ix_expense_allocations_expense_id", "expense_allocations", ["expense_id"])

    # 10. personal_advances (strictly separate from company bank pool)
    op.create_table(
        "personal_advances",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("advance_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("employee_party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=False),
        sa.Column("claim_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("total_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column("employee_subledger_item_id", sa.BigInteger(), sa.ForeignKey("subledger_items.id"), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("posted_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("total_amount > 0", name="ck_personal_advances_amount_positive"),
        sa.CheckConstraint(
            "status IN ('draft', 'pending_approval', 'posted', 'settled', 'rejected')",
            name="ck_personal_advances_status_valid",
        ),
    )
    op.create_index("ix_personal_advances_entity_period", "personal_advances", ["entity_id", "period_ym"])

    # 11. personal_advance_items (HARD RULE: invoice_id NOT NULL -> no invoice, no reimbursement!)
    op.create_table(
        "personal_advance_items",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("advance_id", sa.BigInteger(), sa.ForeignKey("personal_advances.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.BigInteger(), sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("claim_mode", sa.String(length=20), nullable=False, server_default="expense"),
        sa.Column("expense_account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=True),
        sa.Column("target_ap_subledger_id", sa.BigInteger(), sa.ForeignKey("subledger_items.id"), nullable=True),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("is_active_binding", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("advance_id", "line_no", name="uq_personal_advance_items_lineno"),
        sa.CheckConstraint("amount > 0", name="ck_personal_advance_items_amt_pos"),
        sa.CheckConstraint("claim_mode IN ('expense', 'ap_transfer')", name="ck_personal_advance_items_mode"),
        sa.CheckConstraint(
            "(claim_mode = 'expense' AND expense_account_id IS NOT NULL) OR (claim_mode = 'ap_transfer' AND target_ap_subledger_id IS NOT NULL)",
            name="ck_personal_advance_items_mode_target",
        ),
    )
    op.create_index("ix_personal_advance_items_advance_id", "personal_advance_items", ["advance_id"])
    # Partial unique index preventing duplicate active reimbursement binding for the same input invoice
    op.execute(
        """
        CREATE UNIQUE INDEX uq_personal_advance_active_invoice
        ON personal_advance_items (invoice_id)
        WHERE is_active_binding = true;
        """
    )

    # 12. tax_reconciliation_periods
    op.create_table(
        "tax_reconciliation_periods",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("tax_rate", sa.Numeric(10, 6), nullable=False, server_default="0.130000"),
        sa.Column("taxable_sales_excl_tax", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("blue_output_excl_tax", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("red_output_excl_tax", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("net_invoiced_excl_tax", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("unbilled_adjustment", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("closing_unbilled_pool", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "period_ym", "tax_rate", name="uq_tax_recon_entity_period_rate"),
        sa.CheckConstraint("status IN ('draft', 'confirmed')", name="ck_tax_recon_status_valid"),
        sa.CheckConstraint("tax_rate >= 0 AND tax_rate <= 1", name="ck_tax_recon_rate_range"),
    )

    # 13. tax_unbilled_cohorts (FIFO pool batches)
    op.create_table(
        "tax_unbilled_cohorts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("source_period_ym", sa.String(length=7), nullable=False),
        sa.Column("tax_rate", sa.Numeric(10, 6), nullable=False),
        sa.Column("original_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("remaining_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("reconciliation_period_id", sa.BigInteger(), sa.ForeignKey("tax_reconciliation_periods.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("original_amount > 0", name="ck_tax_cohorts_orig_positive"),
        sa.CheckConstraint("remaining_amount >= 0 AND remaining_amount <= original_amount", name="ck_tax_cohorts_rem_range"),
    )
    op.create_index("ix_tax_cohorts_fifo", "tax_unbilled_cohorts", ["entity_id", "tax_rate", "source_period_ym"])

    # 14. tax_unbilled_offsets (FIFO consumption records)
    op.create_table(
        "tax_unbilled_offsets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("reconciliation_period_id", sa.BigInteger(), sa.ForeignKey("tax_reconciliation_periods.id"), nullable=False),
        sa.Column("cohort_id", sa.BigInteger(), sa.ForeignKey("tax_unbilled_cohorts.id"), nullable=False),
        sa.Column("offset_period_ym", sa.String(length=7), nullable=False),
        sa.Column("offset_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("offset_amount > 0", name="ck_tax_offsets_amt_positive"),
    )
    op.create_index("ix_tax_offsets_recon", "tax_unbilled_offsets", ["reconciliation_period_id"])
    op.create_index("ix_tax_offsets_cohort", "tax_unbilled_offsets", ["cohort_id"])


def downgrade() -> None:
    op.drop_table("tax_unbilled_offsets")
    op.drop_table("tax_unbilled_cohorts")
    op.drop_table("tax_reconciliation_periods")
    op.execute("DROP INDEX IF EXISTS uq_personal_advance_active_invoice;")
    op.drop_table("personal_advance_items")
    op.drop_table("personal_advances")
    op.drop_table("expense_allocations")
    op.drop_table("operating_expenses")
    op.drop_table("invoice_subledger_links")
    op.drop_table("invoice_tax_events")
    op.drop_table("invoice_lines")
    op.drop_table("invoices")
    op.execute("DROP TRIGGER IF EXISTS trg_bank_transactions_raw_immutable ON bank_transactions;")
    op.execute("DROP FUNCTION IF EXISTS prevent_bank_tx_raw_mutation();")
    op.drop_table("bank_transactions")
    op.drop_table("bank_statements")
    op.drop_table("bank_accounts")
