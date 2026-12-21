"""Backfill verified Lemon business types. Defaults to a read-only preview."""
import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.deployment_targets import validate_live_runtime
from app.core.storage import get_storage_backend
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.historical_invoice_categories import (
    HistoricalInvoiceCategory, parse_snapshot, reconcile,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--account", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    data = Path(args.source).read_bytes()
    records = parse_snapshot(data, args.account)
    from datetime import date
    if any(not date(2022, 1, 1) <= r[2] < date(2026, 6, 1) for r in records):
        raise SystemExit("存在范围外发票，停止")
    settings = get_settings()
    validate_live_runtime(settings)
    with SessionLocal() as db:
        if not args.apply:
            db.execute(text("SET TRANSACTION READ ONLY"))
        entity = db.scalar(select(Entity).where(Entity.name == args.account, Entity.is_active))
        if not entity:
            raise SystemExit("主体不匹配")
        if args.apply:
            db.execute(select(func.pg_advisory_xact_lock(
                func.hashtextextended(f"invoice-categories:{entity.id}", 0))))
        ready, issues, duplicates = reconcile(db, entity.id, records)
        print(f"待写入 {len(ready)}，重复 {duplicates}，差异 {len(issues)}")
        if issues:
            raise SystemExit("存在差异，未写入")
        if not args.apply or not ready:
            return
        storage = get_storage_backend(settings)
        if storage.backend_name != "r2":
            raise SystemExit("需要生产 R2 归档")
        stored = storage.put_bytes(data, content_type="application/json")
        digest = hashlib.sha256(data).hexdigest()
        storage.get_bytes(stored.object_key, expected_sha256=digest)
        for invoice_id, category, voucher in ready:
            db.add(HistoricalInvoiceCategory(invoice_id=invoice_id, category=category,
                source_voucher=voucher, source_sha256=digest, source_object_key=stored.object_key,
                evidence_file_id=None, created_by=None))
        write_audit_log(db, actor_user_id=None, actor_username="system:lemon-history-import",
            action="historical.invoice_categories.import", resource_type="entity", resource_id=entity.id,
            after_snapshot={"inserted": len(ready), "duplicates": duplicates, "sha256": digest,
                            "object_key": stored.object_key, "source": "ningmengyun_acc"})
        db.commit()
        print(f"已保存 {len(ready)} 条历史业务类型，来源 SHA256 {digest}")


if __name__ == "__main__":
    main()
