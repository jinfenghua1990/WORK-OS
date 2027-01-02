"""Persisted runtime configuration for the Database Management Center.

State lives in a JSON file under ``.local/`` (outside Git). Connection URLs are
resolved from environment variables first and may also be stored in that file;
they are never returned by the API or logged. Passwords are never exposed.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_STATE_DIR = REPO_ROOT / ".local" / "db-center"
STATE_FILENAME = "runtime.json"
SCHEDULE_TIMEZONE = "Asia/Shanghai"
SCHEDULE_FREQUENCIES = ("daily",)
MAX_HISTORY = 50

NODES: dict[str, dict[str, Any]] = {
    "q4": {
        "key": "q4",
        "name": "极空间 Q4 正式主库",
        "short_name": "Q4 PostgreSQL",
        "provider": "PostgreSQL (极空间 Q4)",
        "default_role": "primary",
        "quota_mb": None,
        "locked": False,
        "url_env": "WORKOS_DB_Q4_URL",
    },
    "neon": {
        "key": "neon",
        "name": "Neon 第一备用库",
        "short_name": "Neon PostgreSQL",
        "provider": "Neon PostgreSQL",
        "default_role": "standby",
        "quota_mb": 512,
        "locked": False,
        "url_env": "WORKOS_DB_NEON_URL",
    },
    "supabase": {
        "key": "supabase",
        "name": "Supabase 第二备用库",
        "short_name": "Supabase PostgreSQL",
        "provider": "Supabase PostgreSQL",
        "default_role": "standby",
        "quota_mb": 500,
        "locked": True,
        "url_env": "WORKOS_DB_SUPABASE_URL",
    },
}
NODE_KEYS = tuple(NODES)

DEFAULT_CONFIG: dict[str, Any] = {
    "active_primary": "q4",
    "auto_sync_enabled": True,
    "schedule_frequency": "daily",
    "schedule_time": "03:00",
    "timezone": SCHEDULE_TIMEZONE,
    "snapshot_enabled": False,
}


class ConfigError(ValueError):
    """Invalid configuration payload."""


def state_dir() -> Path:
    override = (
        os.environ.get("WORKOS_DB_CENTER_DIR")
        or os.environ.get("WORKOS_DB_CENTER_STATE_DIR")
    )
    return Path(override) if override else DEFAULT_STATE_DIR


def state_path() -> Path:
    return state_dir() / STATE_FILENAME


def _default_state() -> dict[str, Any]:
    return {
        "config": dict(DEFAULT_CONFIG),
        "connections": {key: None for key in NODE_KEYS},
        "history": [],
        "lock": None,
    }


def load_state() -> dict[str, Any]:
    path = state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raw = {}
    state = _default_state()
    if isinstance(raw, dict):
        config = raw.get("config")
        if isinstance(config, dict):
            for key in DEFAULT_CONFIG:
                if key in config:
                    state["config"][key] = config[key]
        connections = raw.get("connections")
        if isinstance(connections, dict):
            for key in NODE_KEYS:
                value = connections.get(key)
                state["connections"][key] = value if isinstance(value, str) and value.strip() else None
        history = raw.get("history")
        if isinstance(history, list):
            state["history"] = [item for item in history if isinstance(item, dict)][-MAX_HISTORY:]
        lock = raw.get("lock")
        if isinstance(lock, dict):
            state["lock"] = lock
    return state


def save_state(state: dict[str, Any]) -> None:
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = state_path()
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=".runtime.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def supabase_enabled() -> bool:
    return os.environ.get("WORKOS_DB_SUPABASE_ENABLED", "false").strip().lower() == "true"


def node_enabled(node_key: str) -> bool:
    if node_key not in NODES:
        return False
    if node_key == "supabase":
        return supabase_enabled()
    return True


def node_locked(node_key: str) -> bool:
    if node_key not in NODES:
        return True
    return NODES[node_key]["locked"] and not node_enabled(node_key)


def validate_time(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        raise ConfigError("schedule_time 必须为 HH:MM（24 小时制）")
    return value


def validate_config_patch(patch: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    if "active_primary" in patch:
        node = patch["active_primary"]
        if node not in NODES:
            raise ConfigError("未知的数据库节点")
        if node_locked(node):
            raise ConfigError("Supabase 节点已锁定，启用前禁止切换为主库")
        clean["active_primary"] = node
    if "auto_sync_enabled" in patch:
        if not isinstance(patch["auto_sync_enabled"], bool):
            raise ConfigError("auto_sync_enabled 必须为布尔值")
        clean["auto_sync_enabled"] = patch["auto_sync_enabled"]
    if "schedule_frequency" in patch:
        frequency = patch["schedule_frequency"]
        if frequency not in SCHEDULE_FREQUENCIES:
            raise ConfigError("schedule_frequency 目前仅支持 daily")
        clean["schedule_frequency"] = frequency
    if "schedule_time" in patch:
        clean["schedule_time"] = validate_time(patch["schedule_time"])
    if "snapshot_enabled" in patch:
        if not isinstance(patch["snapshot_enabled"], bool):
            raise ConfigError("snapshot_enabled 必须为布尔值")
        clean["snapshot_enabled"] = patch["snapshot_enabled"]
    clean["timezone"] = SCHEDULE_TIMEZONE
    return clean


def update_config(patch: dict[str, Any]) -> dict[str, Any]:
    clean = validate_config_patch(patch)
    state = load_state()
    state["config"].update(clean)
    state["config"]["timezone"] = SCHEDULE_TIMEZONE
    save_state(state)
    return state["config"]


def update_connections(connections: dict[str, str | None]) -> dict[str, Any]:
    """Persist node URLs (write-only). Returns masked public summaries."""
    state = load_state()
    for key, value in connections.items():
        if key not in NODES:
            raise ConfigError("未知的数据库节点")
        if value is None or not str(value).strip():
            state["connections"][key] = None
            continue
        url_text = str(value).strip()
        try:
            url = make_url(url_text)
        except Exception:
            raise ConfigError("数据库连接串格式无效") from None
        if url.get_backend_name() != "postgresql" or not url.host or not url.database:
            raise ConfigError("仅支持完整的 PostgreSQL 连接串")
        state["connections"][key] = url_text
    save_state(state)
    return {key: mask_connection(resolve_connection(key, state)) for key in NODE_KEYS}


def resolve_connection(node_key: str, state: dict[str, Any] | None = None) -> str | None:
    node = NODES.get(node_key)
    if not node:
        return None
    env_value = os.environ.get(node["url_env"])
    if env_value and env_value.strip():
        return env_value.strip()
    current = state if state is not None else load_state()
    stored = current.get("connections", {}).get(node_key)
    return stored.strip() if isinstance(stored, str) and stored.strip() else None


def mask_connection(url: str | None) -> dict[str, Any]:
    """Describe a connection without ever returning credentials."""
    if not url:
        return {"configured": False, "host": None, "port": None, "database": None, "display": None}
    try:
        parsed = make_url(url)
        host = parsed.host or ""
        port = parsed.port or 5432
        database = parsed.database or ""
        display = f"{host}:{port}/{database}"
        return {"configured": True, "host": host, "port": port, "database": database, "display": display}
    except Exception:
        return {"configured": True, "host": None, "port": None, "database": None, "display": "已配置（连接串格式待校验）"}


def schedule_timezone():
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(SCHEDULE_TIMEZONE)
    except Exception:
        return timezone(timedelta(hours=8), name=SCHEDULE_TIMEZONE)


def next_run_at(config: dict[str, Any], now: datetime | None = None) -> str | None:
    if not config.get("auto_sync_enabled"):
        return None
    if config.get("schedule_frequency") != "daily":
        return None
    try:
        hour, minute = (int(part) for part in str(config.get("schedule_time", "03:00")).split(":"))
    except (TypeError, ValueError):
        return None
    tz = schedule_timezone()
    current = (now or datetime.now(timezone.utc)).astimezone(tz)
    candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= current:
        candidate = candidate + timedelta(days=1)
    return candidate.isoformat()


def public_config(state: dict[str, Any] | None = None) -> dict[str, Any]:
    current = state if state is not None else load_state()
    config = dict(current["config"])
    config["timezone"] = SCHEDULE_TIMEZONE
    config["next_run_at"] = next_run_at(config)
    return config


def append_history(entry: dict[str, Any]) -> None:
    state = load_state()
    history = [item for item in state.get("history", []) if item.get("id") != entry.get("id")]
    history.append(entry)
    state["history"] = history[-MAX_HISTORY:]
    save_state(state)


def update_history(entry: dict[str, Any]) -> None:
    append_history(entry)


def recent_history(state: dict[str, Any] | None = None, limit: int = 20) -> list[dict[str, Any]]:
    current = state if state is not None else load_state()
    history = current.get("history", [])
    return list(reversed(history[-limit:]))


def last_sync(state: dict[str, Any] | None = None) -> dict[str, Any] | None:
    current = state if state is not None else load_state()
    for item in reversed(current.get("history", [])):
        if item.get("kind", "sync") == "sync":
            return item
    return None


def read_lock(state: dict[str, Any] | None = None) -> dict[str, Any] | None:
    current = state if state is not None else load_state()
    lock = current.get("lock")
    return lock if isinstance(lock, dict) else None


def write_lock(lock: dict[str, Any] | None) -> None:
    state = load_state()
    state["lock"] = lock
    save_state(state)
