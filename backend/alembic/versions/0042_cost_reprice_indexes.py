"""Index the exact source and FIFO lookup paths for local cost correction."""
from alembic import op

revision = "0042_cost_reprice_indexes"
down_revision = "0041_item_warehouse"
branch_labels = depends_on = None

INDEXES = (
    ("ix_inv_lots_source", "inventory_lots", ["source_type", "source_id", "entity_id"]),
    ("ix_inv_movements_source", "inventory_movements", ["source_type", "source_id", "entity_id"]),
    ("ix_fifo_cons_lot", "fifo_consumptions", ["lot_id", "id"]),
    ("ix_fifo_cons_movement", "fifo_consumptions", ["movement_id"]),
    ("ix_journal_entries_source", "journal_entries", ["source_type", "source_id", "entity_id"]),
)

def upgrade():
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)

def downgrade():
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
