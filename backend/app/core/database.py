from __future__ import annotations

from collections.abc import Generator
from time import perf_counter

from sqlalchemy import Engine, MetaData, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import QueuePool
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.performance import current_metrics

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for all Work-OS 2.0 ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimedQueuePool(QueuePool):
    """Measure checkout including queue wait, pre-ping and new connections."""

    def connect(self):
        metrics = current_metrics.get()
        if metrics is None:
            return super().connect()
        started = perf_counter()
        metrics.acquisition_count += 1
        try:
            return super().connect()
        except BaseException:
            metrics.acquisition_errors += 1
            raise
        finally:
            metrics.acquisition_seconds += perf_counter() - started


def _record_sql(context, failed: bool = False) -> None:
    if context is None:
        return
    measurement = getattr(context, "_work_os_sql_measurement", None)
    if measurement is not None:
        metrics, started = measurement
        context._work_os_sql_measurement = None
        metrics.record_sql(perf_counter() - started, failed)


def build_engine(database_url: str) -> Engine:
    """Create a PostgreSQL engine without weakening stale-connection checks."""
    settings = get_settings()
    connect_args: dict[str, object] = {}
    if make_url(database_url).get_backend_name() == "postgresql":
        # The local runtime reaches Supabase through a high-latency tunnel.
        # Keep idle TCP sessions alive so the pool does not have to pay the
        # multi-second TLS/authentication handshake on every request burst.
        connect_args = {
            "connect_timeout": 10,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        }
    result = create_engine(
        database_url,
        poolclass=TimedQueuePool,
        pool_pre_ping=settings.db_pool_pre_ping,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
        pool_use_lifo=settings.db_pool_use_lifo,
        connect_args=connect_args,
        future=True,
    )

    @event.listens_for(result, "before_cursor_execute")
    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        metrics = current_metrics.get()
        if metrics is not None:
            context._work_os_sql_measurement = (metrics, perf_counter())

    @event.listens_for(result, "after_cursor_execute")
    def after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        _record_sql(context)

    @event.listens_for(result, "handle_error")
    def handle_error(exception_context):
        _record_sql(exception_context.execution_context, failed=True)

    return result


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


_settings: Settings = get_settings()
engine: Engine = build_engine(_settings.database_url)
SessionLocal: sessionmaker[Session] = build_session_factory(engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a managed database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_health(db: Session) -> tuple[bool, str | None]:
    """Fetch the Alembic revision; successful execution also verifies connectivity."""
    revision = db.execute(
        text(
            "SELECT version_num FROM alembic_version LIMIT 1"
        )
    ).scalar_one_or_none()
    return True, revision


def health_snapshot(db: Session) -> tuple[str | None, dict[str, str] | None]:
    """Resolve connectivity, Alembic revision and baseline metadata in one round trip."""
    row = db.execute(
        text(
            """
            SELECT
                (SELECT version_num FROM alembic_version LIMIT 1) AS revision,
                meta.app_version, meta.schema_epoch, meta.base_currency
            FROM (SELECT 1 AS anchor) AS anchor
            LEFT JOIN (
                SELECT app_version, schema_epoch, base_currency
                FROM system_meta
                ORDER BY id
                LIMIT 1
            ) AS meta ON TRUE
            """
        )
    ).mappings().one()
    meta = None
    if row["app_version"] is not None:
        meta = {
            "app_version": str(row["app_version"]),
            "schema_epoch": str(row["schema_epoch"]),
            "base_currency": str(row["base_currency"]),
        }
    revision = row["revision"]
    return (str(revision) if revision is not None else None), meta
