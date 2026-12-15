from __future__ import annotations

from pathlib import Path

import pytest

from app.core.storage import LocalStorageBackend, compute_sha256


def test_local_storage_put_dedupe_and_integrity(tmp_path: Path) -> None:
    backend = LocalStorageBackend(tmp_path)
    payload = b"workos-v2-evidence-bytes"
    expected_sha = compute_sha256(payload)

    first = backend.put_bytes(payload, content_type="text/plain")
    assert first.sha256 == expected_sha
    assert first.backend == "local"
    assert first.byte_size == len(payload)
    assert first.deduplicated is False
    assert backend.exists(first.object_key) is True

    second = backend.put_bytes(payload, content_type="text/plain")
    assert second.deduplicated is True
    assert second.object_key == first.object_key

    loaded = backend.get_bytes(first.object_key, expected_sha256=expected_sha)
    assert loaded == payload

    with pytest.raises(RuntimeError):
        backend.get_bytes(first.object_key, expected_sha256="0" * 64)



def test_categorized_archive_path_and_backup_guard():
    import pytest
    from app.core.archive_layout import archive_key
    from app.core.storage import sharded_object_key
    from app.ops.backup_dual import object_digest

    digest = "ab" * 32
    key = archive_key("import_sales_ledger", "2026-11", r"C:\uploads\sales.xlsx", digest)
    assert key == "原始凭证/销售单明细账原件/2026-11/sales.xlsx"
    assert object_digest(key) is None
    assert object_digest("原始凭证/销售出库单原件/2026-11/legacy.xlsx") is None
    assert archive_key("import_sales_ledger", "2026-11", "sales.xlsx", digest, disambiguate=True) == f"原始凭证/销售单明细账原件/2026-11/sales__{digest[:8]}.xlsx"
    assert object_digest(f"archive/by-category/sales_ledger/2026-11/{digest}--sales.xlsx") == digest
    assert object_digest(sharded_object_key(digest)) == digest
    assert object_digest(f"intake-manifests/company-windows/2026-12-14/{digest}.json") == digest
    assert "/正品-采购入库单/待核验/" in archive_key("purchase_order_archive", "../../", "x.xlsx", digest)
    assert archive_key("erp_goods_receipt", None, "采购.xlsx", digest) == "原始凭证/正品-采购入库单/待核验/采购.xlsx"
    assert "/税务发票-取得/跨期间/" in archive_key("invoice_input", "MIXED", "x.xlsx", digest)
    assert "/银行流水/历史初始化/" in archive_key("bank_statement", "INIT", "x.xlsx", digest)
    assert archive_key("item_archive", None, "goods.xlsx", digest) == "原始凭证/正品档案/goods.xlsx"
    assert archive_key("consumable_archive", None, "cons.xlsx", digest) == "原始凭证/耗材档案/cons.xlsx"
    assert object_digest("原始凭证/正品档案/goods.xlsx") is None
    assert object_digest("原始凭证/耗材档案/cons.xlsx") is None
    assert archive_key("sales_ledger", "INIT", "中" * 120 + ".xlsx", digest).endswith(".xlsx")
    for invalid in (
        f"archive/by-category/bank/../{digest}--x.xlsx",
        f"archive/by-category/input/INIT/{digest}--..",
        "原始凭证/银行流水/../x.xlsx",
        "原始凭证/银行流水/历史初始化/..",
        "../../../../secret",
    ):
        with pytest.raises(RuntimeError):
            object_digest(invalid)



def test_original_parse_preserves_every_worksheet_and_position():
    from io import BytesIO
    from openpyxl import Workbook
    from app.modules.evidence.archive_parse import parse_original

    wb = Workbook()
    wb.active.append(["code", "code", None, "amount"])
    wb.active.append(["001", "002", None, 0])
    detail = wb.create_sheet("details")
    detail.append(["=1+1"])
    target = BytesIO()
    wb.save(target)
    rows = parse_original(target.getvalue(), "original.xlsx", "invoice_input")
    assert rows[1]["row"] == 2
    assert rows[1]["cells"] == ["001", "002", "", "0"]
    assert rows[2] == {"sheet": "details", "row": 1, "cells": ["=1+1"]}

def test_chinese_archive_mirror(tmp_path, monkeypatch):
    import json
    from io import BytesIO
    from app.core.archive_layout import archive_key
    from app.ops import backup_dual as backup

    data = b"original"
    digest = compute_sha256(data)
    key = archive_key("bank_statement", "INIT", "银行" * 80 + ".xlsx", digest, disambiguate=True)
    assert backup.object_digest(key) is None

    class Bucket:
        def get_paginator(self, operation):
            return self

        def paginate(self, **kwargs):
            yield {"Contents": [{"Key": key, "Size": len(data)}]}

        def get_object(self, **kwargs):
            return {"Body": BytesIO(data), "Metadata": {"sha256": digest}}

    source, mirror = tmp_path / "primary", tmp_path / "mirror"
    mirror.mkdir()
    originals = backup.copy_originals(Bucket(), "test", source / "objects")
    (source / "manifest.json").write_text(json.dumps({"databases": [], "originals": originals}))
    monkeypatch.setattr(backup, "separate_filesystem", lambda *_: True)
    result = backup.mirror_backup(source, mirror)
    assert (result / "objects" / key).read_bytes() == data


def test_storage_delete_object_local_and_r2(tmp_path: Path) -> None:
    from unittest.mock import Mock
    from botocore.exceptions import ClientError
    from app.core.storage import R2StorageBackend

    local = LocalStorageBackend(tmp_path)
    stored = local.put_bytes(b"to-be-deleted", content_type="text/plain")
    assert local.exists(stored.object_key) is True
    assert local.delete_object(stored.object_key) is True
    assert local.exists(stored.object_key) is False
    assert local.delete_object(stored.object_key) is False

    r2 = R2StorageBackend(
        endpoint_url="https://example.invalid",
        bucket="work-os-test",
        access_key_id="key",
        secret_access_key="secret",
    )
    r2.client = Mock()
    assert r2.delete_object("原始凭证/银行流水/2026-11/a.xlsx") is True
    r2.client.head_object.assert_called_once_with(Bucket="work-os-test", Key="原始凭证/银行流水/2026-11/a.xlsx")
    r2.client.delete_object.assert_called_once_with(Bucket="work-os-test", Key="原始凭证/银行流水/2026-11/a.xlsx")

    r2.client.reset_mock()
    r2.client.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")
    assert r2.delete_object("missing.xlsx") is False
    r2.client.delete_object.assert_not_called()
