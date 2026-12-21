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
