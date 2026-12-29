"""Persist client-supplied cloud invoice item catalog rows."""
import os
import re

from alembic import op
import sqlalchemy as sa

revision = "0062_cloud_invoice_items"
down_revision = "0061_shared_import_queue"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "cloud_invoice_items",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("source_key", sa.String(200), nullable=False),
        sa.Column("item_name", sa.String(200), nullable=False),
        sa.Column("default_rate", sa.String(20), server_default="", nullable=False),
        sa.Column("tax_classification_code", sa.String(40), server_default="", nullable=False),
        sa.Column("tax_classification_short_name", sa.String(100), server_default="", nullable=False),
        sa.Column("spec", sa.String(100), server_default="", nullable=False),
        sa.Column("unit", sa.String(40), server_default="", nullable=False),
        sa.Column("usage", sa.String(200), server_default="", nullable=False),
        sa.Column("source", sa.String(32), server_default="authorized_client", nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("entity_id", "source_key", name="uq_cloud_invoice_item_source"),
    )
    op.create_index("ix_cloud_invoice_items_entity_id", "cloud_invoice_items", ["entity_id"])
    op.execute("ALTER TABLE public.cloud_invoice_items ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.cloud_invoice_items FROM PUBLIC")
    op.execute(
        """DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.cloud_invoice_items FROM anon;
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.cloud_invoice_items FROM authenticated;
          END IF;
        END $$"""
    )
    role = os.environ.get("B2B_RUNTIME_ROLE", "workos_business_app")
    if role:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", role):
            raise RuntimeError("Invalid B2B_RUNTIME_ROLE")
        op.execute(
            f"""DO $$ BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                GRANT SELECT, INSERT, UPDATE ON public.cloud_invoice_items TO "{role}";
                GRANT USAGE, SELECT ON SEQUENCE public.cloud_invoice_items_id_seq TO "{role}";
                DROP POLICY IF EXISTS cloud_invoice_items_app ON public.cloud_invoice_items;
                CREATE POLICY cloud_invoice_items_app ON public.cloud_invoice_items TO "{role}" USING (true) WITH CHECK (true);
              END IF;
            END $$"""
        )


def downgrade():
    op.drop_index("ix_cloud_invoice_items_entity_id", table_name="cloud_invoice_items")
    op.drop_table("cloud_invoice_items")
