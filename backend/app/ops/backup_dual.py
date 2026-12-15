"""Read-only dual Supabase + R2 backup, with an explicit completion manifest.

Run only on a trusted host with pg_dump, read-only database/R2 credentials and
sufficient encrypted disk storage. This command does not restore or delete anything.
"""
from __future__ import annotations

from app.ops.file_lock import exclusive_file_lock

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import boto3

from app.core.deployment_targets import same_database, supabase_url
from app.core.storage import sharded_object_key
from app.core.archive_layout import (
    ALLOWED_CN_CATEGORY_DIRS,
    ALLOWED_CN_ITEM_DIRS,
    ARCHIVE_ROOT,
    GROUPS,
    archive_filename,
    archive_period,
    is_valid_cn_period_dir,
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1024 * 1024):
            h.update(block)
    return h.hexdigest()


def targets(env):
    if env.get("APP_ENV") != "production" or env.get("RAW_DB_ENABLED") != "true":
        raise ValueError("Dual production backup requires explicitly enabled dual databases")
    refs = [env.get("SUPABASE_BUSINESS_PROJECT_REF"), env.get("SUPABASE_RAW_PROJECT_REF")]
    if not all(refs) or refs[0] == refs[1]:
        raise ValueError("Two distinct configured project refs are required")
    pairs = [("DATABASE_URL", "BACKUP_DB01_URL"), ("RAW_DATABASE_URL", "BACKUP_DB02_URL")]
    urls = []
    for ref, (app, backup) in zip(refs, pairs, strict=True):
        source = supabase_url(env.get(app), ref)
        readonly = supabase_url(env.get(backup), ref)
        if not same_database(source, readonly):
            raise ValueError("Backup database differs from application target")
        urls.append(readonly)
    endpoint = env.get("R2_ENDPOINT_URL", "").rstrip("/")
    bucket = env.get("R2_BUCKET")
    if (not re.fullmatch(r"https://[0-9a-f]+\.r2\.cloudflarestorage\.com", endpoint)
            or not bucket or bucket != env.get("BACKUP_EXPECTED_R2_BUCKET")
            or endpoint != env.get("BACKUP_EXPECTED_R2_ENDPOINT", "").rstrip("/")):
        raise ValueError("Unexpected R2 backup target")
    if not env.get("R2_BACKUP_ACCESS_KEY_ID") or not env.get("R2_BACKUP_SECRET_ACCESS_KEY"):
        raise ValueError("Dedicated read-only R2 backup credentials are required")
    return urls, endpoint, bucket


