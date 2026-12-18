from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from app.core.config import get_settings
from app.core.database import Base
from app.core import system_models  # noqa: F401
from app.modules.foundation import models as foundation_models  # noqa: F401
from app.modules.evidence import models as evidence_models  # noqa: F401
from app.modules.ledger import historical as historical_models  # noqa: F401
from app.modules.ledger import models as ledger_models  # noqa: F401
from app.modules.treasury import models as treasury_models  # noqa: F401
from app.modules.coffee import models as coffee_models  # noqa: F401
from app.modules.business_bridge import models as business_bridge_models  # noqa: F401
from app.modules.projects import models as projects_models  # noqa: F401
from app.modules.tax_integration import models as tax_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    override = os.environ.get("ALEMBIC_DATABASE_URL")
    if override:
        return override
    return get_settings().database_url


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            first_install = get_settings().app_env == "production" and connection.scalar(
                text("SELECT to_regclass('public.users') IS NULL")
            )
            context.run_migrations()
            if first_install and connection.scalar(text("SELECT to_regclass('public.users') IS NOT NULL")):
                if connection.scalar(text("SELECT EXISTS (SELECT 1 FROM public.users)")):
                    raise RuntimeError("Refusing to initialize production with pre-created users")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
