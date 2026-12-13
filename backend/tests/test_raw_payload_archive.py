from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.core.storage import LocalStorageBackend
from app.modules.evidence.raw_payloads import MAX_ROWS, RawPayloadReader, prepare_payloads


def make_rows(batch_id, prepared):
    return [SimpleNamespace(batch_id=batch_id, row_number=i, raw_data=payload, raw_archive_ref=ref)
            for i, (payload, ref) in enumerate(prepared, 1)]


def test_archive_preserves_order_and_all_original_cells(tmp_path):
    storage = LocalStorageBackend(tmp_path)
    raw = [{"交易日期": "2026-12-01", "金额": "0.01", "字段": {"明细": [i, None, "001"]}}
           for i in range(MAX_ROWS + 3)]
    prepared = prepare_payloads(123, raw, storage, enabled=True)
    assert all(payload == {} and ref for payload, ref in prepared)
    assert len({ref["key"] for _, ref in prepared}) == 2
    rows = make_rows(123, prepared)
    reader = RawPayloadReader(storage)
    assert [reader.read(r) for r in rows] == raw
    reader.read(rows[0])["字段"]["明细"][0] = -1
    assert reader.read(rows[0]) == raw[0]
    assert prepare_payloads(123, raw, storage, enabled=True) == prepared


def test_legacy_and_wrong_row_ref(tmp_path):
    storage = LocalStorageBackend(tmp_path)
    raw = [{"发票号码": "000123"}]
    legacy = make_rows(1, prepare_payloads(1, raw, storage, enabled=False))
    assert RawPayloadReader(storage).read(legacy[0]) == raw[0]
    row = make_rows(1, prepare_payloads(1, raw, storage, enabled=True))[0]
    row.batch_id = 2
    with pytest.raises(AppError):
        RawPayloadReader(storage).read(row)


def test_missing_or_corrupt_object_fails_closed(tmp_path):
    storage = LocalStorageBackend(tmp_path)
    row = make_rows(1, prepare_payloads(1, [{"金额": "100"}], storage, enabled=True))[0]
    stored = tmp_path / row.raw_archive_ref["key"]
    stored.write_bytes(b"corrupt")
    with pytest.raises(AppError):
        RawPayloadReader(storage).read(row)
    stored.unlink()
    with pytest.raises(AppError):
        RawPayloadReader(storage).read(row)


def test_no_sql_reference_when_readback_fails(tmp_path):
    class BrokenStorage(LocalStorageBackend):
        def get_bytes(self, *args, **kwargs):
            return b"wrong"
    with pytest.raises(AppError):
        prepare_payloads(1, [{"金额": "100"}], BrokenStorage(tmp_path), enabled=True)
