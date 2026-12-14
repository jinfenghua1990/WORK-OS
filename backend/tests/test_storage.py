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
    assert key == f"archive/by-category/sales_ledger/2026-11/{digest}--sales.xlsx"
    assert object_digest(key) == object_digest(sharded_object_key(digest)) == digest
    assert object_digest(f"intake-manifests/company-windows/2026-12-14/{digest}.json") == digest
    assert "/purchase/UNVERIFIED/" in archive_key("purchase_order_archive", "../../", "x.xlsx", digest)
    assert "/input/MIXED/" in archive_key("invoice_input", "MIXED", "x.xlsx", digest)
    assert "/bank/INIT/" in archive_key("bank_statement", "INIT", "x.xlsx", digest)
    assert archive_key("sales_ledger", "INIT", "中" * 120 + ".xlsx", digest).endswith(".xlsx")
    for invalid in (f"archive/by-category/bank/../{digest}--x.xlsx", f"archive/by-category/input/INIT/{digest}--..", "../../../../secret"):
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
