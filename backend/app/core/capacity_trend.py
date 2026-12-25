"""Daily capacity samples and cautious trend estimates, isolated from business data."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from statistics import median

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.deployment_targets import checked_url, supabase_project
from app.core.capacity import MB


def target_key(value):
    """Stable across credential rotations and Supabase direct/session endpoints."""
    url = checked_url(value)
    project = supabase_project(url)
    identity = f"supabase:{project}:{url.database}" if project else f"postgres:{url.host}:{url.port or 5432}:{url.database}"
    return sha256(identity.encode()).hexdigest()


def capacity_targets(settings):
    business = (settings.test_database_url or settings.database_url) if settings.app_env == "test" else settings.database_url
    # A disabled raw database is not measured, so it must not produce a forecast
    # from historical samples of a store that is no longer in use.
    raw = (settings.raw_test_database_url if settings.app_env == "test" else settings.raw_database_url) \
        if settings.raw_db_enabled else None
    return {"business": target_key(business), "raw": target_key(raw) if raw else None}


def record_capacity(connection, target, used_bytes, observed_at):
    """Only successful measurements; first successful observation per UTC day."""
    if target is None or used_bytes is None or used_bytes < 0:
        return
    observed_at = observed_at.astimezone(timezone.utc)
    connection.execute(text("""
        INSERT INTO ops_capacity_samples(target_key, sample_day, observed_at, used_bytes)
        VALUES (:target, :day, :observed, :used)
        ON CONFLICT (target_key, sample_day) DO NOTHING
    """), {"target": target, "day": observed_at.date(), "observed": observed_at, "used": used_bytes})


def forecast(samples, budget_mb, now=None):
    now = now or datetime.now(timezone.utc)
    rows = sorted((at, int(size)) for at, size in samples
                  if size is not None and 0 <= size and now - timedelta(days=30) <= at <= now)
    result = {"status": "insufficient", "samples": len(rows), "last_observed_at": None,
              "last_used_bytes": None, "growth_bytes_per_day": None, "days_to_budget": None}
    if not rows:
        return result
    last, used = rows[-1]
    result.update(last_observed_at=last.isoformat(), last_used_bytes=used)
    if now - last > timedelta(hours=48):
        result["status"] = "stale"
        return result
    if used >= budget_mb * MB:
        result.update(status="at_capacity", days_to_budget=0)
        return result
    if len(rows) < 4 or last - rows[0][0] < timedelta(days=7):
        return result
    # Median pairwise slope is more resistant to one abnormal import or VACUUM.
    slopes = [(b - a) / ((tb - ta).total_seconds() / 86400)
              for i, (ta, a) in enumerate(rows) for tb, b in rows[i+1:]
              if tb > ta]
    growth = median(slopes)
    result["growth_bytes_per_day"] = round(growth)
    if growth <= 0:
        result["status"] = "not_growing"
    else:
        # Round down the remaining days to avoid overstating headroom.
        result.update(status="estimated", days_to_budget=max(0, int((budget_mb * MB - used) / growth)))
    return result


def trend_report(db, settings, now=None):
    now = now or datetime.now(timezone.utc)
    by_target = {}
    try:
        targets = capacity_targets(settings)
        rows = db.execute(text("""
            SELECT target_key, observed_at, used_bytes FROM ops_capacity_samples
            WHERE target_key IN (:business, :raw) AND observed_at >= :cutoff
            ORDER BY observed_at
        """), {"business": targets["business"], "raw": targets["raw"] or "",
               "cutoff": now - timedelta(days=30)}).all()
        for key, observed, size in rows:
            by_target.setdefault(key, []).append((observed, size))
    except (SQLAlchemyError, ValueError):
        db.rollback()
        return {"status": "unavailable", "business": None, "raw": None}
    return {"status": "ok",
            "business": forecast(by_target.get(targets["business"], []), settings.db_capacity_mb, now),
            "raw": forecast(by_target.get(targets["raw"], []), settings.raw_db_capacity_mb, now) if targets["raw"] else None}
