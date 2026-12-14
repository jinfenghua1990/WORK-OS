"""Dual-DB source storage. DB01 retains stable provenance IDs; DB02 owns original rows."""
from __future__ import annotations
from collections import OrderedDict
import copy
import json

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.evidence.raw_db import RawDatabase, serialize, digest

MAX_ROWS = 128
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_CACHE_CHUNKS = 8


def prepare_payloads(batch_id, rows, storage=None, *, batch_code=None, file_sha256=None,
                     enabled=None, raw_db=None):
    if enabled is None:
        enabled = get_settings().raw_db_enabled
    if not enabled:
        return [(row, None) for row in rows]
    if not batch_code or not file_sha256:
        raise AppError("RAW_SOURCE_INVALID", "原始批次缺少稳定来源标识", status_code=409)
    token = digest(serialize([batch_code, file_sha256]))
    output, pending, chunk = [], [], []
    size = 256

    def flush():
        nonlocal size
        if not chunk:
            return
        payload = serialize({"version": 2, "batch_id": batch_id, "batch_token": token, "rows": chunk})
        if len(payload.encode("utf-8")) > MAX_CHUNK_BYTES:
            raise AppError("RAW_ARCHIVE_TOO_LARGE", "原始行分块超过安全上限", status_code=413)
        sha = digest(payload)
        pending.append({"sha256": sha, "batch_id": batch_id, "batch_token": token, "payload": json.loads(payload)})
        output.extend(({}, {"version": 2, "sha256": sha, "batch_token": token, "index": i})
                      for i in range(len(chunk)))
        chunk.clear()
        size = 256

    for number, row in enumerate(rows, 1):
        element = [number, row]
        n = len(serialize(element).encode("utf-8")) + 1
        if n + 256 > MAX_CHUNK_BYTES:
            raise AppError("RAW_ARCHIVE_TOO_LARGE", "单条原始数据超过安全上限", status_code=413)
        if chunk and (len(chunk) >= MAX_ROWS or size+n > MAX_CHUNK_BYTES):
            flush()
        chunk.append(element)
        size += n
    flush()
    try:
        (raw_db or RawDatabase()).put_chunks(pending)
    except Exception as exc:
        raise AppError("RAW_ARCHIVE_WRITE_FAILED", "原始凭证库写入或校验失败，业务数据未提交", status_code=503) from exc
    return output


class RawPayloadReader:
    def __init__(self, storage=None, *, raw_db=None):
        self.raw_db = raw_db
        self.cache = OrderedDict()

    def iter_rows(self, rows):
        """Preserve original order while fetching up to eight chunks per round trip."""
        pending = []
        keys = set()

        def flush():
            try:
                missing = keys.difference(self.cache)
                if missing:
                    if self.raw_db is None:
                        self.raw_db = RawDatabase()
                    for key, payload in self.raw_db.read_chunks(sorted(missing)).items():
                        if payload.get("version") != 2 or digest(serialize(payload)) != key:
                            raise ValueError("Raw reference hash mismatch")
                        self.cache[key] = payload
                    # Keep every chunk required by this group in the bounded cache.
                    for key in list(self.cache):
                        if len(self.cache) <= MAX_CACHE_CHUNKS:
                            break
                        if key not in keys:
                            del self.cache[key]
            except Exception as exc:
                raise AppError("RAW_ARCHIVE_READ_FAILED", "原始凭证库缺失或校验失败，已停止读取与重建", status_code=503) from exc
            for row in pending:
                yield self.read(row)

        for row in rows:
            ref = row.raw_archive_ref
            key = ref.get("sha256") if isinstance(ref, dict) else None
            if key is not None and (not isinstance(key, str) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key)):
                raise AppError("RAW_ARCHIVE_READ_FAILED", "原始凭证引用无效", status_code=503)
            if pending and (len(pending) >= MAX_ROWS * MAX_CACHE_CHUNKS or
                            key is not None and key not in keys and len(keys) >= MAX_CACHE_CHUNKS):
                yield from flush()
                pending.clear()
                keys.clear()
            pending.append(row)
            if key is not None:
                keys.add(key)
        if pending:
            yield from flush()

    def read(self, row):
        ref = row.raw_archive_ref
        if ref is None:
            return row.raw_data
        try:
            if ref.get("version") != 2 or row.raw_data != {}:
                raise ValueError("Invalid or ambiguous raw reference")
            key = ref["sha256"]
            if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
                raise ValueError("Invalid source hash")
            if self.raw_db is None:
                self.raw_db = RawDatabase()
            payload = self.cache.get(key)
            if payload is None:
                payload = self.raw_db.read_chunk(key)
                if payload.get("version") != 2 or digest(serialize(payload)) != key:
                    raise ValueError("Raw reference hash mismatch")
                self.cache[key] = payload
                if len(self.cache) > MAX_CACHE_CHUNKS:
                    self.cache.popitem(last=False)
            else:
                self.cache.move_to_end(key)
            if payload["batch_id"] != row.batch_id or payload["batch_token"] != ref["batch_token"]:
                raise ValueError("Raw batch mismatch")
            index = ref["index"]
            if type(index) is not int or not 0 <= index < len(payload["rows"]):
                raise ValueError("Invalid raw row index")
            number, value = payload["rows"][index]
            if number != row.row_number or not isinstance(value, dict):
                raise ValueError("Raw row identity mismatch")
            return copy.deepcopy(value)
        except Exception as exc:
            raise AppError("RAW_ARCHIVE_READ_FAILED", "原始凭证库缺失或校验失败，已停止读取与重建", status_code=503) from exc
