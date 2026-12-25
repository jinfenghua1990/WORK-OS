"""Export diagnostic monthly VAT comparisons without posting or modifying records."""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.ledger.historical_classification import tax_invoice_comparison
from app.modules.treasury.models import Invoice


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--entity-id", type=int, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == args.entity_id,
            HistoricalVoucher.period_ym < "2026-06")).all()
        invoices = db.scalars(select(Invoice).where(Invoice.entity_id == args.entity_id,
            Invoice.period_ym < "2026-06", Invoice.currency_code == "CNY")).all()
        rows = tax_invoice_comparison(vouchers, invoices)
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["期间","方向","发票张数","红字张数","发票税额","凭证税额","差额","状态","发票状态","凭证分录"])
            for r in rows:
                writer.writerow([r["period"],r["direction"],r["invoice_count"],r["red_count"],r["invoice_tax"],
                    r["booked_tax"],r["difference"],r["status"],str(r["tax_statuses"]),"；".join(r["voucher_refs"])])
        print(Counter(r["status"] for r in rows))


if __name__ == "__main__":
    main()
