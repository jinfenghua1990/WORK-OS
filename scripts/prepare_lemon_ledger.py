"""Prepare a review-only Work-OS historical voucher ledger from an ACC package.

This does not post journals, change periods, or write to a database. Signed
amounts and original source fields are preserved for red-voucher review.
"""
import argparse
import hashlib
import json
from pathlib import Path

from audit_lemon_finance import audit, read
from export_lemon_finance import write_json


def prepare(root, destination):
    checks = audit(root)
    blocking = {k: v for k, v in checks["issues"].items() if k != "nonstandard_line_amount"}
    if blocking:
        raise ValueError(f"源数据校验未通过：{blocking}")
    manifest = read(root / "manifest.json")
    subjects = read(root / "subjects.json")["数据列表"]
    destination.mkdir(parents=True, exist_ok=True)
    subject_hash = write_json(destination / "subjects.json", subjects)
    outputs = []
    for period in manifest["periods"]:
        source = read(root / f"vouchers-{period['period']}.json")
        vouchers = []
        for row in source["rows"]:
            lines = []
            for line in row.get("凭证分录") or []:
                lines.append({"subject_code": str(line.get("科目编码") or ""),
                              "subject_name": line.get("基础科目名称"),
                              "memo": line.get("摘要"), "currency": line.get("币别"),
                              "debit": str(line.get("借方金额") or 0),
                              "credit": str(line.get("贷方金额") or 0),
                              "source": line})
            vouchers.append({"source_key": f"lemon_acc:{manifest['account']}:{period['period']}:{row['凭证ID']}",
                             "date": row.get("日期"), "voucher_word": row.get("凭证字"),
                             "voucher_number": row.get("凭证号数字"), "lines": lines,
                             "source_header": {k: v for k, v in row.items() if k != "凭证分录"}})
        filename = f"ledger-{period['period']}.json"
        digest = write_json(destination / filename, vouchers)
        outputs.append({"period": period["period"], "file": filename, "count": len(vouchers), "sha256": digest})
    write_json(destination / "manifest.json", {"format": "work_os_historical_vouchers_v1", "source": "lemon_acc",
        "account": manifest["account"], "status": "review_only", "subjects_sha256": subject_hash,
        "source_manifest_sha256": hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest(),
        "checks": checks, "periods": outputs})
    return checks


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.source.resolve() == args.destination.resolve():
        parser.error("源目录与目标目录必须不同")
    print(json.dumps(prepare(args.source, args.destination), ensure_ascii=False, indent=2))
