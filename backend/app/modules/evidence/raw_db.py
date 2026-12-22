"""Separate PostgreSQL evidence store; never part of the business ORM metadata."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json

from sqlalchemy import BigInteger, CheckConstraint, Column, MetaData, String, Table, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.engine import make_url
from app.core.deployment_targets import checked_url, same_database, supabase_project, validate_raw_cleanup_target
from app.core.config import get_settings

metadata = MetaData()
chunks = Table(
    "workos_raw_payload_chunks", metadata,
    Column("sha256", String(64), primary_key=True),
    Column("batch_id", BigInteger, nullable=False),
    Column("batch_token", String(64), nullable=False, index=True),
    # The original file retains column order; each JSONB chunk retains all row values and row order.
    Column("payload", JSONB, nullable=False),
    CheckConstraint("length(sha256) = 64", name="raw_chunk_sha_length"),
    CheckConstraint("length(batch_token) = 64", name="raw_batch_token_length"),
    schema="workos_evidence",
)


def target_url(settings=None):
    settings = settings or get_settings()
    if settings.app_env == "test":
        raw = settings.raw_test_database_url
        business = settings.test_database_url or settings.database_url
    else:
        raw, business = settings.raw_database_url, settings.database_url
    if not raw:
        raise RuntimeError("Raw evidence database has not been configured")
    try:
        a, b = checked_url(raw), checked_url(business)
    except ValueError as exc:
        raise RuntimeError("Invalid database routing configuration") from exc
    if same_database(a, b) or (supabase_project(a) and supabase_project(a) == supabase_project(b)):
        raise RuntimeError("Raw evidence and business database must be distinct")
    if settings.app_env == "test" and a.database != "workos_raw_test":
        raise RuntimeError("Tests may only connect to workos_raw_test")
    return raw


@lru_cache(maxsize=4)
def _engine(url, pool_size, overflow, pool_pre_ping=True, pool_recycle=-1, pool_timeout=15):
    connect_args: dict[str, object] = {"connect_timeout": 5}
    if make_url(url).get_backend_name() == "postgresql":
        # Raw evidence lives in a second remote PostgreSQL database; keep idle
        # TCP sessions alive so chunk reads do not pay a fresh TLS/auth setup.
        connect_args.update({
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        })
    return create_engine(url, pool_pre_ping=pool_pre_ping, pool_size=pool_size, max_overflow=overflow,
                         pool_timeout=pool_timeout, pool_recycle=pool_recycle,
                         hide_parameters=True, connect_args=connect_args)


def get_raw_engine(settings=None):
    settings = settings or get_settings()
    return _engine(
        target_url(settings),
        settings.raw_db_pool_size,
        settings.raw_db_max_overflow,
        settings.raw_db_pool_pre_ping,
        settings.raw_db_pool_recycle,
        settings.raw_db_pool_timeout,
    )


def get_raw_cleanup_engine(settings=None):
    settings = settings or get_settings()
    if settings.app_env == "test":
        # Existing isolation guard requires workos_raw_test, never a production target.
        return get_raw_engine(settings)
    if not settings.raw_cleanup_database_url:
        raise RuntimeError("Originals cleanup credentials not configured")
    url = validate_raw_cleanup_target(settings.raw_cleanup_database_url, checked_url(target_url(settings)))
    return _engine(url.render_as_string(hide_password=False), 1, 0)


def serialize(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def digest(payload):
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RawDatabase:
    """Append-only writes; verify committed content before publishing business references."""

    def __init__(self, engine=None):
        self.engine = engine if engine is not None else get_raw_engine()

    def put_chunks(self, values):
        if not values:
            return
        with self.engine.begin() as conn:
            # Bounded executemany, inserts are idempotent by content hash.
            for offset in range(0, len(values), 128):
                group = values[offset:offset+128]
                conn.execute(insert(chunks).on_conflict_do_nothing(index_elements=[chunks.c.sha256]), group)
                stored = {row.sha256: row for row in conn.execute(
                    select(chunks).where(chunks.c.sha256.in_([v["sha256"] for v in group])))}
                for value in group:
                    row = stored.get(value["sha256"])
                    if row is None or any(getattr(row, k) != v for k,v in value.items()):
                        raise RuntimeError("Raw evidence write verification failed")
        # Commit completed. If the caller rolls back DB01 later, objects are retained as
        # potentially unreferenced evidence; there is deliberately no automatic cleanup.

    def read_chunks(self, keys):
        """Fetch at most eight immutable chunks in a single database round trip."""
        keys = list(dict.fromkeys(keys))
        if not keys:
            return {}
        if len(keys) > 8:
            raise ValueError("Raw chunk read exceeds bounded group size")
        with self.engine.connect() as conn:
            rows = conn.execute(select(chunks).where(chunks.c.sha256.in_(keys))).all()
        result = {}
        for row in rows:
            envelope = row.payload
            if digest(serialize(envelope)) != row.sha256:
                raise RuntimeError("Raw evidence checksum mismatch")
            if envelope["batch_id"] != row.batch_id or envelope["batch_token"] != row.batch_token:
                raise RuntimeError("Raw evidence metadata mismatch")
            result[row.sha256] = envelope
        if set(result) != set(keys):
            raise RuntimeError("Raw evidence missing")
        return result

    def read_chunk(self, key):
        return self.read_chunks([key])[key]
