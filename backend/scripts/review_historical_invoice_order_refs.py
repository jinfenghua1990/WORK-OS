"""Export explicit invoice/order references and local candidate IDs read-only."""
import argparse
import csv
import sys
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.core.database import SessionLocal
from app.modules.ledger.historical_invoice_categories import load_invoice_source_reference_review


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--entity-id", type=int, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        rows = load_invoice_source_reference_review(db, args.entity_id)
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["发票号码","方向","来源单号","候选ID","状态"])
            for r in rows:
                writer.writerow([r["number"],r["direction"],r["reference"],
                                 "/".join(map(str,r["candidate_ids"])),r["status"]])
        print(Counter(r["status"] for r in rows))


if __name__ == "__main__":
    main()
