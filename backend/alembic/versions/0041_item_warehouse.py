"""Assign each item to its receiving warehouse without moving stock."""
from alembic import op
import sqlalchemy as sa

revision = "0041_item_warehouse"
down_revision = "0040_item_archive"
branch_labels = depends_on = None


def upgrade():
    op.add_column("items", sa.Column("logical_warehouse_id", sa.BigInteger(), sa.ForeignKey("warehouses.id")))
    op.execute("""
        UPDATE items AS i SET logical_warehouse_id = w.id
        FROM (SELECT name, min(id) AS id FROM warehouses
              WHERE entity_id = 1 AND is_active GROUP BY name HAVING count(*) = 1) AS w
        WHERE i.entity_id = 1 AND i.is_active AND w.name = CASE i.item_type
          WHEN 'finished' THEN 'B2C-常州仓'
          WHEN 'gift' THEN 'B2C-常州仓'
          WHEN 'consumable' THEN 'B2C-河北工厂仓' END
    """)


def downgrade():
    op.drop_column("items", "logical_warehouse_id")
