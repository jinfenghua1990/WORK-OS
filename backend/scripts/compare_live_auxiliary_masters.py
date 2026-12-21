"""Compare live ACC auxiliary masters to the archived source and local parties."""
import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.core.database import SessionLocal
from app.modules.ledger.historical_auxiliary import auxiliary_rows, parse_auxiliary


def main():
    p = argparse.ArgumentParser()
    for name in ("live", "archive", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--entity-id", type=int, required=True)
    a = p.parse_args()
    archive = json.loads(a.archive.read_text(encoding="utf-8"))
    subjects, old, _ = parse_auxiliary(a.archive.read_bytes(), archive["account"])
    live_doc = json.loads(a.live.read_text(encoding="utf-8"))
    live = {kind: {str(r["辅助核算ID"]): {"code": str(r["编码"]), "name": str(r["名称"]),
        "tax_id": str(r.get("统一社会信用代码") or "")} for r in records}
        for kind, records in live_doc["masters"].items()}
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        before = auxiliary_rows(db, a.entity_id, subjects, old)
        after = auxiliary_rows(db, a.entity_id, subjects, live)
        previous = {(r["voucher_id"], r["line_no"]): r for r in before}
        rows = []
        for row in after:
            prev = previous[(row["voucher_id"], row["line_no"])]
            state = ("实时未找到" if not row["resolved"] else "历史未找到" if not prev["resolved"] else
                     "来源资料一致" if (row["code"], row["name"], row["tax_id"]) ==
                     (prev["code"], prev["name"], prev["tax_id"]) else "来源资料有变化")
            rows.append({**row, "source_comparison": state})
        with a.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["期间", "凭证", "分录", "科目", "类别", "来源ID", "编码", "名称", "税号",
                             "来源对照", "本地状态", "单位候选", "往来账候选"])
            for r in rows:
                writer.writerow([r["period"], r["voucher_no"], r["line_no"], r["subject"], r["type_code"],
                    r["source_id"], r["code"], r["name"], r["tax_id"], r["source_comparison"],
                    r["party_status"], "/".join(map(str,r["party_candidates"])),
                    "/".join(map(str,r["subledger_candidates"]))])
        print(len(rows), dict(Counter(r["source_comparison"] for r in rows)),
              dict(Counter(r["party_status"] for r in rows)))


if __name__ == "__main__":
    main()
