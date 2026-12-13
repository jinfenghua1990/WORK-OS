"""Two real isolated PostgreSQL databases, no production credentials."""
import secrets
from sqlalchemy import select, text
from app.modules.evidence.raw_db import RawDatabase, chunks, get_raw_engine
from app.modules.evidence.raw_payloads import RawPayloadReader, prepare_payloads
from app.core.database import engine
from types import SimpleNamespace
import pytest
from app.core.config import get_settings
from app.core.errors import AppError

@pytest.fixture
def raw_db():
    settings=get_settings()
    if settings.app_env!="test" or not settings.raw_test_database_url:
        pytest.skip("requires isolated DB02")
    return RawDatabase(get_raw_engine())

def test_db02_only_and_idempotent_reference(raw_db):
    token=secrets.token_hex(8)
    rows=[{"编号":"0001","金额":"1.20","token":token}]
    args=dict(batch_code=token,file_sha256="a"*64,enabled=True,raw_db=raw_db)
    prepared=prepare_payloads(123,rows,**args)
    assert prepare_payloads(123,rows,**args)==prepared
    inline,ref=prepared[0]
    assert inline=={}
    obj=SimpleNamespace(batch_id=123,row_number=1,raw_archive_ref=ref,raw_data=inline)
    assert RawPayloadReader(raw_db=raw_db).read(obj)==rows[0]
    with raw_db.engine.connect() as conn:
        assert conn.scalar(select(chunks.c.sha256).where(chunks.c.sha256==ref["sha256"]))==ref["sha256"]
        assert conn.scalar(text("SELECT to_regclass('public.import_raw_rows')")) is None
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('workos_evidence.workos_raw_payload_chunks')")) is None
    ref["sha256"]="0"*64
    with pytest.raises(AppError): RawPayloadReader(raw_db=raw_db).read(obj)


def test_production_raw_role_is_append_only(raw_db):
    from app.core.deployment_targets import check_raw_runtime_permissions, check_business_runtime_permissions
    with engine.connect() as business:
        check_business_runtime_permissions(business)
    role = "raw_drill_" + secrets.token_hex(6)
    # This is a disposable test-only role. Roll back creation and grants at test end.
    with raw_db.engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
            conn.execute(text(f'GRANT USAGE ON SCHEMA workos_evidence TO "{role}"'))
            conn.execute(text(f'GRANT SELECT, INSERT ON workos_evidence.workos_raw_payload_chunks TO "{role}"'))
            conn.execute(text(f'SET LOCAL ROLE "{role}"'))
            check_raw_runtime_permissions(conn)
            conn.execute(text("RESET ROLE"))
            conn.execute(text(f'GRANT DELETE ON workos_evidence.workos_raw_payload_chunks TO "{role}"'))
            conn.execute(text(f'SET LOCAL ROLE "{role}"'))
            with pytest.raises(RuntimeError):
                check_raw_runtime_permissions(conn)
        finally:
            tx.rollback()


def test_daily_capacity_samples_are_idempotent():
    from datetime import datetime, timezone
    from app.core.capacity_trend import record_capacity
    key, other = secrets.token_hex(32), secrets.token_hex(32)
    now = datetime.now(timezone.utc)
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            record_capacity(conn, key, 123, now)
            record_capacity(conn, key, 999, now)
            record_capacity(conn, other, 456, now)
            assert conn.scalar(text("SELECT used_bytes FROM ops_capacity_samples WHERE target_key=:key"), {"key": key}) == 123
            assert conn.scalar(text("SELECT used_bytes FROM ops_capacity_samples WHERE target_key=:key"), {"key": other}) == 456
        finally:
            tx.rollback()
