"""Export monthly asset and payroll movement reconciliation without database writes."""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.ledger.historical_trial import HistoricalTrialBalance
from app.modules.ledger.historical_classification import asset_payroll_reconciliation


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--entity-id", required=True, type=int)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        periods = db.scalars(select(HistoricalTrialBalance).where(
            HistoricalTrialBalance.entity_id == args.entity_id, HistoricalTrialBalance.period_ym < "2026-06")).all()
        vouchers = db.scalars(select(HistoricalVoucher).where(
            HistoricalVoucher.entity_id == args.entity_id, HistoricalVoucher.period_ym < "2026-06")).all()
        rows = asset_payroll_reconciliation(periods, vouchers)
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["期间","类别","科目编码","科目名称","状态","余额表借方","余额表贷方",
                "凭证借方","凭证贷方","借方差额","贷方差额","余额差额","凭证分录"])
            for r in rows:
                writer.writerow([r["period"],r["category"],r["code"],r["name"],r["status"],
                    r["本期发生-借方"],r["本期发生-贷方"],r["voucher_debit"],r["voucher_credit"],
                    r["debit_difference"],r["credit_difference"],r["balance_difference"],
                    "；".join(str(x["voucher_no"])+"/"+str(x["line_no"]) for x in r["references"])])
        print(Counter((r["category"],r["status"]) for r in rows))


if __name__ == "__main__":
    main()
