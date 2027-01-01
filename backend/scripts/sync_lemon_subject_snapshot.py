"""Idempotent CLI to sync .local/lemon-subject-register.json into DB and/or backfill confirmed invoice subjects.

Usage:
  python scripts/sync_lemon_subject_snapshot.py --upsert-snapshot
  python scripts/sync_lemon_subject_snapshot.py --apply-subjects
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.modules.foundation.models import User
from app.modules.foundation.deps import CurrentUser
from app.modules.treasury import account_choices

BIZ_RE = re.compile(r"^(140[35]|1601|5001|5051|5301|540[12]|560[123]|5711)")
REGISTER = Path(__file__).resolve().parents[2] / ".local" / "lemon-subject-register.json"


def load_verified_register(path=None) -> tuple[dict, str]:
    path = path or REGISTER
    raw = path.read_bytes()
    sha_file = path.with_suffix(path.suffix + ".sha256")
    expected = sha_file.read_text(encoding="ascii").strip()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise RuntimeError(f"Checksum mismatch: {actual} != {expected}")
    return json.loads(raw), actual


def upsert_snapshot(db, *, path=None, expected_entity=None) -> dict:
    data, sha = load_verified_register(path)
    eid = int(data["entity_id"])
    acc_name = str(data["account"])
    if expected_entity is not None and eid != expected_entity:
        raise ValueError("台账主体与本次任务不匹配")
    if db.scalar(text("SELECT name FROM entities WHERE id=:eid"), {"eid": eid}) != acc_name:
        raise ValueError("台账主体名称不匹配")
    if data.get("posting_allowed") is not False or not datetime.fromisoformat(data["generated_at"]).tzinfo:
        raise ValueError("需要带生成时间的只读台账")
    if not isinstance(data.get("invoices"), list) or not isinstance(data.get("bank_transactions"), list):
        raise ValueError("台账缺少发票或银行流水")
    result = db.execute(
        text(
            """
            INSERT INTO historical_subject_snapshots (entity_id, account_name, payload, source_sha256, updated_at)
            VALUES (:eid, :acc, CAST(:payload AS jsonb), :sha, now())
            ON CONFLICT (entity_id) DO UPDATE SET
                account_name = EXCLUDED.account_name,
                payload = EXCLUDED.payload,
                source_sha256 = EXCLUDED.source_sha256,
                updated_at = now()
            WHERE historical_subject_snapshots.account_name = EXCLUDED.account_name
              AND COALESCE((historical_subject_snapshots.payload->>'generated_at')::timestamptz,
                           '-infinity'::timestamptz) <= (EXCLUDED.payload->>'generated_at')::timestamptz
              AND (jsonb_array_length(EXCLUDED.payload->'invoices') > 0 OR
                   COALESCE(jsonb_array_length(historical_subject_snapshots.payload->'invoices'), 0) = 0)
            RETURNING entity_id
            """
        ),
        {
            "eid": eid,
            "acc": acc_name,
            "payload": json.dumps(data, ensure_ascii=False),
            "sha": sha,
        },
    )
    if result.scalar_one_or_none() is None:
        raise ValueError("未覆盖共享台账，请检查主体、生成时间和发票数量")
    db.commit()
    return {"entity_id": eid, "account_name": acc_name, "invoices": len(data.get("invoices", [])), "sha256": sha}


def apply_confirmed_subjects(db) -> dict:
    data, _ = load_verified_register()
    owner = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.id)).first()
    if not owner:
        raise RuntimeError("No active user found for audit actor")
    actor = CurrentUser(
        id=owner.id,
        username=owner.username,
        display_name=owner.display_name,
        email=owner.email or "",
        roles=["owner"],
        ip_address="127.0.0.1",
    )

    acc_rows = db.execute(text("SELECT id, code, name, parent_code, category, is_active FROM accounts")).mappings().all()
    parent_codes = {a["parent_code"] for a in acc_rows if a["parent_code"]}
    acc_by_code = {a["code"]: dict(a, is_leaf=(a["code"] not in parent_codes)) for a in acc_rows}

    inv_rows = db.execute(
        text(
            "SELECT id, entity_id, invoice_no, direction, issue_date, total_amount, "
            "tax_status, journal_entry_id, accounting_account_id FROM invoices"
        )
    ).mappings().all()
    inv_by_id = {r["id"]: dict(r) for r in inv_rows}

    # Group invoice IDs by target account_id (Category A exact single + Category B exact non-inferred group)
    grouped_ids: dict[int, list[int]] = {}
    counts = {"A": 0, "B": 0, "skipped_already_set": 0}

    for r in data.get("invoices", []):
        inv = inv_by_id.get(r.get("local_id"))
        if not inv:
            continue
        if (inv["invoice_no"], inv["direction"]) != (r.get("number"), r.get("direction")):
            continue
        if inv["tax_status"] == "void" or inv["journal_entry_id"] is not None:
            continue
        if inv["accounting_account_id"] is not None:
            counts["skipped_already_set"] += 1
            continue
        lc = r.get("line_comparison") or {}
        if lc.get("cloud_only") or lc.get("local_only"):
            continue

        target_code = None
        cat_key = None
        subs = r.get("subjects") or []
        grp = r.get("group_match")
        if subs:
            biz = sorted({str(l.get("subject_code", "")).strip() for l in subs if BIZ_RE.match(str(l.get("subject_code", "")))})
            same_total = abs(Decimal(str(r.get("total", 0)).replace(",", "")) - Decimal(str(inv["total_amount"]))) < Decimal("0.01")
            if len(biz) == 1 and same_total:
                target_code = biz[0]
                cat_key = "A"
        elif grp and "推断" not in str(grp.get("status", "")):
            target_code = str(grp.get("subject_code") or "").strip()
            cat_key = "B"

        if not target_code or not cat_key:
            continue
        a = acc_by_code.get(target_code)
        if not a or not a["is_active"] or not a["is_leaf"]:
            continue
        if inv["direction"] == "output" and a["category"] != "revenue":
            continue
        if inv["direction"] == "input" and (a["category"] not in ("asset", "cost", "expense") or target_code.startswith(("1001", "1002"))):
            continue

        grouped_ids.setdefault(int(a["id"]), []).append(int(inv["id"]))
        counts[cat_key] += 1

    total_written = 0
    for acc_id, ids in sorted(grouped_ids.items()):
        # account_choices.save_choices accepts up to 500 ids per batch and writes invoices + audit_logs
        for i in range(0, len(ids), 200):
            batch = ids[i : i + 200]
            res = account_choices.save_choices(db, "invoice", batch, acc_id, actor)
            total_written += int(res["updated"])

    return {"total_written": total_written, **counts, "distinct_accounts": len(grouped_ids)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--upsert-snapshot", action="store_true")
    parser.add_argument("--apply-subjects", action="store_true")
    args = parser.parse_args()
    db = SessionLocal()
    try:
        if args.apply_subjects:
            print("APPLY_SUBJECTS:", json.dumps(apply_confirmed_subjects(db), ensure_ascii=False))
        if args.upsert_snapshot:
            print("UPSERT_SNAPSHOT:", json.dumps(upsert_snapshot(db), ensure_ascii=False))
    finally:
        db.close()


if __name__ == "__main__":
    main()
