"""Database sync engine: pg_dump + single-transaction pg_restore with guards.

The same engine backs both the FastAPI manual trigger and the standalone
``scripts/sync_db_to_neon.py`` cron/systemd entry point.
"""
from __future__ import annotations

import gzip
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from app.modules.database_center import config_store
from app.modules.database_center.markers import (
    SyncBlocked,
    evaluate_sync_guard,
    post_sync_markers,
    promotion_markers,
    read_marker,
    write_marker,
)

KEY_TABLES = (
    "users",
    "roles",
    "entities",
    "accounts",
    "journal_vouchers",
    "journal_lines",
    "import_batches",
    "import_raw_rows",
    "invoices",
    "goods_receipts",
    "audit_logs",
    "system_meta",
)

_SYNC_THREAD_LOCK = threading.Lock()


class SyncFailed(RuntimeError):
    """Runtime sync failure (already sanitized for logging)."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize(text_value: str) -> str:
    """Strip credentials from command output before it is stored or returned."""
    cleaned = re.sub(r"://[^/@\s]+@", "://***@", text_value or "")
    cleaned = re.sub(r"(password=)\S+", r"\1***", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()[:2000]


def pg_url(value: str) -> str:
    """Return a libpq-compatible URL (psycopg driver) without logging it."""
    url = make_url(value.strip())
    return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


def libpq_url(value: str) -> str:
    """Plain postgresql:// URL accepted by pg_dump/pg_restore."""
    url = make_url(value.strip())
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def _tool_path(env_name: str, binary: str) -> str:
    configured = os.environ.get(env_name)
    if configured and Path(configured).exists():
        return configured
    found = shutil.which(binary)
    if not found:
        raise SyncBlocked(f"未找到 {binary} 可执行文件，请安装 PostgreSQL 客户端或配置 {env_name}", "MISSING_PG_TOOL")
    return found


def run_command(args: list[str], *, timeout: int = 3600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env={**os.environ, "PGOPTIONS": "-c statement_timeout=0"},
    )


def _engine(url: str):
    return create_engine(
        pg_url(url),
        poolclass=NullPool,
        connect_args={"connect_timeout": 10},
        hide_parameters=True,
    )


def probe_node(node_key: str, url: str | None) -> dict[str, Any]:
    """Read-only connectivity/capacity/revision probe for one node."""
    started = time.perf_counter()
    result: dict[str, Any] = {
        "connectivity": "unconfigured",
        "latency_ms": None,
        "alembic_revision": None,
        "size_bytes": None,
        "server_version": None,
        "marker": None,
        "error": None,
    }
    if not url:
        return result
    engine = None
    try:
        engine = _engine(url)
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT current_setting('server_version') AS version, "
                    "pg_database_size(current_database()) AS size_bytes"
                )
            ).mappings().one()
            has_alembic = conn.execute(text("SELECT to_regclass('public.alembic_version')")).scalar_one()
            revision = None
            if has_alembic:
                revision = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar_one_or_none()
        result.update(
            connectivity="ok",
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            alembic_revision=revision,
            size_bytes=int(row["size_bytes"]) if row["size_bytes"] is not None else None,
            server_version=str(row["version"]) if row["version"] is not None else None,
        )
        result["marker"] = read_marker_from(url, node_key)
    except Exception as exc:
        result.update(
            connectivity="error",
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            error=f"{type(exc).__name__}: 数据库连接或检测失败（凭据已隐藏）",
        )
    finally:
        if engine is not None:
            engine.dispose()
    return result


def read_marker_from(url: str, node_key: str) -> dict[str, Any] | None:
    engine = None
    try:
        engine = _engine(url)
        with engine.connect() as conn:
            return read_marker(conn, node_key)
    except Exception:
        return None
    finally:
        if engine is not None:
            engine.dispose()


