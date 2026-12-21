"""CLI wrapper for LemonCloud formal ledger migration.

Usage:
  python scripts/migrate_lemon_ledger.py --mode preview --entity 1 --through auto
  python scripts/migrate_lemon_ledger.py --mode backup --entity 1 --backup-out backup.json
  python scripts/migrate_lemon_ledger.py --mode apply --entity 1 --through 2026-09 --actor jinfenghua --confirm "柠檬云原样迁移"
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.modules.tax_integration.lemon_ledger_migration import main

if __name__ == "__main__":
    raise SystemExit(main())
