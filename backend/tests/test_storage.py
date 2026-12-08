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
