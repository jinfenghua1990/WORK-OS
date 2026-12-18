"""Check a LemonClaw migration package without writing to any database."""
import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)


def amount(value):
    return Decimal(str(value or 0))


def audit(root):
    manifest = read(root / "manifest.json")
    subjects = read(root / "subjects.json").get("数据列表", [])
    codes = {str(s.get("科目编码", "")) for s in subjects}
    issues = Counter()
    currencies = Counter()
    seen = set()
    vouchers = lines = 0
    if not manifest.get("complete"):
        issues["manifest_incomplete"] += 1
    for period in manifest["periods"]:
        path = root / f"vouchers-{period['period']}.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != period["sha256"]:
            issues["checksum_mismatch"] += 1
            continue
        data = read(path)
        if len(data["rows"]) != data["total"]:
            issues["incomplete_period"] += 1
        for voucher in data["rows"]:
            vouchers += 1
            raw_id = voucher.get("凭证ID")
            vid = (period["period"], str(raw_id or ""))
            if not raw_id or vid in seen:
                issues["missing_or_duplicate_voucher_id"] += 1
            seen.add(vid)
            debit = credit = Decimal(0)
            entries = voucher.get("凭证分录") or []
            if len(entries) < 2:
                issues["too_few_lines"] += 1
            for line in entries:
                lines += 1
                code = str(line.get("科目编码") or "")
                if code not in codes:
                    issues["unknown_subject"] += 1
                currencies[str(line.get("币别") or "unknown")] += 1
                try:
                    d, c = amount(line.get("借方金额")), amount(line.get("贷方金额"))
                    debit += d
                    credit += c
                    if d < 0 or c < 0 or (d and c) or not (d or c):
                        issues["nonstandard_line_amount"] += 1
                except InvalidOperation:
                    issues["invalid_amount"] += 1
            if debit != credit:
                issues["unbalanced_voucher"] += 1
    return {"periods": len(manifest["periods"]), "subjects": len(subjects), "vouchers": vouchers,
            "lines": lines, "currencies": dict(currencies), "issues": dict(issues)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.package), ensure_ascii=False, indent=2))
