"""Stage 2 L2 financial accounting engine: CoA, periods, balanced journals, subledger, FX settlements & dual-person approvals.

Revision ID: 0004_stage2_l2_ledger
Revises: 0003_evidence_auto_dedup
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_stage2_l2_ledger"
down_revision = "0003_evidence_auto_dedup"
branch_labels = None
depends_on = None


SEED_ACCOUNTS = [
    # Assets
    ("1001", "库存现金", "asset", "debit", None, False, False, False),
    ("1002", "银行存款", "asset", "debit", None, False, False, False),
    ("1012", "其他货币资金（支付宝/微信/平台钱包）", "asset", "debit", None, False, False, False),
    ("1122", "应收账款", "asset", "debit", None, True, True, False),
    ("1123", "预付账款", "asset", "debit", None, True, True, False),
    ("1221", "其他应收款", "asset", "debit", None, True, False, False),
    ("1403", "原材料（包材与耗材）", "asset", "debit", None, False, True, False),
    ("1405", "库存商品（咖啡成品）", "asset", "debit", None, False, True, False),
    ("1406", "发出商品（展会样品与在途）", "asset", "debit", None, False, True, True),
    ("1601", "固定资产", "asset", "debit", None, False, False, False),
    # Suspense
    ("1999", "待分类资金往来（暂挂科目）", "suspense", "debit", None, False, False, False),
    # Liabilities
    ("2202", "应付账款", "liability", "credit", None, True, True, False),
    ("2203", "预收账款（合同负债）", "liability", "credit", None, True, True, False),
    ("2211", "应付职工薪酬", "liability", "credit", None, False, False, False),
    ("222101", "应交税费-应交增值税（进项税额）", "liability", "debit", "2221", False, False, False),
    ("222102", "应交税费-应交增值税（销项税额）", "liability", "credit", "2221", False, False, False),
    ("222103", "应交税费-未开票销项税额", "liability", "credit", "2221", False, False, False),
    ("222104", "应交税费-进项税额转出", "liability", "credit", "2221", False, False, False),
    ("2241", "其他应付款（含员工个人垫付）", "liability", "credit", None, True, False, False),
    # Equity
    ("4001", "实收资本", "equity", "credit", None, False, False, False),
    ("4103", "本年利润", "equity", "credit", None, False, False, False),
    ("4104", "利润分配-未分配利润", "equity", "credit", None, False, False, False),
    # Revenue
    ("6001", "主营业务收入", "revenue", "credit", None, False, True, True),
    ("6051", "其他业务收入", "revenue", "credit", None, False, True, False),
    # Expenses / COGS
    ("6401", "主营业务成本", "expense", "debit", None, False, True, True),
    ("660101", "销售费用-包装耗材费", "expense", "debit", "6601", False, True, False),
    ("660102", "销售费用-展会及样品费", "expense", "debit", "6601", False, True, True),
    ("660103", "销售费用-物流快递费", "expense", "debit", "6601", False, True, False),
    ("660104", "销售费用-平台推广与佣金", "expense", "debit", "6601", False, True, False),
    ("6602", "管理费用（房租/办公/折旧等）", "expense", "debit", None, False, True, False),
    ("660301", "财务费用-银行手续费", "expense", "debit", "6603", False, False, False),
    ("660302", "财务费用-汇兑损益", "expense", "debit", "6603", False, False, False),
]


def upgrade() -> None:
    # 1. accounts
    op.create_table(
        "accounts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("normal_side", sa.String(length=8), nullable=False),
        sa.Column("parent_code", sa.String(length=32), nullable=True),
        sa.Column("requires_party", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("requires_business_line", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("requires_project", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "category IN ('asset', 'liability', 'equity', 'revenue', 'expense', 'suspense')",
            name="ck_accounts_category_valid",
        ),
        sa.CheckConstraint("normal_side IN ('debit', 'credit')", name="ck_accounts_normal_side_valid"),
    )
    op.create_index("ix_accounts_category", "accounts", ["category"])

    # 2. accounting_periods
    op.create_table(
        "accounting_periods",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column("is_opening", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column(
            "close_checklist_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "period_ym", name="uq_accounting_period_entity_ym"),
        sa.CheckConstraint(
            "status IN ('open', 'closing_pending', 'closed')",
            name="ck_accounting_periods_status_valid",
        ),
        sa.CheckConstraint("period_ym ~ '^[0-9]{4}-[0-9]{2}$'", name="ck_accounting_periods_ym_format"),
    )
    op.create_index("ix_accounting_periods_entity_id", "accounting_periods", ["entity_id"])
    op.create_index("ix_accounting_periods_status", "accounting_periods", ["status"])

    # 3. journal_entries
    op.create_table(
        "journal_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entry_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("entry_type", sa.String(length=20), nullable=False, server_default="manual"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(length=64), nullable=True),
        sa.Column("source_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("total_base_debit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("total_base_credit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=True),
        sa.Column("reversed_by_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("reverses_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("posted_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "entry_type IN ('opening', 'auto', 'manual', 'reversal')",
            name="ck_journal_entries_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'posted', 'reversed')",
            name="ck_journal_entries_status_valid",
        ),
        sa.CheckConstraint(
            "status = 'draft' OR total_base_debit = total_base_credit",
            name="ck_journal_entries_posted_balanced",
        ),
    )
    op.create_index("ix_journal_entries_entity_period", "journal_entries", ["entity_id", "period_ym"])
    op.create_index("ix_journal_entries_status", "journal_entries", ["status"])

    # 4. journal_lines
    op.create_table(
        "journal_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=True),
        sa.Column("memo", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("orig_debit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("orig_credit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("exchange_rate", sa.Numeric(20, 8), nullable=False, server_default="1"),
        sa.Column("rate_date", sa.Date(), nullable=True),
        sa.Column("rate_source", sa.String(length=64), nullable=True),
        sa.Column("base_debit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("base_credit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.UniqueConstraint("entry_id", "line_no", name="uq_journal_lines_entry_lineno"),
        sa.CheckConstraint("orig_debit >= 0 AND orig_credit >= 0", name="ck_journal_lines_orig_nonneg"),
        sa.CheckConstraint("base_debit >= 0 AND base_credit >= 0", name="ck_journal_lines_base_nonneg"),
        sa.CheckConstraint("exchange_rate > 0", name="ck_journal_lines_rate_positive"),
        sa.CheckConstraint("NOT (orig_debit > 0 AND orig_credit > 0)", name="ck_journal_lines_single_side"),
    )
    op.create_index("ix_journal_lines_entry_id", "journal_lines", ["entry_id"])
    op.create_index("ix_journal_lines_account_id", "journal_lines", ["account_id"])
    op.create_index("ix_journal_lines_party_id", "journal_lines", ["party_id"])

    # DB triggers enforcing posted journal immutability (only posted -> reversed transition allowed)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_posted_journal_mutation()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF OLD.status IN ('posted', 'reversed') THEN
                    RAISE EXCEPTION 'posted or reversed journal_entries cannot be deleted; create a reversal entry instead';
                END IF;
                RETURN OLD;
            END IF;

            IF OLD.status = 'reversed' THEN
                RAISE EXCEPTION 'reversed journal_entries are immutable';
            END IF;

            IF OLD.status = 'posted' THEN
                IF NEW.status = 'reversed'
                   AND NEW.reversed_by_entry_id IS NOT NULL
                   AND NEW.entry_no = OLD.entry_no
                   AND NEW.entity_id = OLD.entity_id
                   AND NEW.entry_date = OLD.entry_date
                   AND NEW.period_ym = OLD.period_ym
                   AND NEW.entry_type = OLD.entry_type
                   AND NEW.total_base_debit = OLD.total_base_debit
                   AND NEW.total_base_credit = OLD.total_base_credit THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'posted journal_entries are immutable; create a reversal entry instead';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_journal_entries_immutable
        BEFORE UPDATE OR DELETE ON journal_entries
        FOR EACH ROW EXECUTE FUNCTION prevent_posted_journal_mutation();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_posted_journal_line_mutation()
        RETURNS trigger AS $$
        DECLARE
            v_status varchar(16);
            v_entry_id bigint;
        BEGIN
            v_entry_id := COALESCE(NEW.entry_id, OLD.entry_id);
            SELECT status INTO v_status FROM journal_entries WHERE id = v_entry_id;
            IF v_status IN ('posted', 'reversed') THEN
                RAISE EXCEPTION 'journal_lines belonging to a posted or reversed entry are immutable';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_journal_lines_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON journal_lines
        FOR EACH ROW EXECUTE FUNCTION prevent_posted_journal_line_mutation();
        """
    )

    # 5. subledger_items
    op.create_table(
        "subledger_items",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("item_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("item_type", sa.String(length=24), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("business_line_id", sa.BigInteger(), sa.ForeignKey("business_lines.id"), nullable=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("parties.id"), nullable=False),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("source_type", sa.String(length=64), nullable=True),
        sa.Column("source_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("doc_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("orig_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("exchange_rate", sa.Numeric(20, 8), nullable=False, server_default="1"),
        sa.Column("base_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("settled_orig_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("settled_base_amount", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "item_type IN ('ar', 'ap', 'employee_ap', 'advance_in', 'advance_out')",
            name="ck_subledger_items_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'partial', 'settled', 'cancelled')",
            name="ck_subledger_items_status_valid",
        ),
        sa.CheckConstraint("orig_amount > 0 AND base_amount > 0", name="ck_subledger_items_amount_positive"),
        sa.CheckConstraint("exchange_rate > 0", name="ck_subledger_items_rate_positive"),
        sa.CheckConstraint(
            "settled_orig_amount >= 0 AND settled_orig_amount <= orig_amount",
            name="ck_subledger_items_settled_range",
        ),
    )
    op.create_index("ix_subledger_items_entity_type", "subledger_items", ["entity_id", "item_type"])
    op.create_index("ix_subledger_items_party_id", "subledger_items", ["party_id"])
    op.create_index("ix_subledger_items_status", "subledger_items", ["status"])

    # 6. subledger_settlements
    op.create_table(
        "subledger_settlements",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("settlement_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("subledger_item_id", sa.BigInteger(), sa.ForeignKey("subledger_items.id"), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("currency_code", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("settled_orig_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("settlement_rate", sa.Numeric(20, 8), nullable=False, server_default="1"),
        sa.Column("bank_base_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("book_base_amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("realized_fx_diff", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("cash_account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("fx_account_id", sa.BigInteger(), sa.ForeignKey("accounts.id"), nullable=True),
        sa.Column("journal_entry_id", sa.BigInteger(), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("settled_orig_amount > 0", name="ck_settlements_orig_positive"),
        sa.CheckConstraint("settlement_rate > 0", name="ck_settlements_rate_positive"),
        sa.CheckConstraint("bank_base_amount > 0 AND book_base_amount > 0", name="ck_settlements_base_positive"),
    )
    op.create_index("ix_subledger_settlements_item_id", "subledger_settlements", ["subledger_item_id"])
    op.create_index("ix_subledger_settlements_entity_period", "subledger_settlements", ["entity_id", "period_ym"])

    # 7. approval_requests (hard DB constraint forbidding self-approval)
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("request_no", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=True),
        sa.Column("approval_type", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=48), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("request_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("approved_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "approval_type IN ('period_close', 'manual_journal', 'opening_journal', 'bank_settlement', 'tax_cert_change', 'personal_advance_post')",
            name="ck_approval_requests_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')",
            name="ck_approval_requests_status_valid",
        ),
        sa.CheckConstraint(
            "approved_by IS NULL OR approved_by <> requested_by",
            name="ck_approval_requests_no_self_approval",
        ),
    )
    op.create_index("ix_approval_requests_status", "approval_requests", ["status"])
    op.create_index("ix_approval_requests_target", "approval_requests", ["target_type", "target_id"])

    # Seed standard Chart of Accounts (reference master data, zero simulated transactions)
    accounts_table = sa.table(
        "accounts",
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("category", sa.String),
        sa.column("normal_side", sa.String),
        sa.column("parent_code", sa.String),
        sa.column("requires_party", sa.Boolean),
        sa.column("requires_business_line", sa.Boolean),
        sa.column("requires_project", sa.Boolean),
        sa.column("is_system", sa.Boolean),
        sa.column("is_active", sa.Boolean),
    )
    op.bulk_insert(
        accounts_table,
        [
            {
                "code": code,
                "name": name,
                "category": cat,
                "normal_side": side,
                "parent_code": parent,
                "requires_party": req_party,
                "requires_business_line": req_bl,
                "requires_project": req_proj,
                "is_system": True,
                "is_active": True,
            }
            for code, name, cat, side, parent, req_party, req_bl, req_proj in SEED_ACCOUNTS
        ],
    )


def downgrade() -> None:
    op.drop_table("approval_requests")
    op.drop_table("subledger_settlements")
    op.drop_table("subledger_items")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_lines_immutable ON journal_lines;")
    op.execute("DROP FUNCTION IF EXISTS prevent_posted_journal_line_mutation();")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_entries_immutable ON journal_entries;")
    op.execute("DROP FUNCTION IF EXISTS prevent_posted_journal_mutation();")
    op.drop_table("journal_lines")
    op.drop_table("journal_entries")
    op.drop_table("accounting_periods")
    op.drop_table("accounts")