def write_marker_to(url: str, node_key: str, role: str, generation: int, sync_id: str | None = None) -> None:
    engine = None
    try:
        engine = _engine(url)
        with engine.begin() as conn:
            write_marker(conn, node_key, role, generation, sync_id)
    finally:
        if engine is not None:
            engine.dispose()


def consistency_snapshot(url: str) -> dict[str, Any]:
    """Table count and key-table row counts for one database."""
    engine = _engine(url)
    try:
        with engine.connect() as conn:
            table_count = int(
                conn.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                    )
                ).scalar_one()
            )
            key_tables: dict[str, int | None] = {}
            for table in KEY_TABLES:
                exists = conn.execute(text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}).scalar_one()
                if exists is None:
                    key_tables[table] = None
                else:
                    key_tables[table] = int(conn.execute(text(f'SELECT count(*) FROM public."{table}"')).scalar_one())
        return {"table_count": table_count, "key_tables": key_tables}
    finally:
        engine.dispose()


def compare_consistency(source_snapshot: dict[str, Any], target_snapshot: dict[str, Any]) -> dict[str, Any]:
    source_tables = source_snapshot.get("key_tables", {})
    target_tables = target_snapshot.get("key_tables", {})
    rows = []
    mismatches = []
    for table in sorted(set(source_tables) | set(target_tables)):
        source_count = source_tables.get(table)
        target_count = target_tables.get(table)
        matched = source_count == target_count
        rows.append({"table": table, "source": source_count, "target": target_count, "match": matched})
        if not matched:
            mismatches.append(table)
    table_match = source_snapshot.get("table_count") == target_snapshot.get("table_count")
    return {
        "status": "ok" if table_match and not mismatches else "mismatch",
        "checked_at": now_iso(),
        "table_count": {"source": source_snapshot.get("table_count"), "target": target_snapshot.get("table_count")},
        "table_count_match": table_match,
        "key_tables": rows,
        "mismatches": mismatches,
    }


def live_consistency(source_node: str, target_node: str) -> dict[str, Any]:
    state = config_store.load_state()
    source_url = config_store.resolve_connection(source_node, state)
    target_url = config_store.resolve_connection(target_node, state)
    if config_store.node_locked(target_node):
        return {"status": "locked", "message": "目标节点已锁定，未执行一致性检查", "checked_at": now_iso()}
    if not source_url or not target_url:
        return {"status": "not_configured", "message": "源或目标节点连接未配置", "checked_at": now_iso()}
    try:
        source_snapshot = consistency_snapshot(source_url)
        target_snapshot = consistency_snapshot(target_url)
        result = compare_consistency(source_snapshot, target_snapshot)
        result.update(source=source_node, target=target_node)
        return result
    except Exception as exc:
        return {
            "status": "unavailable",
            "message": f"{type(exc).__name__}: 一致性检查失败（凭据已隐藏）",
            "checked_at": now_iso(),
            "source": source_node,
            "target": target_node,
        }


def resolve_direction(direction: str | None, state: dict[str, Any] | None = None) -> tuple[str, str]:
    """Map a requested direction to (source, target) using the active primary."""
    current = state if state is not None else config_store.load_state()
    active = current["config"]["active_primary"]
    other = "neon" if active == "q4" else "q4" if active == "neon" else None
    if other is None:
        raise SyncBlocked("当前主库配置不支持同步方向，请先切换到 Q4 或 Neon", "INVALID_PRIMARY")
    expected = f"{active}_to_{other}"
    requested = (direction or "auto").strip().lower()
    if requested in ("auto", expected, f"{active}->{other}"):
        return active, other
    if requested in (f"{other}_to_{active}", f"{other}->{active}"):
        raise SyncBlocked(
            f"当前主库为 {active}，只能从 {active} 同步到 {other}；反向同步需先切换主库",
            "DIRECTION_MISMATCH",
        )
    raise SyncBlocked("未知的同步方向", "INVALID_DIRECTION")


