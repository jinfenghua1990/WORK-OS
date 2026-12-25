"""Historical trial balance references, separate from posted journals."""
from alembic import op
import os
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0052_lemon_trial_history'
down_revision = '0051_lemon_invoice_categories'
branch_labels = depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table('historical_trial_balances'):
        columns = {c['name'] for c in inspector.get_columns('historical_trial_balances')}
        if not {'entity_id','period_ym','rows','source_sha256','source_object_key'} <= columns:
            raise RuntimeError('Unexpected historical trial balance schema')
        return
    op.create_table('historical_trial_balances',
        sa.Column('id',sa.BigInteger(),sa.Identity(always=True),primary_key=True),
        sa.Column('entity_id',sa.BigInteger(),sa.ForeignKey('entities.id'),nullable=False),
        sa.Column('period_ym',sa.String(7),nullable=False),
        sa.Column('rows',postgresql.JSONB(),nullable=False),
        sa.Column('source_sha256',sa.String(64),nullable=False),
        sa.Column('source_object_key',sa.String(200),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint('entity_id','period_ym',name='uq_historical_trial_entity_period'))
    op.execute('ALTER TABLE public.historical_trial_balances ENABLE ROW LEVEL SECURITY')
    op.execute('REVOKE ALL ON public.historical_trial_balances FROM PUBLIC')
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.historical_trial_balances FROM anon;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.historical_trial_balances FROM authenticated;
      END IF;
    END $$""")
    role = os.environ.get('B2B_RUNTIME_ROLE','workos_business_app')
    if role:
        bind=op.get_bind()
        if bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            quoted=bind.dialect.identifier_preparer.quote_identifier(role)
            bind.exec_driver_sql(f'GRANT SELECT, INSERT ON historical_trial_balances TO {quoted}')
            bind.exec_driver_sql(f'CREATE POLICY historical_trial_app ON historical_trial_balances TO {quoted} USING (true) WITH CHECK (true)')


def downgrade():
    op.drop_table('historical_trial_balances')