def dump_db(url, path, schemas):
    # Do not put credentials in argv or stdout; ignore ambient PG routing variables.
    child = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    child.update(PGPASSWORD=url.password or "", PGSSLMODE=url.query["sslmode"],
                 PGOPTIONS="-c default_transaction_read_only=on")
    if url.query.get("channel_binding"):
        child["PGCHANNELBINDING"] = url.query["channel_binding"]
    args = ["pg_dump", "--format=custom", "--host", url.host, "--port", str(url.port or 5432),
            "--username", url.username or "", "--dbname", url.database, "--no-password",
            "--file", str(path)]
    for schema in schemas:
        args += ["--schema", schema]
    try:
        subprocess.run(args, env=child, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        raise RuntimeError("PostgreSQL backup failed; incomplete directory retained") from None
    return {"file": path.name, "size": path.stat().st_size, "sha256": sha256_file(path)}


def object_digest(key: str) -> str | None:
    """Validate supported key layouts before using keys as filesystem paths.

    Returns the expected SHA-256 digest when encoded in the key, or None for
    human-readable Chinese archive keys (which are still validated for path safety).
    """
    leaf = key.rsplit("/", 1)[-1]
    if re.fullmatch(r"[0-9a-f]{64}", leaf) and key == sharded_object_key(leaf):
        return leaf
    parts = key.split("/")
    if len(parts) == 5 and parts[:2] == ["archive", "by-category"]:
        group, period = parts[2:4]
        digest, sep, filename = leaf.partition("--")
        if (group in {*GROUPS, "other"} and archive_period(period) == period
                and sep and re.fullmatch(r"[0-9a-f]{64}", digest)
                and filename == archive_filename(filename)):
            return digest
    if parts[0] == ARCHIVE_ROOT and leaf == archive_filename(leaf) and leaf not in ("", ".", ".."):
        if len(parts) == 3 and parts[1] in {"货品档案", *ALLOWED_CN_ITEM_DIRS}:
            return None
        if len(parts) == 4 and parts[1] == "货品档案" and parts[2] in ALLOWED_CN_ITEM_DIRS:
            return None
        if len(parts) == 4 and parts[1] in ALLOWED_CN_CATEGORY_DIRS and is_valid_cn_period_dir(parts[2]):
            return None
    manifest = re.fullmatch(r"intake-manifests/company-windows/[0-9]{4}-[0-9]{2}-[0-9]{2}/([0-9a-f]{64})\.json", key)
    if manifest:
        return manifest[1]
    raise RuntimeError("Unexpected object key; backup not marked complete")


def copy_originals(client, bucket, root, previous_root=None):
    """Verify immutable content-addressed keys and sizes while streaming."""
    objects = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            key = item["Key"]
            sha = object_digest(key)
            path = root / key
            path.parent.mkdir(parents=True, exist_ok=True)
            previous = previous_root / key if previous_root is not None else None
            if sha is not None and previous is not None and previous.is_file() and not previous.is_symlink():
                if previous.stat().st_size == item["Size"] and sha256_file(previous) == sha:
                    try:
                        os.link(previous, path)
                        objects.append({"key": key, "size": item["Size"], "sha256": sha})
                        continue
                    except OSError:
                        pass  # Re-fetch if the filesystem does not support hard links.
            response = client.get_object(Bucket=bucket, Key=key)
            if sha is None:
                sha = response.get("Metadata", {}).get("sha256")
            body = response["Body"]
            try:
                with path.open("xb") as out:
                    while block := body.read(1024 * 1024):
                        out.write(block)
            finally:
                body.close()
            actual_sha = sha256_file(path)
            if path.stat().st_size != item["Size"] or actual_sha != sha:
                raise RuntimeError("Original file size or SHA-256 mismatch")
            objects.append({"key": key, "size": item["Size"], "sha256": actual_sha})
    return objects


def latest_objects(destination):
    for manifest in sorted(destination.glob("workos-*/manifest.json"), reverse=True):
        root = manifest.parent / "objects"
        if root.is_dir():
            return root
    return None


def separate_filesystem(source, destination):
    return source.stat().st_dev != destination.stat().st_dev


def mirror_backup(source, destination):
    """Verify independent copy on a different filesystem; no remote deletion."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not destination.is_dir() or not separate_filesystem(source, destination):
        raise ValueError("Mirror destination must be a separate mounted filesystem")
    final = destination / source.name
    if final.exists():
        raise RuntimeError("Mirror backup already exists")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    staging = Path(tempfile.mkdtemp(prefix=".workos-incomplete-", dir=destination))
    previous = latest_objects(destination)
    def copy_file(src, dest, size, sha, reusable=None):
        if src.is_symlink() or src.stat().st_size != size or sha256_file(src) != sha:
            raise RuntimeError("Primary backup checksum mismatch")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if reusable is not None and reusable.is_file() and not reusable.is_symlink() and reusable.stat().st_size == size and sha256_file(reusable) == sha:
            try:
                os.link(reusable, dest)
                return
            except OSError:
                pass
        shutil.copyfile(src, dest)
        if dest.stat().st_size != size or sha256_file(dest) != sha:
            raise RuntimeError("Mirror backup checksum mismatch")
    for entry in manifest["databases"]:
        if entry["file"] not in ("business.dump", "raw.dump"):
            raise RuntimeError("Unexpected database file")
        copy_file(source / entry["file"], staging / entry["file"], entry["size"], entry["sha256"])
    (staging / "objects").mkdir()
    for entry in manifest["originals"]:
        key, sha = entry["key"], entry["sha256"]
        encoded = object_digest(key)
        if not re.fullmatch(r"[0-9a-f]{64}", sha) or (encoded is not None and encoded != sha):
            raise RuntimeError("Unexpected object key")
        copy_file(source / "objects" / key, staging / "objects" / key, entry["size"], sha,
                  previous / key if previous is not None else None)
    shutil.copyfile(source / "manifest.json", staging / "manifest.json")
    staging.rename(final)
    return final


def backup(destination, env=os.environ):
    destination = Path(destination).resolve()
    if not destination.is_dir():
        raise ValueError("Backup destination must be an existing directory")
    with exclusive_file_lock(destination / ".backup.lock"):
        return _backup(destination, env)


def _backup(destination, env):
    urls, endpoint, bucket = targets(env)
    destination = Path(destination).resolve()
    if not destination.is_dir():
        raise ValueError("Backup destination must be an existing directory")
    started = datetime.now(timezone.utc)
    staging = Path(tempfile.mkdtemp(prefix=".workos-incomplete-", dir=destination))
    # DB01 snapshot is captured first. DB02 and R2 are append-only, so later snapshots
    # contain any immutable originals already referenced by the DB01 snapshot.
    # This requires the maintenance policy to prohibit original deletes throughout.
    business = dump_db(urls[0], staging / "business.dump", ["public"])
    raw = dump_db(urls[1], staging / "raw.dump", ["public", "workos_evidence"])
    client = boto3.client("s3", endpoint_url=endpoint, region_name="auto",
                          aws_access_key_id=env["R2_BACKUP_ACCESS_KEY_ID"],
                          aws_secret_access_key=env["R2_BACKUP_SECRET_ACCESS_KEY"])
    objects_root = staging / "objects"
    objects_root.mkdir()
    previous = latest_objects(destination)
    originals = copy_originals(client, bucket, objects_root, previous)
    manifest = {"schema": 1, "started_at": started.isoformat(),
                "completed_at": datetime.now(timezone.utc).isoformat(), "databases": [business, raw],
                "originals": originals, "restoration_verified": False,
                "cross_database_atomic_snapshot": False}
    (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    final = destination / ("workos-" + started.strftime("%Y%m%dT%H%M%S%fZ"))
    if final.exists():
        raise RuntimeError("Backup destination already exists")
    staging.rename(final)
    return final


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--destination", required=True, type=Path)
    ap.add_argument("--mirror-destination", type=Path)
    args = ap.parse_args()
    try:
        result = backup(args.destination)
        if args.mirror_destination:
            mirror_backup(result, args.mirror_destination)
    except Exception as exc:
        # Do not print provider exception contents, SQL/connection credentials, or file names.
        raise SystemExit(f"Backup or mirror failed ({type(exc).__name__}); verify completed snapshots independently.") from None
    print("Backup captured and object checksums verified:", result.name,
          "(restore into an isolated environment still required)")
