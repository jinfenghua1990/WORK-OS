"""Independent migration chain for DB02. Never use DB01 credentials as a fallback."""
from alembic import context
from sqlalchemy import create_engine, NullPool
from app.modules.evidence.raw_db import metadata, target_url

if context.is_offline_mode():
    raise RuntimeError("Evidence migrations require an explicitly validated online target")

engine = create_engine(target_url(), poolclass=NullPool, hide_parameters=True)
try:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, version_table="workos_evidence_alembic_version")
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
