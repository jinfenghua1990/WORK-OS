from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import Settings, get_settings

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


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2 PostgreSQL engine."""
    return create_engine(database_url, pool_pre_ping=True, future=True)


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
    """Verify PostgreSQL connectivity and fetch current Alembic revision."""
    db.execute(text("SELECT 1"))
    revision = db.execute(
        text(
            "SELECT version_num FROM alembic_version LIMIT 1"
        )
    ).scalar_one_or_none()
    return True, revision
