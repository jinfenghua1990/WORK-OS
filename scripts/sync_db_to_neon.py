#!/usr/bin/env python3
"""Standalone database sync entry point for Q4 cron/systemd and CLI use.

Examples:
    python scripts/sync_db_to_neon.py --trigger schedule
    python scripts/sync_db_to_neon.py --direction auto --json
    python scripts/sync_db_to_neon.py --status
    python scripts/sync_db_to_neon.py --check-consistency

Connection URLs come from environment variables (WORKOS_DB_Q4_URL,
WORKOS_DB_NEON_URL, WORKOS_DB_SUPABASE_URL) or the runtime JSON file under
``.local/db-center/runtime.json`` (or WORKOS_DB_CENTER_DIR). Passwords are
never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# Works from a repo checkout (/repo/scripts/...), /app/scripts/...,
# /app/backend/scripts/..., or when invoked from /app or /app/backend.
_BACKEND_CANDIDATES = [
    REPO_ROOT / "backend",
    REPO_ROOT,
    Path(__file__).resolve().parents[2] / "backend" if len(Path(__file__).resolve().parents) > 2 else None,
    Path.cwd() / "backend",
    Path.cwd(),
    Path("/app/backend"),
    Path("/app"),
]
for _candidate in _BACKEND_CANDIDATES:
    if _candidate is None:
        continue
    if (_candidate / "app" / "modules" / "database_center").is_dir():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break
else:
    if str(REPO_ROOT / "backend") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "backend"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WORK-OS database sync (Q4 <-> Neon)")
    parser.add_argument("--direction", default="auto", help="auto | q4_to_neon | neon_to_q4")
    parser.add_argument("--trigger", default="schedule", choices=["schedule", "manual"])
    parser.add_argument("--status", action="store_true", help="Print database center status as JSON")
    parser.add_argument("--check-consistency", action="store_true", help="Run live consistency check")
    parser.add_argument("--json", action="store_true", help="Print the job/result as JSON")
    parser.add_argument("--config-dir", default=None, help="Override runtime state directory")
    parser.add_argument("--force", action="store_true", help="Run even when auto sync is disabled")
    args = parser.parse_args(argv)

    if args.config_dir:
        os.environ["WORKOS_DB_CENTER_DIR"] = args.config_dir

    from app.modules.database_center import config_store, sync_service
    from app.modules.database_center.markers import SyncBlocked

    if args.status:
        print(json.dumps(sync_service.status_overview(), ensure_ascii=False, indent=2))
        return 0
    if args.check_consistency:
        print(json.dumps(sync_service.run_consistency_check(), ensure_ascii=False, indent=2))
        return 0

    state = config_store.load_state()
    if args.trigger == "schedule" and not args.force and not state["config"].get("auto_sync_enabled"):
        message = "自动同步已关闭（auto_sync_enabled=false），跳过本次计划同步"
        print(json.dumps({"status": "skipped", "message": message}, ensure_ascii=False) if args.json else message)
        return 0

    try:
        source_node, target_node = sync_service.resolve_direction(args.direction, state)
        sync_service.validate_sync_request(source_node, target_node, state)
    except SyncBlocked as exc:
        message = f"同步被拒绝: {exc}"
        print(json.dumps({"status": "blocked", "code": exc.code, "message": message}, ensure_ascii=False)
              if args.json else message, file=sys.stderr)
        return 2

    entry = sync_service.execute_sync(
        source_node,
        target_node,
        trigger=args.trigger,
        actor=os.environ.get("WORKOS_DB_SYNC_ACTOR", "cli"),
    )
    if args.json:
        print(json.dumps(entry, ensure_ascii=False, indent=2))
    else:
        print(f"[{entry['status']}] {entry['source']} -> {entry['target']} "
              f"({entry.get('duration_ms')} ms): {entry.get('message')}")
        for line in entry.get("logs", []):
            print("  " + line)
    return 0 if entry["status"] in ("succeeded", "warning") else 1


if __name__ == "__main__":
    raise SystemExit(main())
