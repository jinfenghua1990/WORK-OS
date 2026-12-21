"""Export source-backed historical party proposals. Never writes to the database."""
import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.ledger.historical_auxiliary import auxiliary_rows, parse_auxiliary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--entity-id", type=int, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        entity = db.scalar(select(Entity).where(Entity.id == args.entity_id))
        if not entity:
            raise SystemExit("主体不存在")
        subjects, masters, digest = parse_auxiliary(args.snapshot.read_bytes(), entity.name)
        rows = auxiliary_rows(db, entity.id, subjects, masters)
        groups = {}
        for r in rows:
            key = (r["type_code"], r["source_id"])
            group = groups.setdefault(key, {**r, "references": []})
            group["references"].append(f'{r["period"]}/{r["voucher_no"]}/{r["line_no"]}')
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["辅助类别", "来源ID", "来源编码", "名称", "税号", "状态", "本地单位候选",
                             "往来账候选", "凭证分录", "快照SHA256"])
            for r in groups.values():
                writer.writerow([r["type_code"], r["source_id"], r["code"], r["name"], r["tax_id"],
                    r["party_status"], "/".join(map(str, r["party_candidates"])),
                    "/".join(map(str, r["subledger_candidates"])), "；".join(r["references"]), digest])
        print(f"辅助分录 {len(rows)} 条，来源单位 {len(groups)} 个")


if __name__ == "__main__":
    main()
