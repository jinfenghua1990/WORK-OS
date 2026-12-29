"""CLI for safe backfill of missing ACC invoice line dimensions (default dry-run)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.storage import get_storage_backend
from app.modules.tax_integration.cloud_invoice_line_backfill import run_backfill


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill spec/unit/quantity/unit_price for ningmengyun_acc invoice lines")
    parser.add_argument("--apply", action="store_true", help="Write changes (default: dry-run, read-only)")
    parser.add_argument("--entity-id", type=int, default=None)
    parser.add_argument("--direction", choices=("input", "output"), default=None)
    parser.add_argument("--invoice-no", default=None, help="Limit to one invoice number")
    parser.add_argument("--source-snapshot", type=Path, default=None, help="Optional local Lemon source snapshot JSON")
    parser.add_argument("--fetch-acc", action="store_true", help="Read missing periods from LemonCloud ACC (read-only)")
    parser.add_argument("--skip-db-snapshots", action="store_true", help="Do not load stored cloud snapshots from R2")
    parser.add_argument("--focus-invoice-no", default="26312000008460134986")
    parser.add_argument("--max-skip-examples", type=int, default=30)
    parser.add_argument("--json-output", type=Path, default=None)
    args = parser.parse_args()

    settings = get_settings()
    storage = get_storage_backend(settings)
    db = SessionLocal()
    try:
        if not args.apply:
            db.execute(text("SET TRANSACTION READ ONLY"))
        summary = run_backfill(
            db,
            storage,
            apply=args.apply,
            entity_id=args.entity_id,
            direction=args.direction,
            invoice_no=args.invoice_no,
            source_snapshot=args.source_snapshot,
            fetch_acc=args.fetch_acc,
            skip_db_snapshots=args.skip_db_snapshots,
            focus_invoice_no=args.focus_invoice_no,
            max_skip_examples=args.max_skip_examples,
        )
        rendered = json.dumps(summary, ensure_ascii=False, indent=2)
        if args.json_output:
            args.json_output.write_text(rendered, encoding="utf-8")
        print(rendered)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