def validate_sync_request(source: str, target: str, state: dict[str, Any] | None = None) -> None:
    current = state if state is not None else config_store.load_state()
    for key in (source, target):
        if key not in config_store.NODES:
            raise SyncBlocked("未知的数据库节点", "UNKNOWN_NODE")
        if config_store.node_locked(key):
            raise SyncBlocked("Supabase 节点已锁定（暂未接入），禁止同步写入", "NODE_LOCKED")
    if source == target:
        raise SyncBlocked("源节点与目标节点不能相同", "SAME_NODE")
    if source != current["config"]["active_primary"]:
        raise SyncBlocked("只有当前主库可以作为同步源", "SOURCE_NOT_ACTIVE_PRIMARY")
    if not config_store.resolve_connection(source, current):
        raise SyncBlocked("源节点连接未配置", "NODE_NOT_CONFIGURED")
    if not config_store.resolve_connection(target, current):
        raise SyncBlocked("目标节点连接未配置", "NODE_NOT_CONFIGURED")


def _lock_path() -> Path:
    return config_store.state_dir() / "sync.lock"


def lock_is_held() -> bool:
    path = _lock_path()
    if not path.exists():
        return False
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return False
    # Stale lock from a crashed process expires after 6 hours.
    if age > 6 * 3600:
        try:
            path.unlink()
        except OSError:
            pass
        return False
    return True


