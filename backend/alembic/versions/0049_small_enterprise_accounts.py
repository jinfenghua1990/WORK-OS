"""Seed missing 《小企业会计准则》 default accounts idempotently.

Additive only (ON CONFLICT DO NOTHING): never deletes or modifies existing accounts.
"""
from alembic import op

revision = "0049_small_enterprise_accounts"
down_revision = "0048_tax_supplement_links"
branch_labels = depends_on = None

# (code, name, category, normal_side, parent_code, requires_party, requires_business_line, requires_project)
ACCOUNTS = (
    ("3103", "本年利润", "equity", "credit", None, False, False, False),
    ("5001", "主营业务收入", "revenue", "credit", None, False, True, True),
    ("5051", "其他业务收入", "revenue", "credit", None, False, True, False),
    ("5401", "主营业务成本", "expense", "debit", None, False, True, True),
    ("5601", "销售费用", "expense", "debit", None, False, True, False),
    ("5601013", "销售费用-物流快递费", "expense", "debit", "5601", False, True, False),
    ("5602", "管理费用（房租/办公/折旧等）", "expense", "debit", None, False, True, False),
    ("5603", "财务费用", "expense", "debit", None, False, False, False),
    ("560301", "财务费用-银行手续费", "expense", "debit", "5603", False, False, False),
    ("560302", "财务费用-汇兑损益", "expense", "debit", "5603", False, False, False),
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
