"""Anti-split-brain marker logic for database sync and primary promotion.

Each database keeps a single lightweight row in ``db_center_sync_marker``.
The marker records which node wrote it, whether it is primary, and a monotonic
``generation`` that is bumped on every successful sync and on every promotion.

Rules:
* A standby (target) that is marked primary can never be overwritten by a
  stale source (prevents a demoted Q4 from clobbering a promoted Neon).
* A target whose generation is newer than the source is never overwritten.
* Only a node marked primary (or a brand-new unmarked source) may push data.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

MARKER_TABLE = "db_center_sync_marker"

MARKER_DDL = f"""
CREATE TABLE IF NOT EXISTS {MARKER_TABLE} (
    node_key VARCHAR(32) PRIMARY KEY,
    role VARCHAR(16) NOT NULL,
    generation BIGINT NOT NULL DEFAULT 0,
    last_sync_id VARCHAR(64),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


class SyncBlocked(RuntimeError):
    """Raised when a sync or promotion would violate the split-brain guard."""

    def __init__(self, message: str, code: str = "SYNC_BLOCKED") -> None:
        super().__init__(message)
        self.code = code


def ensure_marker_table(conn) -> None:
    conn.execute(text(MARKER_DDL))


def read_marker(conn, node_key: str) -> dict[str, Any] | None:
    try:
        row = conn.execute(
            text(
                f"SELECT node_key, role, generation, last_sync_id, updated_at "
                f"FROM {MARKER_TABLE} WHERE node_key = :node"
            ),
            {"node": node_key},
        ).mappings().first()
    except Exception:
        return None
    if not row:
        return None
    updated = row.get("updated_at")
    return {
        "node_key": row["node_key"],
        "role": row["role"],
        "generation": int(row["generation"] or 0),
        "last_sync_id": row.get("last_sync_id"),
        "updated_at": updated.isoformat() if hasattr(updated, "isoformat") else updated,
    }


def write_marker(conn, node_key: str, role: str, generation: int, last_sync_id: str | None = None) -> None:
    conn.execute(text(MARKER_DDL))
    conn.execute(
        text(
            f"""
            INSERT INTO {MARKER_TABLE} (node_key, role, generation, last_sync_id, updated_at)
            VALUES (:node, :role, :generation, :sync_id, now())
            ON CONFLICT (node_key) DO UPDATE SET
                role = EXCLUDED.role,
                generation = EXCLUDED.generation,
                last_sync_id = EXCLUDED.last_sync_id,
                updated_at = now()
            """
        ),
        {"node": node_key, "role": role, "generation": int(generation), "sync_id": last_sync_id},
    )
    # A restore copies the source marker row into the target; drop any row that
    # belongs to another node so this database keeps only its own marker.
    conn.execute(text(f"DELETE FROM {MARKER_TABLE} WHERE node_key <> :node"), {"node": node_key})


def evaluate_sync_guard(
    source_node: str,
    target_node: str,
    source_marker: dict[str, Any] | None,
    target_marker: dict[str, Any] | None,
) -> dict[str, Any]:
    """Return generation plan or raise SyncBlocked before any destructive step."""
    if source_node == target_node:
        raise SyncBlocked("源节点与目标节点不能相同", "SAME_NODE")
    source_gen = int(source_marker.get("generation", 0)) if source_marker else 0
    target_gen = int(target_marker.get("generation", 0)) if target_marker else 0

    if target_marker:
        if target_marker.get("role") == "primary":
            raise SyncBlocked(
                f"目标节点 {target_node} 已标记为主库，禁止被 {source_node} 覆盖（防止脑裂）",
                "TARGET_IS_PRIMARY",
            )
        if target_gen > source_gen:
            raise SyncBlocked(
                f"目标节点 {target_node} 的代次 {target_gen} 新于源节点 {source_node} 的代次 {source_gen}，禁止覆盖",
                "TARGET_NEWER",
            )
        if source_marker is None:
            raise SyncBlocked(
                f"目标节点 {target_node} 已有同步标记而源节点 {source_node} 无标记，禁止覆盖",
                "SOURCE_UNTRACKED",
            )
    if source_marker and source_marker.get("role") != "primary":
        raise SyncBlocked(
            f"源节点 {source_node} 当前标记为 {source_marker.get('role')}，只有主库可以推送同步",
            "SOURCE_NOT_PRIMARY",
        )
    new_generation = max(source_gen, target_gen) + 1
    return {"source_generation": source_gen, "target_generation": target_gen, "new_generation": new_generation}


def post_sync_markers(
    source_node: str, target_node: str, guard_plan: dict[str, Any], sync_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    generation = int(guard_plan["new_generation"])
    source = {"node_key": source_node, "role": "primary", "generation": generation, "last_sync_id": sync_id}
    target = {"node_key": target_node, "role": "standby", "generation": generation, "last_sync_id": sync_id}
    return source, target


def promotion_markers(
    promoted_node: str,
    demoted_node: str,
    promoted_marker: dict[str, Any] | None,
    demoted_marker: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Markers after switching the primary to ``promoted_node``."""
    generation = max(
        int(promoted_marker.get("generation", 0)) if promoted_marker else 0,
        int(demoted_marker.get("generation", 0)) if demoted_marker else 0,
    ) + 1
    promoted = {"node_key": promoted_node, "role": "primary", "generation": generation}
    demoted = {"node_key": demoted_node, "role": "standby", "generation": generation}
    return promoted, demoted


def marker_age_seconds(marker: dict[str, Any] | None, now: datetime | None = None) -> float | None:
    if not marker or not marker.get("updated_at"):
        return None
    try:
        updated = datetime.fromisoformat(str(marker["updated_at"]))
    except ValueError:
        return None
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return max(0.0, ((now or datetime.now(timezone.utc)) - updated).total_seconds())
