"""Export historical invoice classification proposals without writing to the database."""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.core.database import SessionLocal
from app.modules.ledger.historical_invoice_categories import build_invoice_reconstruction_proposals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--entity-id", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        rows = build_invoice_reconstruction_proposals(db, args.entity_id)
        if len({r["invoice_id"] for r in rows}) != len(rows):
            raise ValueError("发票ID重复")
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["发票号码", "日期", "方向", "价税合计", "历史类型", "业务", "分配状态",
                             "细分状态", "凭证科目", "建议类型", "目标候选", "采购关联", "核查状态", "下一步"])
            for r in rows:
                writer.writerow([r["number"], r["date"], r["direction"], r["total"], r["category"],
                    "、".join(r["businesses"]), r["allocation"], r.get("classification"),
                    "；".join(s["code"] + " " + s["name"] for s in r["voucher_subjects"]) if "voucher_subjects" in r else "",
                    r["target_kind"], "；".join(t["name"] for t in r["target_candidates"]),
                    "；".join(str(l["purchase_source_id"]) for l in r["coffee_links"]),
                    r["proposal_status"], r["suggested_action"]])
        print("发票", len(rows), dict(Counter(r["proposal_status"] for r in rows)))


if __name__ == "__main__":
    main()
