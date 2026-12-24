from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import boto3
from botocore.exceptions import ClientError

from app.core.config import Settings


class ArchiveKeyConflict(RuntimeError):
    """An immutable R2 key already contains different bytes."""


@dataclass(frozen=True)
class StoredObject:
    """Immutable metadata returned after archiving an evidence file."""

    sha256: str
    backend: str
    object_key: str
    byte_size: int
    deduplicated: bool


class StorageBackend(Protocol):
    """Unified object storage interface (local filesystem or Cloudflare R2)."""

    backend_name: str

    def put_bytes(self, data: bytes, *, content_type: str = "application/octet-stream") -> StoredObject:
        ...

    def get_bytes(self, object_key: str, *, expected_sha256: str | None = None) -> bytes:
        ...

    def exists(self, object_key: str) -> bool:
        ...

    def delete_object(self, object_key: str) -> bool:
        ...


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sharded_object_key(sha256: str) -> str:
    return f"originals/{sha256[:2]}/{sha256[2:4]}/{sha256}"


class LocalStorageBackend:
    """Immutable SHA-256 content-addressed local mirror storage."""

    backend_name = "local"

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve_key(self, object_key: str) -> Path:
        clean_key = object_key.lstrip("/\\")
        target = (self.root / clean_key).resolve()
        if self.root not in target.parents and target != self.root:
            raise ValueError("Invalid object_key escaping storage root")
        return target

    def put_bytes(self, data: bytes, *, content_type: str = "application/octet-stream") -> StoredObject:
        if not data:
            raise ValueError("Cannot archive empty file")
        digest = compute_sha256(data)
        key = sharded_object_key(digest)
        target = self._resolve_key(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            existing_digest = compute_sha256(target.read_bytes())
            if existing_digest != digest:
                raise RuntimeError(f"Storage integrity mismatch at {key}")
            return StoredObject(
                sha256=digest,
                backend=self.backend_name,
                object_key=key,
                byte_size=len(data),
                deduplicated=True,
            )
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{digest[:12]}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return StoredObject(
            sha256=digest,
            backend=self.backend_name,
            object_key=key,
            byte_size=len(data),
            deduplicated=False,
        )

    def put_archive_bytes(self, data: bytes, *, object_key: str, content_type: str) -> StoredObject:
        if not data:
            raise ValueError("Cannot archive empty file")
        digest = compute_sha256(data)
        target = self._resolve_key(object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            duplicate = False
        except FileExistsError:
            if compute_sha256(target.read_bytes()) != digest:
                raise ArchiveKeyConflict(object_key) from None
            duplicate = True
        return StoredObject(digest, self.backend_name, object_key, len(data), duplicate)

    def get_bytes(self, object_key: str, *, expected_sha256: str | None = None) -> bytes:
        target = self._resolve_key(object_key)
        if not target.exists():
            raise FileNotFoundError(f"Evidence object not found: {object_key}")
        data = target.read_bytes()
        if expected_sha256 and compute_sha256(data) != expected_sha256:
            raise RuntimeError(f"Evidence integrity verification failed for {object_key}")
        return data

    def exists(self, object_key: str) -> bool:
        return self._resolve_key(object_key).exists()

    def delete_object(self, object_key: str) -> bool:
        target = self._resolve_key(object_key)
        if target.exists():
            target.unlink()
            return True
        return False


class R2StorageBackend:
    """Cloudflare R2 S3-compatible immutable evidence storage."""

    backend_name = "r2"

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "auto",
    ) -> None:
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
        )

    def exists(self, object_key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=object_key)
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def put_bytes(self, data: bytes, *, content_type: str = "application/octet-stream") -> StoredObject:
        if not data:
            raise ValueError("Cannot archive empty file")
        digest = compute_sha256(data)
        key = sharded_object_key(digest)
        if self.exists(key):
            return StoredObject(
                sha256=digest,
                backend=self.backend_name,
                object_key=key,
                byte_size=len(data),
                deduplicated=True,
            )
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": digest},
        )
        return StoredObject(
            sha256=digest,
            backend=self.backend_name,
            object_key=key,
            byte_size=len(data),
            deduplicated=False,
        )

    def put_archive_bytes(self, data: bytes, *, object_key: str, content_type: str) -> StoredObject:
        """Write a categorized original without replacing an existing object."""
        if not data:
            raise ValueError("Cannot archive empty file")
        digest = compute_sha256(data)
        try:
            self.client.put_object(
                Bucket=self.bucket, Key=object_key, Body=data, ContentType=content_type,
                Metadata={"sha256": digest}, IfNoneMatch="*",
            )
            duplicate = False
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise
            self.get_bytes(object_key, expected_sha256=digest)
            duplicate = True
        return StoredObject(digest, self.backend_name, object_key, len(data), duplicate)

    def get_bytes(self, object_key: str, *, expected_sha256: str | None = None) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=object_key)
        data: bytes = response["Body"].read()
        if expected_sha256 and compute_sha256(data) != expected_sha256:
            raise ArchiveKeyConflict(f"R2 evidence integrity verification failed for {object_key}")
        return data

    def delete_object(self, object_key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=object_key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        self.client.delete_object(Bucket=self.bucket, Key=object_key)
        return True


def check_exists_many(
    storage: StorageBackend,
    keys: list[str] | set[str],
    *,
    max_workers: int = 8,
) -> dict[str, bool | None]:
    """Check object existence in parallel; returns None per key if storage is unreachable."""
    unique_keys = [k for k in dict.fromkeys(keys) if k]
    if not unique_keys:
        return {}

    def _probe(key: str) -> tuple[str, bool | None]:
        try:
            return key, bool(storage.exists(key))
        except Exception:
            return key, None

    if len(unique_keys) == 1 or max_workers <= 1:
        return dict(_probe(k) for k in unique_keys)

    from concurrent.futures import ThreadPoolExecutor

    workers = min(max_workers, len(unique_keys))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(_probe, unique_keys))


def get_storage_backend(settings: Settings) -> StorageBackend:
    """Construct the active storage backend from application settings."""
    if settings.storage_backend == "r2":
        return R2StorageBackend(
            endpoint_url=settings.r2_endpoint_url or "",
            bucket=settings.r2_bucket or "",
            access_key_id=settings.r2_access_key_id or "",
            secret_access_key=settings.r2_secret_access_key or "",
            region=settings.r2_region,
        )
    return LocalStorageBackend(settings.local_storage_root)
