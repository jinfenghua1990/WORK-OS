"""Seed missing 《小企业会计准则》 VAT and FX sub-accounts idempotently.

Additive only (ON CONFLICT DO NOTHING): never deletes or modifies existing accounts.
"""
from alembic import op

revision = "0050_small_enterprise_vat_fx"
down_revision = "0049_small_enterprise_accounts"
branch_labels = depends_on = None

# (code, name, category, normal_side, parent_code, requires_party, requires_business_line, requires_project)
ACCOUNTS = (
    ("222100101", "应交税费-应交增值税-进项税额", "liability", "debit", "2221", False, False, False),
    ("222100107", "应交税费-应交增值税-进项税额转出", "liability", "credit", "2221", False, False, False),
    ("5603003", "财务费用-汇兑损益", "expense", "debit", "5603", False, False, False),
)


def upgrade() -> None:
    for (
        code,
        name,
        category,
        normal_side,
        parent_code,
        req_party,
        req_bl,
        req_proj,
    ) in ACCOUNTS:
        parent_sql = f"'{parent_code}'" if parent_code else "NULL"
        op.execute(
            f"""
            INSERT INTO accounts (
                code, name, category, normal_side, parent_code,
                requires_party, requires_business_line, requires_project,
                is_system, is_active
            ) VALUES (
                '{code}', '{name}', '{category}', '{normal_side}', {parent_sql},
                {str(req_party).upper()}, {str(req_bl).upper()}, {str(req_proj).upper()},
                TRUE, TRUE
            )
            ON CONFLICT (code) DO NOTHING
            """
        )


def downgrade() -> None:
    # Additive seed migration: intentionally no-op to avoid deleting accounts that may be referenced.
    pass
