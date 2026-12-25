"""Remove gift as an inventory item and issue reason.

Revision ID: 0060_remove_gift_inventory_concept
Revises: 0059_invoice_line_tax_treatment
"""
from alembic import op
import sqlalchemy as sa


revision = "0060_remove_gift_inventory_concept"
down_revision = "0059_invoice_line_tax_treatment"
branch_labels = depends_on = None


INVENTORY_CONSTRAINTS = (
    ("items", "ck_items_type_valid", "item_type"),
    ("goods_receipt_lines", "ck_gr_lines_inv_type_valid", "inventory_type_snapshot"),
    ("inventory_lots", "ck_inv_lots_type_valid", "inventory_type"),
    ("inventory_movements", "ck_inv_movements_inv_type_valid", "inventory_type"),
    ("inventory_issues", "ck_inv_issues_type_valid", "inventory_type"),
)


def upgrade() -> None:
    conn = op.get_bind()
    for table, _, column in INVENTORY_CONSTRAINTS:
        count = conn.execute(sa.text(f"SELECT count(*) FROM {table} WHERE {column} = 'gift'")).scalar_one()
        if count:
            raise RuntimeError(f"Cannot remove gift inventory concept: {table}.{column} contains {count} rows")
    reason_count = conn.execute(sa.text("SELECT count(*) FROM inventory_issues WHERE reason_type = 'gift'")).scalar_one()
    if reason_count:
        raise RuntimeError(f"Cannot remove gift issue reason: inventory_issues contains {reason_count} rows")

    for table, constraint, column in INVENTORY_CONSTRAINTS:
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ('finished', 'consumable')")
    op.drop_constraint("ck_inv_issues_reason_valid", "inventory_issues", type_="check")
    op.create_check_constraint(
        "ck_inv_issues_reason_valid",
        "inventory_issues",
        "reason_type IN ('sale', 'internal_use', 'damage', 'other')",
    )


def downgrade() -> None:
    raise RuntimeError("Gift inventory support has been removed and cannot be restored by downgrade")
