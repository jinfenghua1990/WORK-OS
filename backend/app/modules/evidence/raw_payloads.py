"""Immutable raw-row payload archive. The SQL row ID remains the provenance anchor.

The archive is written and read-back verified before SQL stores a reference. Missing
or corrupt archives fail closed. Legacy inline rows remain fully readable.
"""
from __future__ import annotations

import gzip
import io
import json
from collections import OrderedDict
from typing import Any

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.storage import StorageBackend, compute_sha256, get_storage_backend

MAX_ROWS = 128
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_CACHE_CHUNKS = 4


def _serialize(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def prepare_payloads(batch_id: int, rows: list[dict], storage: StorageBackend,
                     *, enabled: bool | None = None) -> list[tuple[dict, dict | None]]:
    """Return (inline JSON, archive reference) for each original row in order."""
    if enabled is None:
        enabled = get_settings().raw_payload_archive_enabled
    if not enabled:
        return [(row, None) for row in rows]

    output = []
    chunk = []
    size = 128

    def flush():
        nonlocal size
        if not chunk:
            return
        raw = _serialize({"version": 1, "batch_id": batch_id, "rows": chunk})
        if len(raw) > MAX_CHUNK_BYTES:
            raise AppError("RAW_ARCHIVE_TOO_LARGE", "原始行归档分块过大，未写入业务库", status_code=413)
        packed = gzip.compress(raw, mtime=0)
        try:
            obj = storage.put_bytes(packed, content_type="application/gzip")
            if obj.backend != storage.backend_name or obj.sha256 != compute_sha256(packed):
                raise ValueError("unexpected archive identity")
            if storage.get_bytes(obj.object_key, expected_sha256=obj.sha256) != packed:
                raise ValueError("archive readback mismatch")
        except Exception as exc:
            raise AppError("RAW_ARCHIVE_WRITE_FAILED", "原始行归档校验失败，未提交原始记录", status_code=503) from exc
        for i in range(len(chunk)):
            output.append(({}, {"version": 1, "backend": obj.backend, "key": obj.object_key,
                                "sha256": obj.sha256, "index": i}))
        chunk.clear()
        size = 128

    for number, row in enumerate(rows, 1):
        element = [number, row]
        n = len(_serialize(element)) + 1
        if n + 128 > MAX_CHUNK_BYTES:
            raise AppError("RAW_ARCHIVE_TOO_LARGE", "单条原始数据超过归档安全上限", status_code=413)
        if chunk and (len(chunk) >= MAX_ROWS or size + n > MAX_CHUNK_BYTES):
            flush()
        chunk.append(element)
        size += n
    flush()
    return output


class RawPayloadReader:
    """One request/operation reader; no shared cache of business-sensitive raw rows."""

    def __init__(self, storage: StorageBackend | None = None):
        self.storage = storage
        self.cache: OrderedDict[tuple[str, str], dict] = OrderedDict()

    def read(self, row) -> dict:
        ref = row.raw_archive_ref
        if ref is None:
            return row.raw_data
        try:
            if not isinstance(ref, dict) or ref.get("version") != 1:
                raise ValueError("invalid archive reference")
            if row.raw_data != {}:
                raise ValueError("ambiguous inline and archived payload")
            if self.storage is None:
                self.storage = get_storage_backend(get_settings())
            storage = self.storage
            if ref["backend"] != storage.backend_name:
                raise ValueError("archive backend mismatch")
            key, digest = ref["key"], ref["sha256"]
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("invalid archive digest")
            # Storage's immutable content-addressed keys are the only allowed keys.
            from app.core.storage import sharded_object_key
            if key != sharded_object_key(digest):
                raise ValueError("invalid archive key")
            cache_key = (key, digest)
            payload = self.cache.get(cache_key)
            if payload is None:
                compressed = storage.get_bytes(key, expected_sha256=digest)
                if compute_sha256(compressed) != digest:
                    raise ValueError("archive checksum mismatch")
                with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
                    content = stream.read(MAX_CHUNK_BYTES + 1)
                if len(content) > MAX_CHUNK_BYTES:
                    raise ValueError("archive decompression limit exceeded")
                payload = json.loads(content)
                if payload.get("version") != 1 or not isinstance(payload.get("rows"), list):
                    raise ValueError("invalid archive envelope")
                self.cache[cache_key] = payload
                if len(self.cache) > MAX_CACHE_CHUNKS:
                    self.cache.popitem(last=False)
            else:
                self.cache.move_to_end(cache_key)
            if payload["batch_id"] != row.batch_id:
                raise ValueError("archive batch mismatch")
            index = ref["index"]
            if not isinstance(index, int) or index < 0 or index >= len(payload["rows"]):
                raise ValueError("invalid archive index")
            number, value = payload["rows"][index]
            if number != row.row_number or not isinstance(value, dict):
                raise ValueError("archive row identity mismatch")
            # Copy to avoid mutation of the in-memory archive cache by consumers.
            import copy
            return copy.deepcopy(value)
        except Exception as exc:
            raise AppError("RAW_ARCHIVE_READ_FAILED", "原始行归档不存在或校验失败，已停止读取和重建", status_code=503) from exc
