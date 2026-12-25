"""Read-only internal capacity budgets; not provider billing metrics."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from app.core.cache import get_or_set
from app.modules.evidence.raw_db import get_raw_engine

MB = 1_000_000
THRESHOLDS = (70, 80, 90)


def capacity_status(used_bytes: int | None, budget_mb: int, *, configured: bool = True,
                    enabled: bool = True) -> dict:
    budget_bytes = budget_mb * MB
    if not configured:
        used_bytes = None
        level = "not_configured"
    elif used_bytes is None or used_bytes < 0:
        used_bytes = None
        level = "unknown"
    elif used_bytes * 100 >= budget_bytes * 90:
        level = "critical"
    elif used_bytes * 100 >= budget_bytes * 80:
        level = "warning"
    elif used_bytes * 100 >= budget_bytes * 70:
        level = "notice"
    else:
        level = "normal"
    return {
        "level": level,
        "configured": configured,
        "enabled": enabled,
        "used_bytes": used_bytes,
        "budget_bytes": budget_bytes,
        # Floor displayed percentage so it cannot round up across a warning boundary.
        "used_pct": (used_bytes * 1000 // budget_bytes) / 10 if used_bytes is not None else None,
        "remaining_bytes": max(0, budget_bytes - used_bytes) if used_bytes is not None else None,
    }


def read_business_size(db) -> int | None:
    try:
        value = db.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
        return int(value) if value is not None else None
    except (SQLAlchemyError, TypeError, ValueError):
        db.rollback()
        return None


def raw_capacity(settings) -> dict:
    target = settings.raw_test_database_url if settings.app_env == "test" else settings.raw_database_url
    if not settings.raw_db_enabled or not target:
        # A disabled raw database is not a monitoring target. A leftover URL must
        # never be dialled: the retired store would fail to connect and surface as
        # an "unknown" measurement, i.e. a false capacity alarm on a healthy system.
        return capacity_status(None, settings.raw_db_capacity_mb, configured=False,
                               enabled=settings.raw_db_enabled)
    key = "capacity:raw:" + sha256(str(target).encode()).hexdigest()[:24]
    return dict(get_or_set(key, 60.0, lambda: _read_raw_capacity(settings)))


def _read_raw_capacity(settings) -> dict:
    try:
        with get_raw_engine(settings).connect() as conn:
            value = conn.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
            size = int(value) if value is not None else None
    except (SQLAlchemyError, RuntimeError, TypeError, ValueError):
        # The raw database is optional until cutover. Do not make DB01 unavailable
        # or turn missing data into zero usage. Never expose connection details.
        size = None
    return capacity_status(size, settings.raw_db_capacity_mb, configured=True,
                           enabled=settings.raw_db_enabled)


def capacity_report(settings, business_bytes: int | None) -> dict:
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "measurement": "pg_database_size",
        "budget_unit": "decimal_mb",
        "thresholds": list(THRESHOLDS),
        "business": capacity_status(business_bytes, settings.db_capacity_mb),
        "raw": raw_capacity(settings),
    }
