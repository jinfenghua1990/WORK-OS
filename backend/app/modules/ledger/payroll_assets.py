from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.ledger.service import REPORTABLE_JOURNAL_STATUSES

ZERO = Decimal("0.00")


def _dec(val: Any) -> Decimal:
    return Decimal(str(val or 0)).quantize(Decimal("0.01"))


def _fmt(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01')):.2f}"


def _open_periods(db: Session, entity_id: int) -> list[str]:
    return [
        str(r[0])
        for r in db.execute(
            text(
                """
                SELECT period_ym
                FROM accounting_periods
                WHERE entity_id = :eid AND status = 'open'
                ORDER BY period_ym ASC
                """
            ),
            {"eid": entity_id},
        ).fetchall()
    ]


def get_payroll_overview(db: Session, entity_id: int = 1) -> dict[str, Any]:
    """Build live payroll & social-security ledger overview from posted/draft journal entries."""
    rows = db.execute(
        text(
            """
            SELECT je.id AS entry_id,
                   je.period_ym,
                   je.entry_date,
                   je.entry_no,
                   je.status,
                   je.entry_type,
                   je.reverses_entry_id,
                   je.description,
                   a.code,
                   a.name AS account_name,
                   jl.base_debit,
                   jl.base_credit,
                   jl.memo
            FROM journal_entries je
            JOIN journal_lines jl ON jl.entry_id = je.id
            JOIN accounts a ON a.id = jl.account_id
            WHERE je.entity_id = :eid
              AND je.status IN ('posted', 'reversed', 'draft')
              AND (
                a.code IN ('5602001', '5602020', '2211001', '2211002', '2211003', '1221005')
                OR je.description LIKE '%工资%'
                OR je.description LIKE '%社保%'
              )
            ORDER BY je.period_ym DESC, je.entry_date DESC, je.id DESC, jl.line_no ASC
            """
        ),
        {"eid": entity_id},
    ).mappings().all()

    monthly: dict[str, dict[str, Decimal | int]] = defaultdict(
        lambda: {
            "salary_accrued": ZERO,
            "salary_paid": ZERO,
            "social_unit_accrued": ZERO,
            "social_paid_total": ZERO,
            "social_personal_deducted": ZERO,
            "union_fee_accrued": ZERO,
            "voucher_count": 0,
        }
    )
    seen_voucher_in_month: set[tuple[str, int]] = set()
    vouchers: dict[int, dict[str, Any]] = {}

    bal_2211001 = ZERO
    bal_2211002 = ZERO
    bal_1221005 = ZERO

    for r in rows:
        p = str(r["period_ym"])
        eid = int(r["entry_id"])
        code = str(r["code"])
        d = _dec(r["base_debit"])
        c = _dec(r["base_credit"])
        status = str(r["status"])

        if (p, eid) not in seen_voucher_in_month:
            seen_voucher_in_month.add((p, eid))
            monthly[p]["voucher_count"] = int(monthly[p]["voucher_count"]) + 1

        desc = str(r["description"] or "")
        is_reversal = str(r.get("entry_type") or "") == "reversal" or r.get("reverses_entry_id") is not None

        if code == "5602001":
            if "结转损益" not in desc:
                monthly[p]["salary_accrued"] = _dec(monthly[p]["salary_accrued"]) + (d - c)
        elif code == "5602020":
            if "结转损益" not in desc:
                monthly[p]["social_unit_accrued"] = _dec(monthly[p]["social_unit_accrued"]) + (d - c)
        elif code == "2211001":
            if status != "reversed" and not is_reversal:
                monthly[p]["salary_paid"] = _dec(monthly[p]["salary_paid"]) + d
            if status in REPORTABLE_JOURNAL_STATUSES:
                bal_2211001 += c - d
        elif code == "2211002":
            if status != "reversed" and not is_reversal:
                monthly[p]["social_paid_total"] = _dec(monthly[p]["social_paid_total"]) + d
            if status in REPORTABLE_JOURNAL_STATUSES:
                bal_2211002 += c - d
        elif code == "2211003":
            monthly[p]["union_fee_accrued"] = _dec(monthly[p]["union_fee_accrued"]) + c - d
        elif code == "1221005":
            if status != "reversed" and not is_reversal:
                monthly[p]["social_personal_deducted"] = _dec(monthly[p]["social_personal_deducted"]) + c
                monthly[p]["social_paid_total"] = _dec(monthly[p]["social_paid_total"]) + d
            if status in REPORTABLE_JOURNAL_STATUSES:
                bal_1221005 += d - c

        v = vouchers.setdefault(
            eid,
            {
                "entry_id": eid,
                "period_ym": p,
                "entry_date": str(r["entry_date"]),
                "entry_no": str(r["entry_no"]),
                "status": status,
                "description": str(r["description"] or ""),
                "lines": [],
            },
        )
        v["lines"].append(
            {
                "code": code,
                "account_name": str(r["account_name"]),
                "debit": _fmt(d),
                "credit": _fmt(c),
                "memo": str(r["memo"] or ""),
            }
        )

    monthly_rows = []
    for p in sorted(monthly.keys(), reverse=True):
        m = monthly[p]
        sal_acc = _dec(m["salary_accrued"])
        soc_unit = _dec(m["social_unit_accrued"])
        soc_pers = _dec(m["social_personal_deducted"])
        net_est = sal_acc - soc_pers if sal_acc > ZERO else ZERO
        monthly_rows.append(
            {
                "period_ym": p,
                "salary_accrued": _fmt(sal_acc),
                "salary_paid": _fmt(_dec(m["salary_paid"])),
                "social_unit_accrued": _fmt(soc_unit),
                "social_personal_deducted": _fmt(soc_pers),
                "social_paid_total": _fmt(_dec(m["social_paid_total"])),
                "union_fee_accrued": _fmt(_dec(m["union_fee_accrued"])),
                "net_salary_est": _fmt(net_est),
                "total_company_cost": _fmt(sal_acc + soc_unit),
                "voucher_count": int(m["voucher_count"]),
            }
        )

    open_periods = _open_periods(db, entity_id)
    accrued_periods = {r["period_ym"] for r in monthly_rows if _dec(r["salary_accrued"]) > ZERO}
    missing_open_periods = [p for p in open_periods if p not in accrued_periods]
    latest = monthly_rows[0] if monthly_rows else None

    return {
        "entity_id": entity_id,
        "summary": {
            "latest_period": latest["period_ym"] if latest else None,
            "latest_salary_accrued": latest["salary_accrued"] if latest else "0.00",
            "latest_social_unit": latest["social_unit_accrued"] if latest else "0.00",
            "latest_social_personal": latest["social_personal_deducted"] if latest else "0.00",
            "latest_net_salary": latest["net_salary_est"] if latest else "0.00",
            "balance_2211001": _fmt(bal_2211001),
            "balance_2211002": _fmt(bal_2211002),
            "balance_1221005": _fmt(bal_1221005),
            "missing_open_periods": missing_open_periods,
            "total_months": len(monthly_rows),
        },
        "monthly": monthly_rows,
        "vouchers": list(vouchers.values())[:60],
    }


def _asset_history(db: Session, entity_id: int):
    balance = db.execute(text("""
        SELECT period_ym, rows FROM historical_trial_balances
        WHERE entity_id=:eid ORDER BY period_ym DESC LIMIT 1
    """), {"eid": entity_id}).mappings().first()
    if not balance:
        return None
    accounts = {str(r["科目编码"]): r for r in balance["rows"]}
    if not {"1601", "1602"} <= accounts.keys():
        return None

    def closing(code):
        row = accounts[code]
        return _dec(str(row["期末余额-借方"]).replace(",", "")) - _dec(
            str(row["期末余额-贷方"]).replace(",", ""))

    cost, depreciation = closing("1601"), -closing("1602")
    lines = db.execute(text("""
        SELECT h.id, h.period_ym, h.voucher_no, l.n,
               l.item->>'subject_code' AS code, l.item->>'memo' AS memo,
               l.item->>'debit' AS debit, l.item->>'credit' AS credit
        FROM historical_vouchers h
        CROSS JOIN LATERAL jsonb_array_elements(h.lines) WITH ORDINALITY AS l(item,n)
        WHERE h.entity_id=:eid AND h.period_ym<=:period
          AND h.source_key LIKE 'lemon_acc:%'
          AND l.item->>'subject_code' ~ '^160[12]'
        ORDER BY h.voucher_date DESC, h.id DESC, l.n
    """), {"eid": entity_id, "period": balance["period_ym"]}).mappings()
    return {"period": balance["period_ym"], "cost": _fmt(cost),
            "depreciation": _fmt(depreciation), "net": _fmt(cost - depreciation),
            "lines": [dict(row) for row in lines]}


def get_fixed_assets_overview(db: Session, entity_id: int = 1) -> dict[str, Any]:
    """Ledger-based asset movements. Drafts never enter balances or depreciation totals."""
    from datetime import date

    rows = db.execute(text("""
        SELECT je.id AS entry_id, je.period_ym, je.entry_date, je.entry_no,
               je.status, je.description, a.code, a.name AS account_name,
               jl.base_debit, jl.base_credit, jl.memo, jl.line_no
        FROM journal_entries je
        JOIN journal_lines jl ON jl.entry_id = je.id
        JOIN accounts a ON a.id = jl.account_id
        WHERE je.entity_id = :eid
          AND je.status IN ('posted', 'reversed')
          AND (a.code LIKE '1601%' OR a.code LIKE '1602%')
        ORDER BY je.period_ym DESC, je.entry_date DESC, je.id DESC, jl.line_no
    """), {"eid": entity_id}).mappings().all()

    original_cost = accum_depr = ZERO
    acquisitions = []
    monthly = defaultdict(lambda: {"depr_charge": ZERO, "asset_addition": ZERO})
    entries = {}
    for r in rows:
        period, code = str(r["period_ym"]), str(r["code"])
        d, c = _dec(r["base_debit"]), _dec(r["base_credit"])
        eid = int(r["entry_id"])
        entries.setdefault(eid, {"entry_id": eid, "period_ym": period,
            "entry_no": str(r["entry_no"]), "status": str(r["status"]),
            "entry_date": str(r["entry_date"]), "description": str(r["description"] or "")})
        if code.startswith("1601"):
            original_cost += d - c
            monthly[period]["asset_addition"] += d - c
            if d > ZERO:
                acquisitions.append({"entry_id": eid, "period_ym": period,
                    "entry_date": str(r["entry_date"]), "entry_no": str(r["entry_no"]),
                    "status": str(r["status"]), "account_code": code,
                    "account_name": str(r["account_name"]), "amount": _fmt(d),
                    "description": str(r["memo"] or r["description"] or "")})
        else:
            accum_depr += c - d
            monthly[period]["depr_charge"] += c - d

    periods = [{"period_ym": p, "asset_addition": _fmt(v["asset_addition"]),
                "depr_charge": _fmt(v["depr_charge"])}
               for p, v in sorted(monthly.items(), reverse=True)]
    latest = next((r for r in periods if _dec(r["depr_charge"]) > ZERO), None)
    depr_periods = {r["period_ym"] for r in periods if _dec(r["depr_charge"]) != ZERO}
    current = date.today().strftime("%Y-%m")
    review = [p for p in _open_periods(db, entity_id)
              if p <= current and p not in depr_periods and original_cost > ZERO]
    return {
        "entity_id": entity_id,
        "history": _asset_history(db, entity_id),
        "summary": {"original_cost_1601": _fmt(original_cost),
            "accum_depreciation_1602": _fmt(accum_depr),
            "net_book_value": _fmt(original_cost - accum_depr),
            "latest_depr_period": latest["period_ym"] if latest else None,
            "latest_monthly_depr": latest["depr_charge"] if latest else "0.00",
            "acquisition_count": len(acquisitions), "missing_open_periods": review},
        "acquisitions": acquisitions, "monthly": periods, "vouchers": list(entries.values())
    }
