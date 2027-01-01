import hashlib
import json

import pytest

from app.modules.ledger import historical_subject_snapshot as snapshot


def test_subject_snapshot_is_bound_to_account_and_checksum(tmp_path, monkeypatch):
    path = tmp_path / 'register.json'
    raw = json.dumps({'entity_id':1,'account':'主体','invoices':[]}).encode()
    path.write_bytes(raw)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(snapshot, 'REGISTER', path)
    assert snapshot.read_subject_snapshot(1, '主体')['entity_id'] == 1
    assert snapshot.read_subject_snapshot(2, '主体') is None
    assert snapshot.read_subject_snapshot(1, '其他') is None
    path.with_suffix('.json.sha256').write_text('0' * 64)
    with pytest.raises(ValueError):
        snapshot.read_subject_snapshot(1, '主体')


def test_newer_verified_local_refresh_overrides_stale_db_only_for_same_entity(tmp_path, monkeypatch):
    path = tmp_path / 'register.json'
    monkeypatch.setattr(snapshot, 'REGISTER', path)
    db_data = dict(entity_id=1, account='主体', generated_at='2026-12-26T12:00:00+00:00')
    monkeypatch.setattr(snapshot, '_read_from_db', lambda *args: db_data)
    def publish(**fields):
        raw = json.dumps({**db_data, **fields}).encode()
        path.write_bytes(raw)
        path.with_suffix('.json.sha256').write_text(hashlib.sha256(raw).hexdigest())
        return snapshot.read_subject_snapshot(1, '主体', db=object())
    newer = '2026-12-29T18:00:00+08:00'
    assert publish(generated_at=newer)['generated_at'] == newer
    assert publish(generated_at=newer, entity_id=2) is db_data
    assert publish(generated_at=newer, account='其他') is db_data
    assert publish(generated_at='2026-12-26T18:00:00+08:00') is db_data
    assert publish(generated_at='invalid') is db_data
    path.write_bytes(b'partial')
    assert snapshot.read_subject_snapshot(1, '主体', db=object()) is db_data


def test_publish_verified_snapshot_to_shared_db(tmp_path):
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session
    from app.core.config import get_settings
    from scripts.sync_lemon_subject_snapshot import upsert_snapshot

    settings = get_settings()
    url = make_url(settings.test_database_url or settings.database_url)
    if settings.app_env != "test" or url.host != "127.0.0.1" or url.database != "workos_v2_test":
        pytest.skip("requires isolated workos_v2_test")
    engine = create_engine(url)
    path = tmp_path / "register.json"
    try:
        with engine.connect() as conn, conn.begin() as tx, Session(
            bind=conn, join_transaction_mode="create_savepoint"
        ) as db:
            from app.modules.foundation.models import Entity
            from uuid import uuid4
            name = "snapshot-" + uuid4().hex[:12]
            entity = Entity(code=name, name=name, taxpayer_type="general", base_currency="CNY")
            db.add(entity)
            db.flush()
            eid = entity.id

            def publish(day, rows, expected=eid):
                raw = json.dumps(dict(entity_id=eid, account=name, invoices=rows,
                                      bank_transactions=[], posting_allowed=False,
                                      generated_at=f"2026-12-{day}T00:00:00+00:00")).encode()
                path.write_bytes(raw)
                path.with_suffix(".json.sha256").write_text(hashlib.sha256(raw).hexdigest())
                return upsert_snapshot(db, path=path, expected_entity=expected)

            assert publish(26, [{}])["invoices"] == 1
            assert publish(29, [{}, {}])["invoices"] == 2
            with pytest.raises(ValueError):
                publish(28, [{}])
            with pytest.raises(ValueError):
                publish(30, [])
            with pytest.raises(ValueError):
                publish(30, [{}], eid + 1)
            saved = db.scalar(text("select payload from historical_subject_snapshots where entity_id=:id"), {"id": eid})
            assert len(saved["invoices"]) == 2
            db.rollback()
            tx.rollback()
    finally:
        engine.dispose()
