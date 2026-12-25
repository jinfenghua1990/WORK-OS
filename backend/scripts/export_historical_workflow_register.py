"""Export a reproducible historical workflow register without writing to the database."""
import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.core.database import SessionLocal
from app.modules.ledger.historical_workflow import load_plan


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--entity-id", type=int, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        rows, stored, installed, plan = load_plan(db, args.entity_id)
        if plan["conflicts"] or len({(r["voucher_id"],r["line_no"]) for r in rows}) != len(rows):
            raise ValueError("历史分类来源存在冲突")
        payload = {"entity_id":args.entity_id, "before_period":"2026-06", "digest":plan["digest"],
            "posting_allowed":False, "categories":dict(Counter(r["category"] for r in rows)), "rows":rows}
        data = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        args.output.write_bytes(data)
        print(len(rows), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
