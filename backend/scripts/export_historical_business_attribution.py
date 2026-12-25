"""Export source-backed business attribution candidates using a read-only transaction."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.ledger.historical_classification import business_attribution_review
from app.modules.ledger.historical_invoice_categories import coverage_rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--entity-id", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        if not db.get(Entity, args.entity_id):
            raise ValueError("主体不存在")
        vouchers = db.scalars(select(HistoricalVoucher).where(
            HistoricalVoucher.entity_id == args.entity_id,
            HistoricalVoucher.period_ym < "2026-06").order_by(
                HistoricalVoucher.period_ym.desc(), HistoricalVoucher.id.desc())).all()
        rows = business_attribution_review(vouchers, coverage_rows(db, args.entity_id))
        summary = dict(Counter(r["status"] for r in rows))
        output = {"entity_id":args.entity_id,"before_period":"2026-06","posting_allowed":False,
                  "summary":summary,"rows":rows}
        args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2), encoding="utf-8")
        print(json.dumps(summary,ensure_ascii=False))


if __name__ == "__main__":
    main()