def _acquire_lock(sync_id: str) -> None:
    config_store.state_dir().mkdir(parents=True, exist_ok=True)
    if not _SYNC_THREAD_LOCK.acquire(blocking=False):
        raise SyncBlocked("已有同步任务正在执行", "SYNC_LOCKED")
    try:
        if lock_is_held():
            raise SyncBlocked("已有同步任务正在执行", "SYNC_LOCKED")
        fd = os.open(str(_lock_path()), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{sync_id} {os.getpid()} {now_iso()}")
    except Exception:
        _SYNC_THREAD_LOCK.release()
        raise


def _release_lock() -> None:
    try:
        _lock_path().unlink()
    except OSError:
        pass
    try:
        config_store.write_lock(None)
    except Exception:
        pass
    try:
        _SYNC_THREAD_LOCK.release()
    except RuntimeError:
        pass


MAX_SNAPSHOT_VERSIONS = 5


def _prune_local_snapshots(local_dir: Path, keep: int = MAX_SNAPSHOT_VERSIONS) -> int:
    """Keep only the newest `keep` compressed dumps in local snapshot storage."""
    if keep <= 0 or not local_dir.exists():
        return 0
    files = sorted((p for p in local_dir.iterdir() if p.is_file() and p.name.endswith(".dump.gz")), key=lambda p: p.name)
    stale = files[:-keep] if len(files) > keep else []
    removed = 0
    for path in stale:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _prune_r2_snapshots(client: Any, bucket: str, prefix: str, keep: int = MAX_SNAPSHOT_VERSIONS) -> int:
    """Keep only the newest `keep` compressed dumps under `prefix` in R2."""
    if keep <= 0:
        return 0
    keys: list[str] = []
    token: str | None = None
    while True:
        params: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            params["ContinuationToken"] = token
        resp = client.list_objects_v2(**params)
        for item in resp.get("Contents") or []:
            key = item.get("Key")
            if isinstance(key, str) and key.endswith(".dump.gz"):
                keys.append(key)
        if not resp.get("IsTruncated"):
            break
        token = resp.get("NextContinuationToken")
        if not token:
            break
    keys.sort()
    stale = keys[:-keep] if len(keys) > keep else []
    removed = 0
    for key in stale:
        client.delete_object(Bucket=bucket, Key=key)
        removed += 1
    return removed


def _archive_snapshot(dump_path: Path, source_node: str, sync_id: str) -> dict[str, Any]:
    """Compress the custom-format dump and archive it (R2 when configured), retaining latest 5 versions."""
    compressed_path = dump_path.with_suffix(dump_path.suffix + ".gz")
    with open(dump_path, "rb") as source, gzip.open(compressed_path, "wb", compresslevel=6) as target:
        shutil.copyfileobj(source, target)
    data = compressed_path.read_bytes()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    prefix = f"db-snapshots/{source_node}/"
    object_key = f"{prefix}{stamp}-{sync_id}.dump.gz"
    try:
        from app.core.config import get_settings
        from app.core.storage import R2StorageBackend

        settings = get_settings()
        if settings.storage_backend == "r2" and settings.r2_bucket:
            storage = R2StorageBackend(
                endpoint_url=settings.r2_endpoint_url or "",
                bucket=settings.r2_bucket,
                access_key_id=settings.r2_access_key_id or "",
                secret_access_key=settings.r2_secret_access_key or "",
                region=settings.r2_region,
            )
            storage.client.put_object(
                Bucket=settings.r2_bucket,
                Key=object_key,
                Body=data,
                ContentType="application/gzip",
                Metadata={"source_node": source_node, "sync_id": sync_id},
            )
            result: dict[str, Any] = {
                "backend": "r2",
                "object_key": object_key,
                "byte_size": len(data),
                "retained_versions": MAX_SNAPSHOT_VERSIONS,
            }
            try:
                result["pruned_count"] = _prune_r2_snapshots(storage.client, settings.r2_bucket, prefix)
            except Exception as prune_exc:
                result["warning"] = sanitize(f"旧快照清理失败: {type(prune_exc).__name__}")
            return result
    except Exception as exc:
        # Fall back to a local snapshot copy if R2 is unavailable, and record why.
        local_dir = config_store.state_dir() / "snapshots"
        local_dir.mkdir(parents=True, exist_ok=True)
        local_path = local_dir / Path(object_key).name
        local_path.write_bytes(data)
        pruned = _prune_local_snapshots(local_dir)
        return {
            "backend": "local",
            "object_key": str(local_path),
            "byte_size": len(data),
            "retained_versions": MAX_SNAPSHOT_VERSIONS,
            "pruned_count": pruned,
            "warning": sanitize(f"R2 上传失败，已保存本地快照: {type(exc).__name__}"),
        }
    local_dir = config_store.state_dir() / "snapshots"
    local_dir.mkdir(parents=True, exist_ok=True)
    local_path = local_dir / Path(object_key).name
    local_path.write_bytes(data)
    pruned = _prune_local_snapshots(local_dir)
    return {
        "backend": "local",
        "object_key": str(local_path),
        "byte_size": len(data),
        "retained_versions": MAX_SNAPSHOT_VERSIONS,
        "pruned_count": pruned,
    }


def _new_entry(source: str, target: str, trigger: str, actor: str | None, sync_id: str) -> dict[str, Any]:
    return {
        "id": sync_id,
        "kind": "sync",
        "source": source,
        "target": target,
        "trigger": trigger,
        "actor": actor,
        "status": "running",
        "started_at": now_iso(),
        "finished_at": None,
        "duration_ms": None,
        "message": "同步任务已开始",
        "logs": [],
        "consistency": None,
        "snapshot": None,
    }


def _log(entry: dict[str, Any], message: str) -> None:
    entry.setdefault("logs", []).append(f"[{now_iso()}] {sanitize(message)}")
    if len(entry["logs"]) > 200:
        entry["logs"] = entry["logs"][-200:]


def execute_sync(
    source_node: str,
    target_node: str,
    *,
    trigger: str = "manual",
    actor: str | None = None,
    sync_id: str | None = None,
) -> dict[str, Any]:
    """Run one full guarded sync. Never raises for runtime failures; returns the job entry."""
    state = config_store.load_state()
    sync_id = sync_id or uuid4().hex[:16]
    entry = _new_entry(source_node, target_node, trigger, actor, sync_id)
    started = time.perf_counter()
    locked = False
    temp_dir: Path | None = None
    try:
        validate_sync_request(source_node, target_node, state)
        _acquire_lock(sync_id)
        locked = True
        config_store.write_lock(
            {"sync_id": sync_id, "source": source_node, "target": target_node, "started_at": entry["started_at"]}
        )
        config_store.append_history(entry)

        source_url = config_store.resolve_connection(source_node, state)
        target_url = config_store.resolve_connection(target_node, state)
        assert source_url and target_url

        _log(entry, f"检查 {source_node} 与 {target_node} 连通性")
        source_probe = probe_node(source_node, source_url)
        target_probe = probe_node(target_node, target_url)
        if source_probe["connectivity"] != "ok":
            raise SyncFailed(f"源节点 {source_node} 无法连接")
        if target_probe["connectivity"] != "ok":
            raise SyncFailed(f"目标节点 {target_node} 无法连接")

        guard_plan = evaluate_sync_guard(source_node, target_node, source_probe.get("marker"), target_probe.get("marker"))
        _log(entry, f"防脑裂检查通过：代次 {guard_plan['source_generation']} -> {guard_plan['new_generation']}")

        # Ensure the source carries a primary marker before it is dumped.
        write_marker_to(source_url, source_node, "primary", guard_plan["source_generation"], sync_id)

        pg_dump = _tool_path("PG_DUMP_BIN", "pg_dump")
        pg_restore = _tool_path("PG_RESTORE_BIN", "pg_restore")
        temp_dir = Path(tempfile.mkdtemp(prefix="workos-db-sync-"))
        dump_path = temp_dir / f"{source_node}-{sync_id}.dump"

        _log(entry, f"pg_dump 导出 {source_node}")
        dump_result = run_command(
            [pg_dump, "--format=custom", "--no-owner", "--no-privileges", "--file", str(dump_path), libpq_url(source_url)]
        )
        if dump_result.returncode != 0:
            raise SyncFailed(f"pg_dump 失败: {sanitize(dump_result.stderr or dump_result.stdout)}")
        dump_size = dump_path.stat().st_size
        _log(entry, f"pg_dump 完成，文件大小 {dump_size} 字节")

        if state["config"].get("snapshot_enabled"):
            _log(entry, "生成压缩快照并归档")
            entry["snapshot"] = _archive_snapshot(dump_path, source_node, sync_id)
            _log(entry, f"快照归档完成：{entry['snapshot'].get('backend')}")

        _log(entry, f"pg_restore 单事务恢复至 {target_node}")
        restore_result = run_command(
            [
                pg_restore,
                "--clean",
                "--if-exists",
                "--no-owner",
                "--no-privileges",
                "--single-transaction",
                "--exit-on-error",
                "--dbname",
                libpq_url(target_url),
                str(dump_path),
            ]
        )
        if restore_result.returncode != 0:
            raise SyncFailed(
                f"pg_restore 失败（单事务已回滚，目标库保持原状）: {sanitize(restore_result.stderr or restore_result.stdout)}"
            )
        _log(entry, "pg_restore 完成")

        # Restore overwrote the target marker with the source's marker. Immediately
        # rewrite both markers so the target is a standby at the new generation.
        source_marker, target_marker = post_sync_markers(source_node, target_node, guard_plan, sync_id)
        try:
            write_marker_to(target_url, target_node, target_marker["role"], target_marker["generation"], sync_id)
        except Exception:
            write_marker_to(target_url, target_node, target_marker["role"], target_marker["generation"], sync_id)
        write_marker_to(source_url, source_node, source_marker["role"], source_marker["generation"], sync_id)
        _log(entry, f"同步标记更新完成，代次 {target_marker['generation']}")

        _log(entry, "执行表数量与关键表行数一致性校验")
        consistency = compare_consistency(consistency_snapshot(source_url), consistency_snapshot(target_url))
        consistency.update(source=source_node, target=target_node)
        entry["consistency"] = consistency
        _log(entry, "一致性校验通过" if consistency["status"] == "ok" else "一致性校验存在差异")

        entry["status"] = "succeeded" if consistency["status"] == "ok" else "warning"
        entry["message"] = "同步完成且一致性校验通过" if consistency["status"] == "ok" else "同步完成，但一致性校验存在差异"
    except Exception as exc:
        entry["status"] = "failed"
        entry["message"] = sanitize(str(exc)) or f"{type(exc).__name__} 同步失败"
        _log(entry, f"同步失败：{entry['message']}")
    finally:
        entry["finished_at"] = now_iso()
        entry["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
        try:
            config_store.append_history(entry)
        except Exception:
            pass
        if locked:
            _release_lock()
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
    return entry


def start_sync_job(
    direction: str | None = None,
    *,
    trigger: str = "manual",
    actor: str | None = None,
) -> dict[str, Any]:
    """Validate and launch a background sync job; returns the job entry immediately."""
    state = config_store.load_state()
    source_node, target_node = resolve_direction(direction, state)
    validate_sync_request(source_node, target_node, state)
    if lock_is_held():
        raise SyncBlocked("已有同步任务正在执行", "SYNC_LOCKED")
    sync_id = uuid4().hex[:16]
    entry = _new_entry(source_node, target_node, trigger, actor, sync_id)
    config_store.append_history(entry)
    thread = threading.Thread(
        target=execute_sync,
        kwargs={
            "source_node": source_node,
            "target_node": target_node,
            "trigger": trigger,
            "actor": actor,
            "sync_id": sync_id,
        },
        daemon=True,
        name=f"workos-db-sync-{sync_id}",
    )
    thread.start()
    return entry


def switch_primary(
    target_node: str,
    *,
    sync_first: bool = True,
    verify_consistency: bool = True,
    actor: str | None = None,
) -> dict[str, Any]:
    """Planned primary switch with pre-checks, optional sync and marker promotion."""
    state = config_store.load_state()
    if target_node not in config_store.NODES:
        raise SyncBlocked("未知的数据库节点", "UNKNOWN_NODE")
    if config_store.node_locked(target_node):
        raise SyncBlocked("Supabase 节点已锁定（暂未接入），禁止切换为主库", "NODE_LOCKED")
    current_primary = state["config"]["active_primary"]
    if target_node == current_primary:
        raise SyncBlocked("目标节点已经是当前主库", "ALREADY_PRIMARY")
    target_url = config_store.resolve_connection(target_node, state)
    source_url = config_store.resolve_connection(current_primary, state)
    if not target_url:
        raise SyncBlocked("目标节点连接未配置", "NODE_NOT_CONFIGURED")
    target_probe = probe_node(target_node, target_url)
    if target_probe["connectivity"] != "ok":
        raise SyncBlocked("目标节点连通性检查失败", "TARGET_UNREACHABLE")
    if source_url:
        source_probe = probe_node(current_primary, source_url)
        if source_probe["connectivity"] != "ok":
            raise SyncBlocked("当前主库连通性检查失败", "SOURCE_UNREACHABLE")
    else:
        source_probe = {"connectivity": "unconfigured", "marker": None}

    job = None
    if sync_first:
        job = execute_sync(current_primary, target_node, trigger="switch", actor=actor)
        if job["status"] not in ("succeeded", "warning"):
            raise SyncBlocked(f"切换前同步失败：{job['message']}", "PRESWITCH_SYNC_FAILED")
    if verify_consistency:
        source_snapshot = consistency_snapshot(source_url or target_url)
        target_snapshot = consistency_snapshot(target_url)
        consistency = compare_consistency(source_snapshot, target_snapshot)
        if consistency["status"] != "ok":
            raise SyncBlocked("切换前一致性校验未通过，已取消切换", "CONSISTENCY_FAILED")
    else:
        consistency = None

    promoted, demoted = promotion_markers(
        target_node,
        current_primary,
        target_probe.get("marker"),
        source_probe.get("marker"),
    )
    write_marker_to(target_url, target_node, promoted["role"], promoted["generation"])
    if source_url:
        try:
            write_marker_to(source_url, current_primary, demoted["role"], demoted["generation"])
        except Exception:
            # Target is already promoted; source marker will be corrected on next sync/status.
            pass

    state = config_store.load_state()
    state["config"]["active_primary"] = target_node
    config_store.save_state(state)
    return {
        "status": "switched",
        "active_primary": target_node,
        "previous_primary": current_primary,
        "generation": promoted["generation"],
        "sync_job": job,
        "consistency": consistency,
        "restart_required": True,
        "restart_instruction": (
            f"主库配置已切换为 {target_node}。请将运行环境的 DATABASE_URL 更新为 {target_node} 连接串"
            f"（DB_PROVIDER 按需设为 {'neon' if target_node == 'neon' else 'self_hosted'}，"
            "RAW_DB_ENABLED=false），并重启 WORK-OS 服务以让所有进程使用新主库。"
        ),
    }


def status_overview() -> dict[str, Any]:
    """Full status for all three nodes plus schedule, consistency and lock info."""
    state = config_store.load_state()
    config = config_store.public_config(state)
    active = config["active_primary"]
    nodes: list[dict[str, Any]] = []
    markers: dict[str, Any] = {}
    last = config_store.last_sync(state)

    for key in config_store.NODE_KEYS:
        definition = config_store.NODES[key]
        connection = config_store.mask_connection(config_store.resolve_connection(key, state))
        locked = config_store.node_locked(key)
        enabled = config_store.node_enabled(key)
        node: dict[str, Any] = {
            "key": key,
            "name": definition["name"],
            "short_name": definition["short_name"],
            "provider": definition["provider"],
            "is_primary": active == key,
            "role": "primary" if active == key else "standby",
            "role_label": "当前主库" if active == key else "备用库",
            "locked": locked,
            "enabled": enabled,
            "configured": connection["configured"],
            "connection": connection,
            "quota_mb": definition["quota_mb"],
            "connectivity": "locked" if locked else "unconfigured",
            "latency_ms": None,
            "alembic_revision": None,
            "size_bytes": None,
            "size_mb": None,
            "server_version": None,
            "quota_warning": None,
            "marker": None,
            "last_sync_at": None,
            "last_sync_status": None,
            "message": None,
        }
        if locked:
            node["message"] = "暂未接入 · 当前线上主库已锁定保护"
        elif connection["configured"]:
            url = config_store.resolve_connection(key, state)
            probe = probe_node(key, url)
            node.update(
                connectivity=probe["connectivity"],
                latency_ms=probe["latency_ms"],
                alembic_revision=probe["alembic_revision"],
                size_bytes=probe["size_bytes"],
                size_mb=round(probe["size_bytes"] / 1_000_000, 2) if probe["size_bytes"] is not None else None,
                server_version=probe["server_version"],
                marker=probe["marker"],
                message=probe["error"],
            )
            if probe["size_bytes"] is not None and definition["quota_mb"]:
                from app.core.capacity import capacity_status

                warning = capacity_status(probe["size_bytes"], definition["quota_mb"])
                node["quota_warning"] = {
                    "level": warning["level"],
                    "used_pct": warning["used_pct"],
                    "budget_mb": definition["quota_mb"],
                    "remaining_bytes": warning["remaining_bytes"],
                }
            markers[key] = probe["marker"]
        else:
            node["message"] = "节点连接未配置"
        if last:
            if last.get("target") == key or last.get("source") == key:
                node["last_sync_at"] = last.get("finished_at") or last.get("started_at")
                node["last_sync_status"] = last.get("status")
        nodes.append(node)

    # Live consistency between the active primary and its standby (never locked nodes).
    standby = "neon" if active == "q4" else "q4" if active == "neon" else None
    if standby and not config_store.node_locked(standby):
        consistency = live_consistency(active, standby)
    else:
        consistency = {"status": "unavailable", "message": "当前没有可校验的备用节点", "checked_at": now_iso()}

    lock = config_store.read_lock(state)
    if lock and not lock_is_held():
        lock = None
    anti_split_brain = {
        "locked": lock_is_held(),
        "active_lock": lock,
        "active_primary": active,
        "markers": markers,
        "guard": "engaged" if lock_is_held() else "ready",
    }
    return {
        "checked_at": now_iso(),
        "config": config,
        "nodes": nodes,
        "active_primary": active,
        "last_sync": last,
        "consistency": consistency,
        "anti_split_brain": anti_split_brain,
        "history": config_store.recent_history(state, limit=20),
    }


def run_consistency_check() -> dict[str, Any]:
    state = config_store.load_state()
    active = state["config"]["active_primary"]
    standby = "neon" if active == "q4" else "q4" if active == "neon" else None
    if not standby:
        return {"status": "unavailable", "message": "当前没有可校验的备用节点", "checked_at": now_iso()}
    return live_consistency(active, standby)


def architecture_backup_summary() -> dict[str, Any] | None:
    """Fast, local-state backup summary for the System Architecture table."""
    try:
        state = config_store.load_state()
        config = config_store.public_config(state)
        active = config["active_primary"]
        standby = "neon" if active == "q4" else "q4" if active == "neon" else None
        if not standby or config_store.node_locked(standby):
            return None
        standby_url = config_store.resolve_connection(standby, state)
        if not standby_url:
            return None
        definition = config_store.NODES[standby]
        last = config_store.last_sync(state)
        schedule_desc = (
            f"每日 {config['schedule_time']} 自动同步"
            if config.get("auto_sync_enabled")
            else "手动同步"
        )
        if config.get("snapshot_enabled"):
            schedule_desc += " + 5版本快照"
        last_status = last.get("status") if isinstance(last, dict) else None
        status_label = (
            "ok" if last_status == "succeeded"
            else "待首次同步" if not last_status
            else str(last_status)
        )
        return {
            "target": definition["name"],
            "strategy": schedule_desc,
            "status": status_label,
            "last_backup_at": (last.get("finished_at") or last.get("started_at")) if isinstance(last, dict) else None,
        }
    except Exception:
        return None


def _already_scheduled_today(state: dict[str, Any], today_key: str, tz) -> bool:
    for entry in reversed(state.get("history") or []):
        if entry.get("trigger") != "schedule":
            continue
        raw_ts = entry.get("started_at")
        if not isinstance(raw_ts, str):
            continue
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.astimezone(tz).strftime("%Y-%m-%d") == today_key:
            return True
    return False


def scheduler_worker(stop_event: threading.Event, poll_seconds: float = 30.0) -> None:
    """Background daily auto-sync scheduler for Q4 primary -> Neon standby."""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(config_store.SCHEDULE_TIMEZONE)
    last_triggered_date: str | None = None
    while not stop_event.is_set():
        try:
            state = config_store.load_state()
            config = state.get("config") or {}
            if config.get("auto_sync_enabled") and config.get("schedule_frequency") == "daily":
                now_cn = datetime.now(tz)
                today_key = now_cn.strftime("%Y-%m-%d")
                hhmm = now_cn.strftime("%H:%M")
                if (
                    hhmm == config.get("schedule_time")
                    and last_triggered_date != today_key
                    and not _already_scheduled_today(state, today_key, tz)
                ):
                    source_node, target_node = resolve_direction("auto", state)
                    if (
                        not lock_is_held()
                        and config_store.resolve_connection(source_node, state)
                        and config_store.resolve_connection(target_node, state)
                    ):
                        last_triggered_date = today_key
                        execute_sync(source_node, target_node, trigger="schedule", actor="system-scheduler")
        except Exception:
            pass
        stop_event.wait(poll_seconds)
