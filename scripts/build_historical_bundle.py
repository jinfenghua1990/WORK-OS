"""Build a validated import bundle from the private historical review export."""
import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path


def build(root: Path, output: Path):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    vouchers = []
    for period in manifest["periods"]:
        raw = (root / period["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != period["sha256"]:
            raise ValueError("Review file hash mismatch")
        for row in json.loads(raw):
            date = datetime.strptime(row["date"], "%Y/%m/%d %H:%M:%S").date().isoformat()
            row.update(source_account=manifest["account"], period=period["period"], date=date,
                       voucher_word=str(row.get("voucher_word") or ""),
                       voucher_number=str(row.get("voucher_number") or ""))
            for line in row["lines"]:
                for field in ("subject_name", "memo", "currency"):
                    line[field] = str(line.get(field) or "")
            vouchers.append(row)
    output.write_text(json.dumps(vouchers, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Prepared {len(vouchers)} vouchers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("review", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.review, args.output)
