"""Independent migration chain for DB02. Never use DB01 credentials as a fallback."""
import os
from alembic import context
from sqlalchemy import create_engine, NullPool
from app.modules.evidence.raw_db import metadata, target_url
from app.core.deployment_targets import checked_url, same_database

if context.is_offline_mode():
    raise RuntimeError("Evidence migrations require an explicitly validated online target")

target = target_url()
override = os.environ.get("RAW_ALEMBIC_DATABASE_URL")
if override:
    a, b = checked_url(target), checked_url(override)
    if not same_database(a, b) or b.port not in (None, 5432):
        raise RuntimeError("Raw migration target must match DB02 and use a session connection")
    target = override
engine = create_engine(target, poolclass=NullPool, hide_parameters=True)
try:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, version_table="workos_evidence_alembic_version")
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
