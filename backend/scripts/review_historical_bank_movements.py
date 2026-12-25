"""Export bidirectional historical bank matching evidence, with no database writes."""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.core.database import SessionLocal
from app.modules.ledger.historical_classification import load_bank_movement_review


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--entity-id", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        rows = load_bank_movement_review(db, args.entity_id)
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["期间", "凭证", "分录行", "科目", "摘要", "借方", "贷方", "核对状态",
                             "候选流水ID", "流水日期", "流水摘要", "对方", "流水状态"])
            for r in rows:
                for tx in r["transactions"] or [{}]:
                    writer.writerow([r["period"], r["voucher_no"], r["line_no"], r["account_code"],
                        r["memo"], r["debit"], r["credit"], r["status"], tx.get("id"),
                        tx.get("date"), tx.get("summary"), tx.get("counterparty"), tx.get("claim_status")])
        print(len(rows), dict(Counter(r["status"] for r in rows)))


if __name__ == "__main__":
    main()
