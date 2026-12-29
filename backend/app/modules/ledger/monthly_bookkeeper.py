"""Rule-based monthly auto-bookkeeping engine (《小企业会计准则》).

Generates balanced, idempotent draft journal entries purely from WORK-OS business
documents (invoices, invoice_lines, bank_transactions) plus recurring monthly
templates carried forward strictly from *prior* periods (< target period_ym).
Preserves dual dimensions (`account_id` + `business_line_id` / `project_id`) on
every `journal_lines` row and backfills `journal_entry_id` onto linked invoices
and bank transactions.
NEVER reads target-period LemonCloud historical_vouchers during generation.
"""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.account_codes import (
    COST_MAIN,
    EXPENSE_ADMIN,
    EXPENSE_FINANCE,
    EXPENSE_SALES,
    REVENUE_MAIN,
    REVENUE_OTHER,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return ZERO
    try:
        return Decimal(str(val)).quantize(CENT)
    except (InvalidOperation, ValueError):
        return ZERO


def _fmt(val: Decimal) -> str:
    return f"{val.quantize(CENT):.2f}"


def _period_bounds(period_ym: str) -> tuple[date, date]:
    try:
        y_s, m_s = period_ym.strip().split("-")
        y, m = int(y_s), int(m_s)
        if not (1900 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except ValueError as exc:
        raise AppError("INVALID_PERIOD", "期间格式须为 YYYY-MM", status_code=422) from exc
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _load_business_line_names(db: Session) -> dict[int, str]:
    rows = db.execute(text("SELECT id, name FROM business_lines")).fetchall()
    return {int(r[0]): str(r[1]) for r in rows}


_INVOICE_ACCOUNT_COLUMN_CACHE: set[str] = set()


def _invoice_account_cache_key(db: Session) -> str:
    bind = db.get_bind()
    if bind is None:
        return ""
    url = getattr(bind, "url", None) or getattr(getattr(bind, "engine", None), "url", None)
    if url is None:
        return ""
    return f"{url.drivername}://{url.host}:{url.port}/{url.database}"


def has_invoice_account_column(db: Session) -> bool:
    """Runtime guard: check whether additive migration 0057 column exists on invoices."""
    cache_key = _invoice_account_cache_key(db)
    if cache_key and cache_key in _INVOICE_ACCOUNT_COLUMN_CACHE:
        return True
    val = db.execute(
        text(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'invoices'
              AND column_name = 'accounting_account_id'
            LIMIT 1
            """
        )
    ).scalar()
    found = bool(val)
    if found and cache_key:
        _INVOICE_ACCOUNT_COLUMN_CACHE.add(cache_key)
    return found


_PREVIEW_OVERVIEW_TAIL = """
    ,
    sales AS (
        SELECT COUNT(*) AS cnt,
               COALESCE(SUM(s.total_sales_amount), 0) AS amt,
               SUM(CASE WHEN trim(COALESCE(s.order_status, '')) IN ('', '待核对') THEN 1 ELSE 0 END) AS unchecked_cnt
        FROM sales_order_ledger s, period_ctx p
        WHERE s.entity_id = :entity_id AND s.order_date >= p.start_date AND s.order_date <= p.end_date
    ),
    receipt AS (
        SELECT COUNT(DISTINCT gr.id) AS draft_cnt,
               COALESCE(SUM(grl.line_cost_total), 0) AS draft_cost
        FROM goods_receipts gr
        LEFT JOIN goods_receipt_lines grl ON grl.receipt_id = gr.id
        CROSS JOIN period_ctx p
        WHERE gr.entity_id = :entity_id AND gr.period_ym = p.period_ym AND gr.status = 'draft'
    ),
    sources AS (
        SELECT count(*) FILTER (WHERE i.direction = 'input') AS purchases,
               count(*) FILTER (WHERE i.direction = 'output') AS sales,
               (SELECT count(*) FROM bank_transactions bt, period_ctx p2
                 WHERE bt.entity_id = :entity_id
                   AND bt.tx_date BETWEEN p2.start_date AND p2.end_date) AS bank
        FROM invoices i, period_ctx p
        WHERE i.entity_id = :entity_id
          AND i.issue_date BETWEEN p.start_date AND p.end_date
          AND i.tax_status <> 'void'
    ),
    bl AS (
        SELECT array_agg(id) AS ids, array_agg(name) AS names FROM business_lines
    ),
    acc AS (
        SELECT array_agg(id) AS ids, array_agg(code) AS codes, array_agg(name) AS names
        FROM accounts WHERE is_active
    )
    SELECT p.period_ym, p.start_date, p.end_date, p.prev_ym, p.open_periods,
           (SELECT ap.status FROM accounting_periods ap
             WHERE ap.entity_id = :entity_id AND ap.period_ym = p.prev_ym) AS prev_status,
           EXISTS (
               SELECT 1 FROM information_schema.columns ic
               WHERE ic.table_schema = 'public'
                 AND ic.table_name = 'invoices'
                 AND ic.column_name = 'accounting_account_id'
           ) AS has_acc_col,
           sales.cnt AS sales_cnt, sales.amt AS sales_amt, sales.unchecked_cnt,
           receipt.draft_cnt, receipt.draft_cost,
           sources.purchases, sources.sales, sources.bank,
           bl.ids AS bl_ids, bl.names AS bl_names,
           acc.ids AS acc_ids, acc.codes AS acc_codes, acc.names AS acc_names
    FROM period_ctx p
    CROSS JOIN sales
    CROSS JOIN receipt
    CROSS JOIN sources
    CROSS JOIN bl
    CROSS JOIN acc
"""


def _overview_from_row(db: Session, row: Any) -> dict[str, Any]:
    bl_ids = row["bl_ids"] or []
    bl_names = {int(i): str(n) for i, n in zip(bl_ids, row["bl_names"] or [])}
    acc_rows = [
        (int(aid), code, name)
        for aid, code, name in zip(
            row["acc_ids"] or [], row["acc_codes"] or [], row["acc_names"] or []
        )
        if code
    ]
    acc_by_id = {
        aid: (str(code).strip(), str(name).strip()) for aid, code, name in acc_rows
    }
    acc_by_code = {
        str(code).strip(): (aid, str(name).strip()) for aid, code, name in acc_rows
    }
    has_acc_col = bool(row["has_acc_col"])
    if has_acc_col:
        cache_key = _invoice_account_cache_key(db)
        if cache_key:
            _INVOICE_ACCOUNT_COLUMN_CACHE.add(cache_key)
    return {
        "period_ym": str(row["period_ym"]),
        "start": row["start_date"],
        "end": row["end_date"],
        "prev_ym": str(row["prev_ym"]),
        "prev_status": row["prev_status"],
        "open_periods": [str(x) for x in (row["open_periods"] or [])],
        "has_acc_col": has_acc_col,
        "bl_names": bl_names,
        "acc_by_id": acc_by_id,
        "acc_by_code": acc_by_code,
        "sales_stat": {
            "cnt": row["sales_cnt"],
            "amt": row["sales_amt"],
            "unchecked_cnt": row["unchecked_cnt"],
        },
        "receipt_stat": {
            "draft_cnt": row["draft_cnt"],
            "draft_cost": row["draft_cost"],
        },
        "source_counts": {
            "purchases": row["purchases"],
            "sales": row["sales"],
            "bank": row["bank"],
        },
    }


def _load_preview_overview(
    db: Session, entity_id: int, period_ym: str, start: date, end: date, prev_ym: str
) -> dict[str, Any]:
    sql = """
    WITH period_ctx AS (
        SELECT CAST(:period_ym AS text) AS period_ym,
               CAST(:start AS date) AS start_date,
               CAST(:end AS date) AS end_date,
               CAST(:prev_ym AS text) AS prev_ym,
               CAST(NULL AS text[]) AS open_periods
    )
    """ + _PREVIEW_OVERVIEW_TAIL
    row = db.execute(
        text(sql),
        {
            "entity_id": entity_id,
            "period_ym": period_ym,
            "start": start,
            "end": end,
            "prev_ym": prev_ym,
        },
    ).mappings().one()
    return _overview_from_row(db, row)


def _load_todo_overview(
    db: Session, entity_id: int, fallback_period: str
) -> dict[str, Any]:
    sql = """
    WITH open_periods AS (
        SELECT period_ym
        FROM accounting_periods
        WHERE entity_id = :entity_id AND status = 'open' AND (period_ym >= '2026-10' OR NOT EXISTS (
                    SELECT 1 FROM accounting_periods ap WHERE ap.entity_id = :entity_id
                    AND ap.entity_id = 1 AND ap.period_ym = '2026-10' AND ap.is_opening))
        ORDER BY period_ym ASC
    ),
    open_agg AS (
        SELECT COALESCE(array_agg(period_ym ORDER BY period_ym), ARRAY[]::text[]) AS periods,
               COUNT(*) AS cnt
        FROM open_periods
    ),
    chosen AS (
        SELECT CASE WHEN cnt > 0 THEN periods[1] ELSE CAST(:fallback_period AS text) END AS period_ym,
               periods
        FROM open_agg
    ),
    period_ctx AS (
        SELECT period_ym,
               periods AS open_periods,
               make_date(substr(period_ym, 1, 4)::int, substr(period_ym, 6, 2)::int, 1) AS start_date,
               (make_date(substr(period_ym, 1, 4)::int, substr(period_ym, 6, 2)::int, 1)
                 + INTERVAL '1 month - 1 day')::date AS end_date,
               to_char(make_date(substr(period_ym, 1, 4)::int, substr(period_ym, 6, 2)::int, 1)
                 - INTERVAL '1 month', 'YYYY-MM') AS prev_ym
        FROM chosen
    )
    """ + _PREVIEW_OVERVIEW_TAIL
    row = db.execute(
        text(sql),
        {"entity_id": entity_id, "fallback_period": fallback_period},
    ).mappings().one()
    return _overview_from_row(db, row)


def suggest_invoice_account(direction: str, item_names: list[str], invoice_type: str) -> dict[str, Any]:
    """Return rule-based recommended 《小企业会计准则》 account for an invoice."""
    if direction == "output":
        return {
            "category": "output_sales",
            "account": "5001",
            "credit_mode": "advance",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "主营业务收入",
        }
    return _classify_input_invoice(item_names, invoice_type)


def _prev_period_ym(period_ym: str) -> str:
    y_s, m_s = period_ym.strip().split("-")
    y, m = int(y_s), int(m_s)
    if m == 1:
        return f"{y - 1:04d}-12"
    return f"{y:04d}-{m - 1:02d}"


def _is_deductible_invoice(invoice_type: str) -> tuple[bool, bool]:
    """Return (is_special_vat, is_passenger_eticket) under PRC VAT rules."""
    t = str(invoice_type or "")
    is_special = "专用发票" in t
    is_passenger = ("航空运输电子客票" in t) or ("铁路电子客票" in t)
    return is_special, is_passenger


def _load_prior_recurring_templates(db: Session, entity_id: int, period_ym: str) -> dict[str, Any]:
    """Read recurring payroll / social / depreciation templates strictly from the latest period < period_ym.

    Prefers formally posted `journal_entries` (WORK-OS native ledger) so updates after
    LemonCloud handoff propagate month-over-month; falls back to `historical_vouchers`
    only for keys not found in posted journals.
    """
    keywords = {
        "payroll_accrue": "计提工资",
        "payroll_pay": "发放工资",
        "social_accrue": "计提社保",
        "social_pay": "缴纳社保",
        "depreciation": "计提折旧",
    }

    templates: dict[str, Any] = {
        "source_period": None,
        "source_kind": None,
        "vouchers": {},
        "social_pay_unit": ZERO,
        "social_pay_personal": ZERO,
        "social_pay_total": ZERO,
    }

    def _record_social_split(norm_lines: list[dict[str, Any]]) -> None:
        unit_amt = sum((l["debit"] for l in norm_lines if l["code"] == "2211002"), ZERO)
        pers_amt = sum((l["debit"] for l in norm_lines if l["code"] == "1221005"), ZERO)
        templates["social_pay_unit"] = unit_amt
        templates["social_pay_personal"] = pers_amt
        templates["social_pay_total"] = unit_amt + pers_amt

    # 1. Preferred source: latest posted period in native `journal_entries`
    posted_period = db.execute(
        text(
            """
            SELECT MAX(je.period_ym)
            FROM journal_entries je
            WHERE je.entity_id = :entity_id
              AND je.status = 'posted'
              AND je.period_ym < :period_ym
              AND (
                je.description LIKE '%计提工资%' OR je.description LIKE '%发放工资%'
                OR je.description LIKE '%计提社保%' OR je.description LIKE '%缴纳社保%'
                OR je.description LIKE '%计提折旧%'
                OR EXISTS (
                    SELECT 1 FROM journal_lines jl
                    WHERE jl.entry_id = je.id AND (
                        jl.memo LIKE '%计提工资%' OR jl.memo LIKE '%发放工资%'
                        OR jl.memo LIKE '%计提社保%' OR jl.memo LIKE '%缴纳社保%'
                        OR jl.memo LIKE '%计提折旧%'
                    )
                )
              )
            """
        ),
        {"entity_id": entity_id, "period_ym": period_ym},
    ).scalar()

    if posted_period:
        templates["source_period"] = str(posted_period)
        templates["source_kind"] = "posted_ledger"
        je_rows = db.execute(
            text(
                """
                SELECT je.id, je.description, a.code, jl.base_debit, jl.base_credit, jl.memo
                FROM journal_entries je
                JOIN journal_lines jl ON jl.entry_id = je.id
                JOIN accounts a ON a.id = jl.account_id
                WHERE je.entity_id = :entity_id
                  AND je.status = 'posted'
                  AND je.period_ym = :p
                ORDER BY je.id, jl.line_no
                """
            ),
            {"entity_id": entity_id, "p": str(posted_period)},
        ).mappings().all()
        by_je: dict[int, list[dict[str, Any]]] = defaultdict(list)
        desc_by_je: dict[int, str] = {}
        for r in je_rows:
            eid = int(r["id"])
            desc_by_je[eid] = str(r["description"] or "")
            by_je[eid].append(dict(r))

        for eid, lines in by_je.items():
            text_join = desc_by_je.get(eid, "") + " " + " ".join(str(ln.get("memo") or "").strip() for ln in lines)
            for key, kw in keywords.items():
                if kw in text_join and key not in templates["vouchers"]:
                    norm_lines = []
                    for ln in lines:
                        code = str(ln.get("code") or "").strip()
                        d = _dec(ln.get("base_debit"))
                        c = _dec(ln.get("base_credit"))
                        if code and (d > ZERO or c > ZERO):
                            norm_lines.append({"code": code, "debit": d, "credit": c, "memo": kw})
                    if norm_lines:
                        templates["vouchers"][key] = norm_lines
                        if key == "social_pay":
                            _record_social_split(norm_lines)

    # 2. Fallback source: `historical_vouchers` for any missing keys
    if len(templates["vouchers"]) < len(keywords):
        latest_hist = db.execute(
            text(
                """
                SELECT MAX(period_ym)
                FROM historical_vouchers
                WHERE entity_id = :entity_id AND period_ym < :period_ym
                """
            ),
            {"entity_id": entity_id, "period_ym": period_ym},
        ).scalar()
        if latest_hist:
            if not templates["source_period"]:
                templates["source_period"] = str(latest_hist)
                templates["source_kind"] = "historical_vouchers"
            rows = db.execute(
                text(
                    """
                    SELECT voucher_no, lines
                    FROM historical_vouchers
                    WHERE entity_id = :entity_id AND period_ym = :p
                    ORDER BY voucher_no, id
                    """
                ),
                {"entity_id": entity_id, "p": str(latest_hist)},
            ).mappings().all()
            for r in rows:
                lines = r["lines"] if isinstance(r["lines"], list) else []
                memo_join = " ".join(str(ln.get("memo") or "").strip() for ln in lines)
                for key, kw in keywords.items():
                    if kw in memo_join and key not in templates["vouchers"]:
                        norm_lines = []
                        for ln in lines:
                            code = str(ln.get("subject_code") or "").strip()
                            d = _dec(ln.get("debit"))
                            c = _dec(ln.get("credit"))
                            if code and (d > ZERO or c > ZERO):
                                norm_lines.append({"code": code, "debit": d, "credit": c, "memo": kw})
                        if norm_lines:
                            templates["vouchers"][key] = norm_lines
                            if key == "social_pay":
                                _record_social_split(norm_lines)

    return templates


def _classify_input_invoice(
    item_names: list[str],
    invoice_type: str,
    bl_name: str = "",
    counterparty: str = "",
) -> dict[str, Any]:
    """Deterministic 《小企业会计准则》 classification from invoice_lines.item_name + business line.

    Never falls back to 1405 inventory: unmatched invoices go to 5602 with matched_rule=False
    so a clear blocker/warning is emitted for manual review.
    """
    joined = " | ".join(n.strip() for n in item_names if n)
    inv_t = str(invoice_type or "")
    cp = str(counterparty or "")
    is_exhibition = "会务" in str(bl_name or "")

    # Exhibition project direct fulfillment cost (会务履约成本 -> 5401)
    if is_exhibition:
        if any(
            k in joined
            for k in (
                "会议服务", "会展", "展览", "旅游服务", "表演", "演艺", "演出",
                "活动策划", "搭建", "物料制作", "舞美", "摄影", "摄像",
                "酒店", "住宿", "宾馆",
            )
        ) or (
            "服务费" in joined
            and any(k in cp for k in ("旅游", "旅行社", "酒店", "饭店", "会展", "演出", "演艺", "智能", "文化", "传媒"))
        ):
            return {
                "category": "exhibition_cost",
                "account": "5401",
                "credit_mode": "bank_or_owner",
                "allow_vat_deduct": True,
                "matched_rule": True,
                "label": "会务履约成本",
            }

    if any(k in joined for k in ("*纸制品*", "包装盒", "纸盒", "*印刷品*", "*塑料制品*", "*日用杂品*")):
        return {
            "category": "packaging",
            "account": "1411",
            "credit_mode": "ap_only",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "周转材料",
        }
    if any(k in joined for k in ("仓储", "物流", "快递", "货运", "收派", "速运", "顺丰", "运费", "配送")):
        return {
            "category": "warehouse_cost",
            "account": "5401",
            "credit_mode": "bank_or_owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "仓储物流成本",
        }
    if any(k in joined for k in ("软件服务", "信息技术", "技术服务", "广告发布", "推广服务", "云服务", "WMS", "API", "系统服务", "SaaS", "服务器", "域名")):
        return {
            "category": "it_service",
            "account": "5602019",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "信息技术服务费",
        }
    if any(k in joined for k in ("*经纪代理服务*", "代理服务费", "商标代理", "代账")):
        return {
            "category": "agent_service",
            "account": "5602014",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "代理服务费",
        }
    if (
        any(
            k in joined
            for k in (
                "住宿", "酒店", "宾馆", "机票", "航空", "铁路", "高铁", "火车",
                "*代收转付境内机票费*", "旅客运输", "退票", "改签", "车票", "客票",
            )
        )
        or "铁路电子客票" in inv_t
        or "航空运输电子客票" in inv_t
    ):
        return {
            "category": "travel",
            "account": "5602006",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "差旅费",
        }
    if any(
        k in joined
        for k in ("通行费", "高速", "停车", "*汽油*", "加油", "网约车", "出租车", "打车", "过路", "*交通运输服务*")
    ):
        return {
            "category": "transport",
            "account": "5602018",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "交通费",
        }
    if any(k in joined for k in ("租赁", "房租", "场地费", "物业")):
        return {
            "category": "rent",
            "account": "5602017",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "租赁费",
        }
    if any(k in joined for k in ("咨询", "法律", "审计", "评估")):
        return {
            "category": "consulting",
            "account": "5602011",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "咨询费",
        }
    if any(k in joined for k in ("*金融服务*", "手续费")):
        return {
            "category": "finance_fee",
            "account": "5603002",
            "credit_mode": "owner",
            "allow_vat_deduct": False,
            "matched_rule": True,
            "label": "财务手续费",
        }
    if any(
        k in joined
        for k in (
            "*计算机网络设备*",
            "*电子计算机*",
            "*移动通信设备*",
            "*家用音视频设备*",
            "*金属制品*",
            "办公",
            "路由器",
            "门窗",
            "文具",
        )
    ):
        return {
            "category": "office",
            "account": "5602004",
            "credit_mode": "owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "办公费",
        }
    if any(
        k in joined
        for k in (
            "餐饮",
            "餐费",
            "饭店",
            "*水果*",
            "*乳制品*",
            "*畜禽产品*",
            "*谷物加工品*",
            "*化学药品制剂*",
            "*宠物用品*",
            "*洗涤剂*",
            "*调味品*",
        )
    ):
        # Employee welfare / daily consumption: non-deductible VAT even if special invoice.
        return {
            "category": "welfare",
            "account": "5602016",
            "credit_mode": "owner",
            "allow_vat_deduct": False,
            "matched_rule": True,
            "label": "福利费/报销费用",
        }
    if any(k in joined for k in ("*焙烤食品*", "*软饮料*", "咖啡", "礼盒", "零食")):
        return {
            "category": "inventory",
            "account": "1405",
            "credit_mode": "bank_or_owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "采购商品",
        }
    return {
        "category": "unmatched_review",
        "account": "5602",
        "credit_mode": "owner",
        "allow_vat_deduct": False,
        "matched_rule": False,
        "label": "待人工确认费用",
    }


def _filter_red_blue_pairs(
    rows: list[dict[str, Any]],
    direction_label: str,
    skipped_invoices: list[dict[str, Any]],
    warnings: list[str],
) -> list[dict[str, Any]]:
    """Resolve the register's original invoice first, even when a replacement has the same price."""
    from app.modules.treasury.invoice_anomalies import extract_original_ref

    netted_ids: set[int] = set()
    reds = [r for r in rows if r["is_red"] or _dec(r["total_amount"]) < ZERO]
    blues = {r["id"]: r for r in rows if not r["is_red"] and _dec(r["total_amount"]) > ZERO}
    by_number = {b["invoice_no"]: b for b in blues.values()}
    groups = defaultdict(list)
    unreferenced = []

    def party(row):
        return str(row["counterparty_name"] or "").strip()

    def offsets(blue, group):
        return all(_dec(blue[k]) + sum((_dec(r[k]) for r in group), ZERO) == ZERO
                   for k in ("total_amount", "amount_excl_tax", "tax_amount"))

    for red in reds:
        if red.get("original_invoice_id") is not None:
            blue = blues.get(red["original_invoice_id"])
        else:
            code, number = extract_original_ref(red.get("remark"))
            number = red.get("original_invoice_no") or number
            if not number:
                unreferenced.append(red)
                continue
            blue = by_number.get(number)
            if blue and code and blue.get("invoice_code") != code:
                continue
        # An explicit original outside this preview must never consume a replacement.
        if blue:
            groups[blue["id"]].append(red)

    # For older unlinked invoices, keep only unambiguous one-to-one matches.
    candidates = defaultdict(list)
    for red in unreferenced:
        matches = [b for b in blues.values() if b["id"] not in groups
                   and party(red) and party(b) == party(red)
                   and b["currency_code"] == red["currency_code"]
                   and b["issue_date"] <= red["issue_date"] and offsets(b, [red])]
        if len(matches) == 1:
            candidates[matches[0]["id"]].append(red)
    for bid, group in candidates.items():
        if len(group) == 1:
            groups[bid] = group

    for bid, group in groups.items():
        blue = blues[bid]
        if not offsets(blue, group) or any(r["currency_code"] != blue["currency_code"] for r in group):
            continue
        ids = [bid, *(r["id"] for r in group)]
        netted_ids.update(ids)
        skipped_invoices.append({
            "reason": "same_period_red_blue_offset", "direction": direction_label,
            "invoice_ids": ids, "counterparty": party(blue), "amount": _fmt(-_dec(blue["total_amount"])),
            "note": f"同月{direction_label}蓝红全额对冲，自动抵销不入账",
        })

    for red in reds:
        if red["id"] in netted_ids:
            continue
        netted_ids.add(red["id"])
        label = f"{direction_label}红票 {red['invoice_no']}（{_fmt(_dec(red['total_amount']))} 元）"
        if red.get("linked_blue_no") and red["linked_blue_date"].strftime("%Y-%m") != red["issue_date"].strftime("%Y-%m"):
            note = f"{label} 已关联 {red['linked_blue_date']} 蓝票 {red['linked_blue_no']}，请核对跨期冲销。"
        elif red.get("original_invoice_id"):
            note = f"{label} 已关联原蓝票，请核对本月冲销金额和入账状态。"
        else:
            note = f"{label} 未能在本月全额对冲，请核对原蓝票。"
        skipped_invoices.append({
            "reason": "cross_period_red_unmatched", "direction": direction_label,
            "invoice_ids": [red["id"]], "counterparty": party(red),
            "amount": _fmt(_dec(red["total_amount"])), "note": note,
        })
        warnings.append(note)
    return [r for r in rows if int(r["id"]) not in netted_ids]


def _supplier_group_key(name: str) -> str:
    s = (name or "").strip()
    if "昊超" in s:
        return "昊超电商系"
    return s or "未命名供应商"


def _make_voucher(
    voucher_key: str,
    rule_key: str,
    entry_date: date,
    description: str,
    lines: list[dict[str, Any]],
    bl_names: dict[int, str],
    source_invoice_ids: list[int] | None = None,
    source_bank_ids: list[int] | None = None,
) -> dict[str, Any]:
    sum_d = sum((_dec(ln["debit"]) for ln in lines), ZERO)
    sum_c = sum((_dec(ln["credit"]) for ln in lines), ZERO)
    if sum_d != sum_c or sum_d <= ZERO:
        raise AppError(
            "VOUCHER_UNBALANCED",
            f"规则生成凭证借贷不平或为零：{voucher_key} D={sum_d} C={sum_c}",
            status_code=422,
        )
    out_lines = []
    for ln in lines:
        d = _dec(ln["debit"])
        c = _dec(ln["credit"])
        if d <= ZERO and c <= ZERO:
            continue
        bl_id = int(ln["business_line_id"]) if ln.get("business_line_id") is not None else None
        proj_id = int(ln["project_id"]) if ln.get("project_id") is not None else None
        out_lines.append(
            {
                "code": str(ln["code"]),
                "debit": _fmt(d),
                "credit": _fmt(c),
                "memo": str(ln.get("memo") or "")[:255],
                "business_line_id": bl_id,
                "business_line_name": bl_names.get(bl_id, "") if bl_id is not None else "",
                "project_id": proj_id,
            }
        )
    return {
        "voucher_key": voucher_key,
        "rule_key": rule_key,
        "entry_date": entry_date.isoformat(),
        "description": description[:500],
        "total_debit": _fmt(sum_d),
        "total_credit": _fmt(sum_c),
        "source_invoice_ids": sorted(set(source_invoice_ids or [])),
        "source_bank_ids": sorted(set(source_bank_ids or [])),
        "lines": out_lines,
    }


def _invoice_parts(inv, allocations):
    if not allocations:
        return [inv]
    parts = []
    for row in allocations:
        net, tax = _dec(row["net"]), _dec(row["tax"])
        if net < ZERO or tax < ZERO or net + tax <= ZERO:
            raise AppError("INVALID_SPLIT", f"发票 #{inv['id']} 分摊金额异常，请复核", status_code=409)
        parts.append({**inv, "business_line_id": row["business_line_id"],
                      "project_id": row["project_id"] or (inv.get("project_id") if len(allocations)==1 else None),
                      "amount_excl_tax": net, "tax_amount": tax, "total_amount": net+tax})
    for key in ("amount_excl_tax", "tax_amount", "total_amount"):
        if sum(p[key] for p in parts) != _dec(inv[key]):
            raise AppError("INCOMPLETE_SPLIT", f"发票 #{inv['id']} 项目分摊与票面不符，请补齐后试算", status_code=409)
    return parts


def screen_drafts(candidates, parts, items, bank_rows, business_names=None):
    """Hold the whole voucher if any of its source documents needs review."""
    banks = {b["id"]: b for b in bank_rows}
    ready, pending = [], []
    business_names = business_names or {}
    def payment_key(row, party, amount):
        return (str(row.get(party) or "").strip(), _dec(row[amount]))
    from collections import Counter
    payments = Counter(payment_key(b, "counterparty_raw", "amount") for b in bank_rows if b.get("direction") == "out")
    invoices = Counter((str(ps[0].get("counterparty_name") or "").strip(),
                        sum((_dec(p.get("total_amount")) for p in ps), ZERO))
                       for ps in parts.values() if ps and ps[0].get("direction") == "input")
    for voucher in candidates:
        problems = []
        for iid in voucher["source_invoice_ids"]:
            pieces = parts.get(iid) or []
            if not pieces or not any(str(x or "").strip() for x in items.get(iid, [])):
                problems.append(f"发票 #{iid} 请补充商品或服务明细")
            if any(not p.get("business_line_id") for p in pieces):
                problems.append(f"发票 #{iid} 请确认所属业务")
            for piece in pieces:
                if "会务" in business_names.get(piece.get("business_line_id"), ""):
                    if not piece.get("project_id"):
                        problems.append(f"发票 #{iid} 请关联会务合同对应项目")
                    if voucher["rule_key"] in {"input_travel", "input_transport"}:
                        problems.append(f"发票 #{iid} 请核对会务履约用途并确认差旅科目")
                    break
        for bid in voucher["source_bank_ids"]:
            bank = banks.get(bid) or {}
            if not bank.get("bank_code"):
                problems.append(f"流水 #{bid} 请补充银行账户对应科目")
            if not bank.get("business_line_id"):
                problems.append(f"流水 #{bid} 请确认所属业务")
            if voucher["rule_key"] == "bank_inflow":
                problems.append(f"流水 #{bid} 请核对收款性质并确认对应科目")
            if voucher["rule_key"] in {"social_pay", "tax_pay"}:
                problems.append(f"流水 #{bid} 请核对当期缴款明细及科目")
            if voucher["source_invoice_ids"] and bank:
                key = payment_key(bank, "counterparty_raw", "amount")
                if payments[key] != 1 or invoices[key] != 1:
                    problems.append(f"流水 #{bid} 同名同额匹配不唯一，请核对付款对应发票")
                if any(p.get("business_line_id") != bank.get("business_line_id") or
                       p.get("project_id") != bank.get("project_id")
                       for iid in voucher["source_invoice_ids"] for p in parts.get(iid, [])):
                    problems.append(f"流水 #{bid} 请核对发票与付款的业务及项目归属")
            if bank.get("bank_code") and not any(l["code"] == bank["bank_code"] for l in voucher.get("lines", [])):
                problems.append(f"流水 #{bid} 凭证银行科目与账户不符，请核对")
            if voucher["rule_key"] == "bank_outflow":
                problems.append(f"流水 #{bid} 请匹配付款单据或确认会计科目")
        if voucher["rule_key"] in {"payroll_accrue", "payroll_pay", "social_accrue", "depreciation"}:
            problems.append(f"{voucher['description']} 仅有上期模板，请核对本月明细并单独制单")
        if problems:
            pending.extend(problems)
        else:
            ready.append(voucher)
    covered = {bid for v in candidates for bid in v["source_bank_ids"]}
    pending.extend(f"流水 #{bid} 未生成草稿，请核对对应单据及科目" for bid in sorted(set(banks)-covered))
    return ready, list(dict.fromkeys(pending))


def missing_sources(counts):
    return [f"本月未查到{label}，请补充导入或核实本月无此业务。"
            for key, label in (("purchases", "进项发票"), ("sales", "销项发票"), ("bank", "银行流水"))
            if not counts[key]]


def invoice_ready(invoice, pieces, items, names, warnings):
    iid = invoice["id"]
    category = "manual_account"
    if invoice["direction"] == "input" and not invoice.get("accounting_account_id"):
        category = _classify_input_invoice(items.get(iid, []), invoice["invoice_type"] or "")["category"]
    candidate = dict(source_invoice_ids=[iid], source_bank_ids=[], rule_key="input_" + category)
    _, issues = screen_drafts([candidate], {iid: pieces}, items, [], names)
    warnings.extend(issues)
    return not issues


PLATFORM_INFLOW_KEYWORDS = (
    "平安银行电子商务",
    "支付宝",
    "财付通",
    "微信支付",
    "得物",
    "淘宝",
    "天猫",
    "拼多多",
    "抖音",
    "京东",
    "有赞",
    "小红书",
)


def _posted_pnl(db, entity_id, period, prefix):
    # Current rule batch is reconstructed from its source documents below.
    # Reversed entries and their reversing entries must net against each other.
    return db.execute(text("""
        SELECT a.code, l.business_line_id, l.project_id,
               SUM(l.base_debit - l.base_credit) AS net,
               SUM(CASE WHEN a.code='5401' AND
                        (j.source_type='sales_dispatch' OR original.source_type='sales_dispatch')
                        THEN l.base_debit-l.base_credit ELSE 0 END) AS dispatched
        FROM journal_entries j JOIN journal_lines l ON l.entry_id=j.id
        JOIN accounts a ON a.id=l.account_id
        LEFT JOIN journal_entries original ON original.id=j.reverses_entry_id AND original.entity_id=j.entity_id
        WHERE j.entity_id=:entity AND j.period_ym=:period
          AND j.status IN ('posted','reversed')
          AND NOT (j.status='posted' AND starts_with(COALESCE(j.idempotency_key,''),:prefix))
          AND a.category IN ('revenue','expense')
        GROUP BY a.code,l.business_line_id,l.project_id
        ORDER BY a.code,l.business_line_id,l.project_id
    """), {"entity":entity_id,"period":period,"prefix":prefix}).all()


def _pnl_totals(posted, vouchers):
    revenue, expense = defaultdict(Decimal), defaultdict(Decimal)
    def add(code, business, project, net):
        if code.startswith((REVENUE_MAIN, REVENUE_OTHER, "5301")):
            revenue[code, business, project] -= net
        elif code.startswith((COST_MAIN, "5403", EXPENSE_SALES, EXPENSE_ADMIN, EXPENSE_FINANCE, "5711")):
            expense[code, business, project] += net
    for code, business, project, net, _ in posted:
        add(code, business, project, _dec(net))
    for voucher in vouchers:
        for line in voucher["lines"]:
            add(line["code"], line.get("business_line_id"), line.get("project_id"),
                _dec(line["debit"]) - _dec(line["credit"]))
    return revenue, expense


def _closing_lines(period, balances, *, revenue):
    """Reverse each signed balance, including refunds, then offset by dimension."""
    def line(code, business, project, debit):
        return {"code": code, "debit": max(debit, ZERO), "credit": max(-debit, ZERO),
                "memo": f"{period} 结转损益", "business_line_id": business, "project_id": project}

    details = []
    offsets = defaultdict(Decimal)
    for (code, business, project), amount in sorted(
        balances.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)
    ):
        if amount:
            debit = amount if revenue else -amount
            details.append(line(code, business, project, debit))
            offsets[business, project] -= debit
    profit = [line("3103", b, p, amount) for (b, p), amount in sorted(
        offsets.items(), key=lambda x: (x[0][0] or 0, x[0][1] or 0)
    ) if amount]
    return details + profit if revenue else profit + details


def preview_monthly_bookkeep(
    db: Session,
    entity_id: int,
    period_ym: str,
    vat_pending_mode: str = "deduct",
    *,
    _preloaded_overview: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build balanced draft vouchers and three-tier completeness diagnostics for period_ym.

    Generates vouchers purely from WORK-OS documents + strictly prior-period templates.
    NEVER reads target-period LemonCloud historical_vouchers.
    """
    from collections import Counter

    from .archive_cutover import check_period
    check_period(db, entity_id, period_ym)
    if _preloaded_overview is not None and _preloaded_overview.get("period_ym") == period_ym:
        overview = _preloaded_overview
        start, end = overview["start"], overview["end"]
    else:
        start, end = _period_bounds(period_ym)
        overview = _load_preview_overview(
            db, entity_id, period_ym, start, end, _prev_period_ym(period_ym)
        )
    today = date.today()
    bl_names = overview["bl_names"]
    warnings: list[str] = []
    issues: list[dict[str, Any]] = []
    skipped_invoices: list[dict[str, Any]] = []
    skipped_bank_txns: list[dict[str, Any]] = []
    vat_mode = "defer" if vat_pending_mode == "defer" else "deduct"

    def _add_issue(
        key: str,
        severity: str,
        category: str,
        title: str,
        count: int,
        detail: str,
        target_path: str,
        action_label: str = "前往处理",
        amount: Decimal | None = None,
    ) -> None:
        item: dict[str, Any] = {
            "key": key,
            "severity": severity,  # "blocker" | "confirm" | "info"
            "category": category,
            "title": title,
            "count": int(count),
            "detail": detail,
            "action_label": action_label,
            "target_path": target_path,
        }
        if amount is not None:
            item["amount"] = _fmt(amount)
        issues.append(item)
        tag = "阻塞" if severity == "blocker" else ("确认" if severity == "confirm" else "提示")
        warnings.append(f"[{tag}] {title}：{detail}")

    # --- Pre-Check 0: Prior period closed check & period in progress ---
    prev_ym = overview["prev_ym"]
    prev_status = overview["prev_status"]
    if prev_status is not None and str(prev_status) != "closed":
        _add_issue(
            "prior_period_open",
            "blocker",
            "期间与关账",
            f"上一期间 {prev_ym} 尚未关账",
            1,
            f"为保证期初余额与社保/工资/折旧基数连续，建议先完成 {prev_ym} 凭证过账与关账，再做 {period_ym} 损益结转。",
            "/yct/accounting?tab=approvals",
            "前往关账",
        )

    if today < end:
        _add_issue(
            "period_in_progress",
            "confirm",
            "期间与关账",
            f"期间 {period_ym} 尚未结束（今日 {today.isoformat()}）",
            1,
            "本月尚未到月末，发票与银行流水可能仍在陆续发生，建议月底补齐单据后再正式过账与关账。",
            "/treasury/bank",
            "查看流水",
        )

    prior_tpl = _load_prior_recurring_templates(db, entity_id, period_ym)
    has_acc_col = overview["has_acc_col"]
    acc_by_id = overview["acc_by_id"]
    acc_by_code = overview["acc_by_code"]
    related_2241_map: dict[str, str] = {}
    for code, (_, name) in acc_by_code.items():
        if code.startswith("2241") and len(code) > 4 and "-" in name:
            party = name.split("-", 1)[1].strip()
            if party:
                related_2241_map[party] = code

    acc_select = "i.accounting_account_id," if has_acc_col else "NULL::bigint AS accounting_account_id,"

    prefix = f"rule_bookkeep_v1:{entity_id}:{period_ym}:"
    inv_rows = db.execute(
        text(
            f"""
            SELECT i.id, i.direction, i.invoice_no, i.invoice_type, i.is_red, i.issue_date,
                   i.original_invoice_id, i.original_invoice_no, i.invoice_code, i.currency_code,
                   blue.invoice_no AS linked_blue_no, blue.issue_date AS linked_blue_date,
                   i.counterparty_name, i.amount_excl_tax, i.tax_amount, i.total_amount, i.remark,
                   i.tax_status,
                   {acc_select}
                   i.business_line_id,
                   i.project_id,
                   ARRAY(SELECT il.item_name FROM invoice_lines il
                          WHERE il.invoice_id = i.id
                          ORDER BY il.line_no, il.id) AS item_names,
                   COALESCE((
                       SELECT jsonb_agg(jsonb_build_object(
                           'business_line_id', a.business_line_id,
                           'project_id', l.project_id,
                           'net', COALESCE(c.net, a.net)::text,
                           'tax', COALESCE(c.tax, a.tax)::text
                       ) ORDER BY a.id, c.id)
                       FROM biz_invoice_allocations a
                       LEFT JOIN biz_invoice_classifications c ON c.allocation_id=a.id AND c.active
                       LEFT JOIN exhibition_invoice_links l ON l.claim_id=c.id
                       WHERE a.invoice_id=i.id AND a.active
                   ), '[]'::jsonb) AS allocation_rows
            FROM invoices i
            LEFT JOIN invoices blue ON blue.id = i.original_invoice_id AND blue.entity_id = i.entity_id
            WHERE i.entity_id = :entity_id
              AND i.tax_status IS DISTINCT FROM 'void'
              AND NOT EXISTS (
                SELECT 1 FROM personal_advance_items pai
                WHERE pai.invoice_id = i.id AND pai.is_active_binding IS TRUE
              )
              AND (i.journal_entry_id IS NULL OR EXISTS (
                SELECT 1 FROM journal_entries je WHERE je.id=i.journal_entry_id
                AND je.entity_id=:entity_id AND starts_with(je.idempotency_key, :prefix)))
              AND i.issue_date >= :start AND i.issue_date <= :end
            ORDER BY i.direction, i.issue_date, i.id
            """
        ),
        {"entity_id": entity_id, "start": start, "end": end, "prefix": prefix},
    ).mappings().all()

    # Guard against double-booking historical invoices already attributed in LemonCloud subject snapshot
    if inv_rows:
        from app.modules.foundation.models import Entity as _Entity
        from app.modules.ledger.historical_subject_snapshot import read_subject_snapshot
        _owner_ent = db.get(_Entity, entity_id)
        _snap = None
        if _owner_ent is not None:
            try:
                _snap = read_subject_snapshot(entity_id, _owner_ent.name, db=db)
            except (ValueError, OSError):
                _snap = None
        if _snap and isinstance(_snap.get("invoices"), list):
            _snap_booked_ids: set[int] = set()
            _by_id = {int(r["id"]): r for r in inv_rows}
            for _sr in _snap["invoices"]:
                _lid = _sr.get("local_id")
                if _lid is None:
                    continue
                _inv_r = _by_id.get(int(_lid))
                if not _inv_r:
                    continue
                if _inv_r["invoice_no"] != _sr.get("number") or _inv_r["direction"] != _sr.get("direction"):
                    continue
                if _sr.get("voucher_context") or _sr.get("group_match"):
                    _snap_booked_ids.add(int(_lid))
            if _snap_booked_ids:
                _kept = []
                for _r in inv_rows:
                    if int(_r["id"]) in _snap_booked_ids:
                        skipped_invoices.append(
                            {
                                "invoice_id": int(_r["id"]),
                                "invoice_no": _r["invoice_no"],
                                "direction": _r["direction"],
                                "counterparty": _r["counterparty_name"],
                                "total_amount": str(_r["total_amount"]),
                                "reason": "历史柠檬云快照已关联记账凭证，跳过防重",
                            }
                        )
                    else:
                        _kept.append(_r)
                inv_rows = _kept

    inv_ids = [int(r["id"]) for r in inv_rows]
    inv_items: dict[int, list[str]] = defaultdict(list)
    splits = defaultdict(list)
    for row in inv_rows:
        iid = int(row["id"])
        for iname in (row["item_names"] or []):
            if iname and iname not in inv_items[iid]:
                inv_items[iid].append(str(iname))
        for alloc_row in (row["allocation_rows"] or []):
            splits[iid].append(alloc_row)
    inv_rows = [
        {k: v for k, v in r.items() if k not in ("item_names", "allocation_rows")}
        for r in inv_rows
    ]

    bank_rows = db.execute(
        text(
            """
            SELECT id, tx_date, direction, amount, counterparty_raw, raw_summary, claim_status,
                   bank_account_id,
                   (SELECT a.code FROM bank_accounts ba JOIN accounts a ON a.id=ba.gl_account_id
                    WHERE ba.id=bank_transactions.bank_account_id) AS bank_code,
                   business_line_id, project_id
            FROM bank_transactions
            WHERE entity_id = :entity_id
              AND claim_status = 'unclaimed'
              AND (bank_transactions.journal_entry_id IS NULL OR EXISTS (
                SELECT 1 FROM journal_entries je WHERE je.id=bank_transactions.journal_entry_id
                AND je.entity_id=:entity_id AND starts_with(je.idempotency_key, :prefix)))
              AND tx_date >= :start AND tx_date <= :end
            ORDER BY tx_date, id
            """
        ),
        {"entity_id": entity_id, "start": start, "end": end, "prefix": prefix},
    ).mappings().all()

    sales_stat = overview["sales_stat"]
    receipt_stat = overview["receipt_stat"]

    if today >= end:
        if not bank_rows:
            _add_issue(
                "bank_missing",
                "confirm",
                "银行流水",
                f"{period_ym} 暂无未入账银行流水",
                0,
                "请确认本月银行对账单是否已导入（如本月确无公户收付可忽略）。",
                "/treasury/bank",
                "导入流水",
            )
        else:
            max_tx_date = max(b["tx_date"] for b in bank_rows)
            if (end - max_tx_date).days > 10:
                _add_issue(
                    "bank_coverage_early",
                    "confirm",
                    "银行流水",
                    f"银行流水最晚仅到 {max_tx_date.isoformat()}",
                    len(bank_rows),
                    f"距月末（{end.isoformat()}）超过 10 天，请确认月末是否有遗漏未导入的银行流水。",
                    "/treasury/bank",
                    "核对流水",
                )

    # --- Rule 1: Red-Ink Filtering & Allocation Splits ---
    from app.modules.treasury.account_choices import choices

    invoice_choices = choices(db, "invoice", inv_ids)
    inv_rows = [{**r, "accounting_account_id": invoice_choices.get(r["id"], r["accounting_account_id"])} for r in inv_rows]
    bank_choices = choices(db, "bank", [r["id"] for r in bank_rows])
    input_all = [dict(r) for r in inv_rows if r["direction"] == "input"]
    output_all = [dict(r) for r in inv_rows if r["direction"] == "output"]

    source_counts = db.execute(text("""
        SELECT count(*) FILTER (WHERE direction='input') AS purchases,
               count(*) FILTER (WHERE direction='output') AS sales,
               (SELECT count(*) FROM bank_transactions WHERE entity_id=:eid AND tx_date BETWEEN :start AND :end) AS bank
        FROM invoices WHERE entity_id=:eid AND issue_date BETWEEN :start AND :end AND tax_status <> 'void'
    """), {"eid":entity_id, "start":start, "end":end}).mappings().one()
    for message in missing_sources(source_counts):
        is_bank = "银行流水" in message
        _add_issue("source_" + ("bank" if is_bank else "input" if "进项" in message else "output"),
                   "confirm", "原始单据", message, 1, "请核对原始单据覆盖期间，避免漏记。",
                   "/treasury/bank" if is_bank else "/yct/invoices", "核对资料")

    red_warnings: list[str] = []
    valid_inputs = _filter_red_blue_pairs(input_all, "进项", skipped_invoices, red_warnings)
    valid_outputs = _filter_red_blue_pairs(output_all, "销项", skipped_invoices, red_warnings)
    cross_reds = [s for s in skipped_invoices if s["reason"] == "cross_period_red_unmatched"]
    if cross_reds:
        _add_issue(
            "cross_period_red",
            "blocker",
            "红字发票",
            f"存在 {len(cross_reds)} 张红票未能在本月全额对冲",
            len(cross_reds),
            "；".join(red_warnings[:3]),
            "/yct/invoices?tab=anomalies",
            "前往核销",
            amount=sum((abs(_dec(x["amount"])) for x in cross_reds), ZERO),
        )

    splits = defaultdict(list)
    if inv_ids:
        for row in db.execute(
            text(
                """
                SELECT a.invoice_id, a.business_line_id, l.project_id,
                       coalesce(c.net,a.net) AS net, coalesce(c.tax,a.tax) AS tax
                FROM biz_invoice_allocations a
                LEFT JOIN biz_invoice_classifications c ON c.allocation_id=a.id AND c.active
                LEFT JOIN exhibition_invoice_links l ON l.claim_id=c.id
                WHERE a.invoice_id=ANY(:ids) AND a.active ORDER BY a.id,c.id
                """
            ),
            {"ids": inv_ids},
        ).mappings():
            splits[row["invoice_id"]].append(row)
    parts = {v["id"]: _invoice_parts(v, splits[v["id"]]) for v in valid_inputs + valid_outputs}

    # Pre-check invoice completeness & classify input invoices BEFORE bank matching
    unalloc_inv_ids: list[int] = []
    no_items_inv_ids: list[int] = []
    missing_acc_invs: list[dict[str, Any]] = []
    classified_inputs: dict[int, dict[str, Any]] = {}
    ready_inputs: list[dict[str, Any]] = []
    ready_outputs: list[dict[str, Any]] = []

    for inv in valid_inputs:
        iid = int(inv["id"])
        pieces = parts.get(iid) or []
        if any(not p.get("business_line_id") for p in pieces):
            unalloc_inv_ids.append(iid)
            continue
        if not any(str(x or "").strip() for x in inv_items.get(iid, [])):
            no_items_inv_ids.append(iid)
            continue
        first_bl = pieces[0].get("business_line_id")
        bl_name = bl_names.get(int(first_bl), "") if first_bl is not None else ""
        cls = _classify_input_invoice(
            inv_items[iid],
            str(inv["invoice_type"] or ""),
            bl_name=bl_name,
            counterparty=str(inv.get("counterparty_name") or ""),
        )
        override_aid = int(inv["accounting_account_id"]) if inv.get("accounting_account_id") is not None else None
        if override_aid is not None and override_aid not in acc_by_id:
            raise AppError("ACCOUNT_INVALID", f"发票 #{iid} 指定科目失效", status_code=422)
        if override_aid is not None:
            o_code, o_name = acc_by_id[override_aid]
            cls = {
                **cls,
                "account": o_code,
                "label": o_name,
                "matched_rule": True,
                "category": "manual_account",
                "manual_code": o_code,
                "allow_vat_deduct": o_code not in {"5602016", "5603002"},
            }
        if not cls.get("matched_rule", True):
            missing_acc_invs.append(inv)
            skipped_invoices.append(
                {
                    "reason": "missing_account",
                    "direction": "进项",
                    "invoice_ids": [iid],
                    "counterparty": inv["counterparty_name"],
                    "amount": _fmt(_dec(inv["total_amount"])),
                    "note": f"未自动识别明细（{' / '.join(inv_items[iid][:2])}），请在进项发票指定科目",
                }
            )
            continue
        classified_inputs[iid] = cls
        ready_inputs.append(inv)

    for inv in valid_outputs:
        iid = int(inv["id"])
        pieces = parts.get(iid) or []
        if any(not p.get("business_line_id") for p in pieces):
            unalloc_inv_ids.append(iid)
            continue
        if not any(str(x or "").strip() for x in inv_items.get(iid, [])):
            no_items_inv_ids.append(iid)
            continue
        ready_outputs.append(inv)

    if unalloc_inv_ids:
        _add_issue(
            "unallocated_invoices",
            "blocker",
            "发票分类",
            f"有 {len(unalloc_inv_ids)} 张发票尚未分配业务线",
            len(unalloc_inv_ids),
            f"发票 ID：{', '.join('#' + str(x) for x in unalloc_inv_ids[:6])}。请先完成项目分类分配。",
            "/treasury/invoices-assignment",
            "前往分配",
        )
    if no_items_inv_ids:
        _add_issue(
            "invoice_missing_items",
            "blocker",
            "进项发票",
            f"有 {len(no_items_inv_ids)} 张发票缺少商品/服务明细",
            len(no_items_inv_ids),
            f"发票 ID：{', '.join('#' + str(x) for x in no_items_inv_ids[:6])}，无法判断入账科目，请补充明细或手工指定科目。",
            "/treasury/invoices-in",
            "补充明细",
        )
    if missing_acc_invs:
        _add_issue(
            "missing_invoice_account",
            "blocker",
            "进项发票",
            f"有 {len(missing_acc_invs)} 张进项发票需手工确认科目",
            len(missing_acc_invs),
            "；".join(
                f"{x['counterparty_name']}（¥{_fmt(_dec(x['total_amount']))} · {'/'.join(inv_items[int(x['id'])][:1])}）"
                for x in missing_acc_invs[:4]
            ),
            "/treasury/invoices-in",
            "指定科目",
            amount=sum((_dec(x["total_amount"]) for x in missing_acc_invs), ZERO),
        )

    # --- Rule 2: Smart Bank Transaction Classification & Matching ---
    bank_matched_map: dict[int, tuple[int, str]] = {}  # invoice_id -> (bank_txn_id, bank_code)
    bank_vouchers: list[dict[str, Any]] = []
    social_paid_via_bank = False

    verify_skip_ids: set[int] = set()
    tiny_ins = [b for b in bank_rows if b["direction"] == "in" and _dec(b["amount"]) <= Decimal("1.00") and not bank_choices.get(int(b["id"]))]
    tiny_outs = [b for b in bank_rows if b["direction"] == "out" and _dec(b["amount"]) <= Decimal("1.00") and not bank_choices.get(int(b["id"]))]
    for bout in tiny_outs:
        if int(bout["id"]) in verify_skip_ids:
            continue
        for bin_ in tiny_ins:
            if int(bin_["id"]) in verify_skip_ids:
                continue
            if (
                bout["tx_date"] == bin_["tx_date"]
                and str(bout["counterparty_raw"] or "").strip() == str(bin_["counterparty_raw"] or "").strip()
                and _dec(bout["amount"]) == _dec(bin_["amount"])
            ):
                verify_skip_ids.add(int(bout["id"]))
                verify_skip_ids.add(int(bin_["id"]))
                skipped_bank_txns.append(
                    {
                        "reason": "same_day_verify_offset",
                        "bank_ids": [int(bout["id"]), int(bin_["id"])],
                        "counterparty": str(bout["counterparty_raw"] or "").strip(),
                        "amount": _fmt(_dec(bout["amount"])),
                        "note": "同日同对手方小额（≤1元）一进一出账户验证，自动对冲不入账",
                    }
                )
                break

    out_payment_counts = Counter(
        (str(b["counterparty_raw"] or "").strip(), _dec(b["amount"]))
        for b in bank_rows
        if b["direction"] == "out" and int(b["id"]) not in verify_skip_ids
    )
    ready_input_counts = Counter(
        (str(inv["counterparty_name"] or "").strip(), _dec(inv["total_amount"]))
        for inv in ready_inputs
    )

    tips_rows = [
        b
        for b in bank_rows
        if b["direction"] == "out"
        and int(b["id"]) not in verify_skip_ids
        and not bank_choices.get(int(b["id"]))
        and (
            any(k in str(b["counterparty_raw"] or "") for k in ("国库", "TIPS"))
            or any(k in str(b["raw_summary"] or "") for k in ("社保", "税"))
        )
    ]
    has_exact_social_in_tips = any(
        prior_tpl["social_pay_total"] > ZERO and _dec(b["amount"]) == prior_tpl["social_pay_total"]
        for b in tips_rows
    )

    bank_gl_invalid_rows: list[dict[str, Any]] = []
    bank_unalloc_rows: list[dict[str, Any]] = []
    bank_tips_review_rows: list[dict[str, Any]] = []
    bank_inflow_review_rows: list[dict[str, Any]] = []
    bank_outflow_review_rows: list[dict[str, Any]] = []
    bank_owner_repay_rows: list[dict[str, Any]] = []
    bank_tax_est_rows: list[dict[str, Any]] = []

    has_leaf_1002001 = "1002001" in acc_by_code

    for b in bank_rows:
        bid = int(b["id"])
        if bid in verify_skip_ids:
            continue
        amt = _dec(b["amount"])
        cp = str(b["counterparty_raw"] or "").strip()
        summ = str(b["raw_summary"] or "").strip()
        b_bl = int(b["business_line_id"]) if b.get("business_line_id") is not None else None
        b_proj = int(b["project_id"]) if b.get("project_id") is not None else None
        bank_code = str(b.get("bank_code") or "").strip()

        if not bank_code or (bank_code == "1002" and has_leaf_1002001):
            bank_gl_invalid_rows.append(dict(b))
            continue
        if b_bl is None:
            bank_unalloc_rows.append(dict(b))
            continue

        if bank_choices.get(bid) and b["claim_status"] == "unclaimed":
            if bank_choices[bid] not in acc_by_id:
                raise AppError("ACCOUNT_INVALID", f"流水 #{bid} 指定科目失效", status_code=422)
            code = acc_by_id[bank_choices[bid]][0]
            if b["direction"] == "out" and cp and code != "2202" and any(
                str(i["counterparty_name"] or "").strip() == cp and _dec(i["total_amount"]) == amt
                for i in ready_inputs
            ):
                raise AppError("BANK_MATCH_REVIEW", f"流水 #{bid} 与进项同名同额，请核实后取消指定或选择应付账款，避免重复计费", status_code=409)
            if bank_code == code:
                raise AppError("BANK_ACCOUNT_INVALID", "请核对银行账户与对方科目", status_code=422)
            debit, credit = (bank_code, code) if b["direction"] == "in" else (code, bank_code)
            dims = {"business_line_id": b_bl, "project_id": b_proj, "memo": summ or cp}
            bank_vouchers.append(
                _make_voucher(
                    voucher_key=f"bank_manual_{bid}",
                    rule_key="bank_manual",
                    entry_date=end,
                    description=f"银行流水指定科目 - {cp}",
                    bl_names=bl_names,
                    source_bank_ids=[bid],
                    lines=[
                        {**dims, "code": debit, "debit": amt, "credit": ZERO},
                        {**dims, "code": credit, "debit": ZERO, "credit": amt},
                    ],
                )
            )
            continue

        if b["direction"] == "in" and any(k in (summ + cp) for k in ("结息", "利息")):
            bank_vouchers.append(
                _make_voucher(
                    voucher_key=f"bank_interest_{bid}",
                    rule_key="bank_interest",
                    entry_date=end,
                    description=f"银行结息收入 - {cp or summ}",
                    lines=[
                        {"code": bank_code, "debit": amt, "credit": ZERO, "memo": f"银行结息 {summ}", "business_line_id": b_bl, "project_id": b_proj},
                        {"code": "5603001", "debit": ZERO, "credit": amt, "memo": f"银行利息收入 {summ}", "business_line_id": b_bl, "project_id": b_proj},
                    ],
                    bl_names=bl_names,
                    source_bank_ids=[bid],
                )
            )
            continue

        if any(k in (cp + summ) for k in ("手续费", "账户管理费", "短信费", "年费", "橙E付")):
            if b["direction"] == "in":
                lines = [
                    {"code": bank_code, "debit": amt, "credit": ZERO, "memo": f"冲回手续费 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                    {"code": "5603002", "debit": ZERO, "credit": amt, "memo": f"冲回手续费 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                ]
                desc = f"银行/支付手续费退回 - {cp}"
            else:
                lines = [
                    {"code": "5603002", "debit": amt, "credit": ZERO, "memo": f"银行手续费 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                    {"code": bank_code, "debit": ZERO, "credit": amt, "memo": f"银行手续费 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                ]
                desc = f"银行/支付手续费 - {cp}"
            bank_vouchers.append(
                _make_voucher(
                    voucher_key=f"bank_fee_{bid}",
                    rule_key="bank_fee",
                    entry_date=end,
                    description=desc,
                    lines=lines,
                    bl_names=bl_names,
                    source_bank_ids=[bid],
                )
            )
            continue

        if b["direction"] == "in":
            if any(k in cp for k in PLATFORM_INFLOW_KEYWORDS):
                bank_vouchers.append(
                    _make_voucher(
                        voucher_key=f"bank_in_{bid}",
                        rule_key="bank_inflow",
                        entry_date=end,
                        description=f"电商平台清算回款 - {cp}",
                        lines=[
                            {"code": bank_code, "debit": amt, "credit": ZERO, "memo": f"平台回款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                            {"code": "2203", "debit": ZERO, "credit": amt, "memo": f"平台回款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                        ],
                        bl_names=bl_names,
                        source_bank_ids=[bid],
                    )
                )
            else:
                bank_inflow_review_rows.append(dict(b))
            continue

        if any(k in cp for k in ("国库", "TIPS")) or any(k in summ for k in ("社保", "税")):
            if prior_tpl["social_pay_total"] > ZERO and amt == prior_tpl["social_pay_total"]:
                social_paid_via_bank = True
                bank_vouchers.append(
                    _make_voucher(
                        voucher_key=f"social_pay_{bid}",
                        rule_key="social_pay",
                        entry_date=end,
                        description=f"缴纳社保（银行扣款 #{bid}，沿用 {prior_tpl['source_period']} 单位/个人拆分）",
                        lines=[
                            {"code": "2211002", "debit": prior_tpl["social_pay_unit"], "credit": ZERO, "memo": "缴纳社保-单位", "business_line_id": b_bl, "project_id": b_proj},
                            {"code": "1221005", "debit": prior_tpl["social_pay_personal"], "credit": ZERO, "memo": "缴纳社保-个人代扣", "business_line_id": b_bl, "project_id": b_proj},
                            {"code": bank_code, "debit": ZERO, "credit": amt, "memo": "缴纳社保", "business_line_id": b_bl, "project_id": b_proj},
                        ],
                        bl_names=bl_names,
                        source_bank_ids=[bid],
                    )
                )
            elif ("印花税" in summ) or (has_exact_social_in_tips and len(tips_rows) <= 2 and amt < Decimal("200.00")):
                bank_tax_est_rows.append(dict(b))
                bank_vouchers.append(
                    _make_voucher(
                        voucher_key=f"tax_pay_{bid}",
                        rule_key="tax_pay",
                        entry_date=end,
                        description=f"缴纳税金及附加（TIPS扣款 #{bid}，请核对税票）",
                        lines=[
                            {"code": "5403", "debit": amt, "credit": ZERO, "memo": "缴纳税金及附加", "business_line_id": b_bl, "project_id": b_proj},
                            {"code": bank_code, "debit": ZERO, "credit": amt, "memo": "缴纳税金及附加", "business_line_id": b_bl, "project_id": b_proj},
                        ],
                        bl_names=bl_names,
                        source_bank_ids=[bid],
                    )
                )
            else:
                bank_tips_review_rows.append(dict(b))
            continue

        matched_2241 = related_2241_map.get(cp)
        if matched_2241:
            bank_owner_repay_rows.append(dict(b))
            bank_vouchers.append(
                _make_voucher(
                    voucher_key=f"bank_owner_{bid}",
                    rule_key="bank_owner_repay",
                    entry_date=end,
                    description=f"往来还款/垫付结算 - {cp}（{matched_2241}）",
                    lines=[
                        {"code": matched_2241, "debit": amt, "credit": ZERO, "memo": f"归还往来款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                        {"code": bank_code, "debit": ZERO, "credit": amt, "memo": f"归还往来款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                    ],
                    bl_names=bl_names,
                    source_bank_ids=[bid],
                )
            )
            continue

        pair_key = (cp, amt)
        matched = None
        if cp and out_payment_counts[pair_key] == 1 and ready_input_counts[pair_key] == 1:
            for inv in ready_inputs:
                iid = int(inv["id"])
                if iid in bank_matched_map:
                    continue
                if str(inv["counterparty_name"] or "").strip() == cp and _dec(inv["total_amount"]) == amt:
                    matched = inv
                    break
        if matched:
            bank_matched_map[int(matched["id"])] = (bid, bank_code)
        else:
            bank_outflow_review_rows.append(dict(b))

    if bank_gl_invalid_rows:
        _add_issue(
            "bank_gl_invalid",
            "blocker",
            "基础资料",
            f"银行账户未绑定末级银行科目（影响 {len(bank_gl_invalid_rows)} 笔流水）",
            len(bank_gl_invalid_rows),
            "当前公户绑定了一级科目 1002 或为空，请绑定末级科目（如 1002001 银行存款-农商行）后再试算。",
            "/yct/accounting?tab=accounts",
            "核对科目",
            amount=sum((_dec(x["amount"]) for x in bank_gl_invalid_rows), ZERO),
        )
    if bank_unalloc_rows:
        _add_issue(
            "unallocated_bank_txns",
            "blocker",
            "银行流水",
            f"有 {len(bank_unalloc_rows)} 笔银行流水尚未分配业务线",
            len(bank_unalloc_rows),
            f"流水 ID：{', '.join('#' + str(x['id']) for x in bank_unalloc_rows[:6])}，请先完成业务线归属。",
            "/treasury/bank",
            "前往归属",
            amount=sum((_dec(x["amount"]) for x in bank_unalloc_rows), ZERO),
        )
    if bank_tips_review_rows:
        base_hint = f"（上期社保基数为 ¥{_fmt(prior_tpl['social_pay_total'])}）" if prior_tpl["social_pay_total"] > ZERO else ""
        _add_issue(
            "bank_tips_review",
            "blocker",
            "银行流水",
            f"有 {len(bank_tips_review_rows)} 笔 TIPS/税费社保扣款需确认拆分或税种",
            len(bank_tips_review_rows),
            f"金额与上期社保不一致{base_hint}：" + "；".join(
                f"#{x['id']}（{x['tx_date']} ¥{_fmt(_dec(x['amount']))}）" for x in bank_tips_review_rows[:4]
            ) + "。请核对缴税/社保回单并指定科目，避免误入税金及附加。",
            "/treasury/bank",
            "指定科目",
            amount=sum((_dec(x["amount"]) for x in bank_tips_review_rows), ZERO),
        )
    if bank_inflow_review_rows:
        _add_issue(
            "bank_inflow_review",
            "blocker",
            "银行流水",
            f"有 {len(bank_inflow_review_rows)} 笔非电商平台收款需确认往来性质",
            len(bank_inflow_review_rows),
            "；".join(
                f"#{x['id']} {x['counterparty_raw']}（¥{_fmt(_dec(x['amount']))}）" for x in bank_inflow_review_rows[:4]
            ) + "。请确认是客户预收(2203)、个人借款(2241)还是其他收入并指定科目。",
            "/treasury/bank",
            "确认收款科目",
            amount=sum((_dec(x["amount"]) for x in bank_inflow_review_rows), ZERO),
        )
    if bank_outflow_review_rows:
        _add_issue(
            "bank_outflow_review",
            "blocker",
            "银行流水",
            f"有 {len(bank_outflow_review_rows)} 笔对外付款未匹配当月发票",
            len(bank_outflow_review_rows),
            "；".join(
                f"#{x['id']} {x['counterparty_raw']}（¥{_fmt(_dec(x['amount']))}）" for x in bank_outflow_review_rows[:4]
            ) + "。请确认是预付/付应付货款(2202)、会务预付还是费用支出并指定科目。",
            "/treasury/bank",
            "确认付款科目",
            amount=sum((_dec(x["amount"]) for x in bank_outflow_review_rows), ZERO),
        )
    if bank_owner_repay_rows:
        _add_issue(
            "bank_owner_repay_confirm",
            "confirm",
            "银行流水",
            f"已自动识别 {len(bank_owner_repay_rows)} 笔关联方/法人往来还款（2241）",
            len(bank_owner_repay_rows),
            "；".join(
                f"#{x['id']} {x['counterparty_raw']}（¥{_fmt(_dec(x['amount']))}）" for x in bank_owner_repay_rows[:3]
            ) + "。已按其他应付款冲减生成草稿，请核对是否属实。",
            "/treasury/bank",
            "核对流水",
            amount=sum((_dec(x["amount"]) for x in bank_owner_repay_rows), ZERO),
        )
    if bank_tax_est_rows:
        _add_issue(
            "bank_tax_est_confirm",
            "confirm",
            "银行流水",
            f"已暂估 {len(bank_tax_est_rows)} 笔 TIPS 税款入税金及附加（5403）",
            len(bank_tax_est_rows),
            "；".join(
                f"#{x['id']}（{x['tx_date']} ¥{_fmt(_dec(x['amount']))}）" for x in bank_tax_est_rows[:3]
            ) + "。如实际为增值税/个税/工会经费，请前往银行流水改选对应税费科目。",
            "/treasury/bank",
            "核对税种",
            amount=sum((_dec(x["amount"]) for x in bank_tax_est_rows), ZERO),
        )

    # --- Rule 3: Input Invoice Classification & Grouping (preserving per-project dimensions) ---
    input_vouchers: list[dict[str, Any]] = []
    grouped: dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)

    pending_spec_count = 0
    pending_spec_tax = ZERO
    passenger_deduct_count = 0
    passenger_deduct_tax = ZERO
    fixed_asset_candidates: list[dict[str, Any]] = []
    exhibition_no_project_ids: list[int] = []

    def _vat_account_for_invoice(inv_row: dict[str, Any], cls_row: dict[str, Any], tax_val: Decimal) -> str | None:
        if inv_row.get("tax_status") in {"non_deductible", "void"}:
            return None
        is_spec, is_pass = _is_deductible_invoice(str(inv_row.get("invoice_type") or ""))
        if not ((is_spec or is_pass) and cls_row["allow_vat_deduct"] and tax_val > ZERO):
            return None
        if is_spec and str(inv_row.get("tax_status") or "pending") == "pending" and vat_mode == "defer":
            return "2221020"
        return "222100101"

    for inv in ready_inputs:
        iid = int(inv["id"])
        cls = classified_inputs[iid]
        is_spec, is_pass = _is_deductible_invoice(str(inv.get("invoice_type") or ""))
        tax_tot = _dec(inv["tax_amount"])
        if is_spec and str(inv.get("tax_status") or "pending") == "pending" and cls["allow_vat_deduct"] and tax_tot > ZERO:
            pending_spec_count += 1
            pending_spec_tax += tax_tot
        if is_pass and cls["allow_vat_deduct"] and tax_tot > ZERO:
            passenger_deduct_count += 1
            passenger_deduct_tax += tax_tot
        if cls["category"] == "office" and _dec(inv["amount_excl_tax"]) >= Decimal("2000.00"):
            fixed_asset_candidates.append(inv)
        for piece in parts[iid]:
            bl_name = bl_names.get(int(piece["business_line_id"]), "") if piece.get("business_line_id") is not None else ""
            if "会务" in bl_name and not piece.get("project_id"):
                exhibition_no_project_ids.append(iid)
                break

        if iid in bank_matched_map:
            matched_bid, matched_bank_code = bank_matched_map[iid]
            lines = []
            for piece in parts[iid]:
                i_bl, i_proj = piece["business_line_id"], piece["project_id"]
                net = _dec(piece["amount_excl_tax"])
                tax = _dec(piece["tax_amount"])
                tot = _dec(piece["total_amount"])
                vat_code = _vat_account_for_invoice(piece, cls, tax)
                if vat_code:
                    lines.append({"code": cls["account"], "debit": net, "credit": ZERO, "memo": f"{cls['label']}_{piece['invoice_no']}", "business_line_id": i_bl, "project_id": i_proj})
                    lines.append({"code": vat_code, "debit": tax, "credit": ZERO, "memo": f"{'待认证进项税' if vat_code == '2221020' else '进项税'}_{piece['invoice_no']}", "business_line_id": i_bl, "project_id": i_proj})
                else:
                    lines.append({"code": cls["account"], "debit": tot, "credit": ZERO, "memo": f"{cls['label']}_{piece['invoice_no']}", "business_line_id": i_bl, "project_id": i_proj})
                lines.append({"code": "2202", "debit": ZERO, "credit": tot, "memo": f"应付_{piece['counterparty_name']}", "business_line_id": i_bl, "project_id": i_proj})
                lines.append({"code": "2202", "debit": tot, "credit": ZERO, "memo": f"付_{piece['counterparty_name']}", "business_line_id": i_bl, "project_id": i_proj})
                lines.append({"code": matched_bank_code, "debit": ZERO, "credit": tot, "memo": f"付_{piece['counterparty_name']}", "business_line_id": i_bl, "project_id": i_proj})
            input_vouchers.append(
                _make_voucher(
                    voucher_key=f"input_bank_{iid}",
                    rule_key=f"input_{cls['category']}",
                    entry_date=end,
                    description=f"{cls['label']}_{inv['invoice_no']}（含银行付款核销 {inv['counterparty_name']}）",
                    lines=lines,
                    bl_names=bl_names,
                    source_invoice_ids=[iid],
                    source_bank_ids=[matched_bid],
                )
            )
        else:
            if cls["category"] == "manual_account":
                g_key = ("manual_account", str(cls["manual_code"]))
            elif cls["category"] == "packaging":
                g_key = ("packaging", "专票" if is_spec else "普票")
            elif cls["category"] == "agent_service":
                g_key = ("agent_service", str(inv["counterparty_name"] or "").strip())
            elif cls["category"] == "inventory":
                g_key = ("inventory", _supplier_group_key(str(inv["counterparty_name"] or "")))
            elif cls["category"] == "office":
                g_key = ("office", "all")
            elif cls["category"] == "exhibition_cost":
                g_key = ("exhibition_cost", "all")
            elif cls["category"] == "warehouse_cost":
                g_key = ("warehouse_cost", str(inv["counterparty_name"] or "").strip())
            elif cls["category"] in (
                "it_service",
                "travel",
                "transport",
                "rent",
                "consulting",
                "finance_fee",
                "unmatched_review",
            ):
                g_key = (cls["category"], "all")
            else:
                g_key = ("welfare", "all")
            grouped[g_key].extend((piece, cls) for piece in parts[iid])

    for (cat, subkey), items in sorted(grouped.items()):
        debit_totals: dict[tuple[str, int | None, int | None], Decimal] = defaultdict(Decimal)
        credit_totals: dict[tuple[str, int | None, int | None], Decimal] = defaultdict(Decimal)
        inv_nos: list[str] = []
        src_iids: list[int] = []
        label = items[0][1]["label"]
        for inv, cls in items:
            src_iids.append(int(inv["id"]))
            if str(inv["invoice_no"]) not in inv_nos:
                inv_nos.append(str(inv["invoice_no"]))
            i_bl = int(inv["business_line_id"]) if inv.get("business_line_id") is not None else None
            i_proj = int(inv["project_id"]) if inv.get("project_id") is not None else None
            net = _dec(inv["amount_excl_tax"])
            tax = _dec(inv["tax_amount"])
            tot = _dec(inv["total_amount"])
            vat_code = _vat_account_for_invoice(inv, cls, tax)
            if vat_code:
                debit_totals[(cls["account"], i_bl, i_proj)] += net
                debit_totals[(vat_code, i_bl, i_proj)] += tax
            else:
                debit_totals[(cls["account"], i_bl, i_proj)] += tot
            credit_code = "2202" if cls["credit_mode"] == "ap_only" else "2241001"
            credit_totals[(credit_code, i_bl, i_proj)] += tot

        lines = []
        for (code, bl_id, proj_id), amt in sorted(debit_totals.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)):
            if amt > ZERO:
                if code == "222100101":
                    memo = f"进项税额（{len(inv_nos)}张）"
                elif code == "2221020":
                    memo = f"待认证进项税额（{len(inv_nos)}张）"
                else:
                    memo = f"{label}（{subkey}）"
                lines.append({"code": code, "debit": amt, "credit": ZERO, "memo": memo, "business_line_id": bl_id, "project_id": proj_id})
        for (code, bl_id, proj_id), amt in sorted(credit_totals.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)):
            if amt > ZERO:
                memo = "应付账款" if code == "2202" else "其他应付款-金锋华"
                lines.append({"code": code, "debit": ZERO, "credit": amt, "memo": memo, "business_line_id": bl_id, "project_id": proj_id})

        safe_sub = subkey.replace(" ", "_")[:24]
        input_vouchers.append(
            _make_voucher(
                voucher_key=f"input_{cat}_{safe_sub}",
                rule_key=f"input_{cat}",
                entry_date=end,
                description=f"{label}（{subkey}，{len(inv_nos)}张）_{'_'.join(inv_nos[:2])}",
                lines=lines,
                bl_names=bl_names,
                source_invoice_ids=src_iids,
            )
        )

    if pending_spec_count > 0:
        mode_desc = (
            "当前按【已勾选认证】计入 222100101 进项税额；如尚未在电子税务局勾选认证，可上方切换为【暂挂待认证 2221020】。"
            if vat_mode == "deduct"
            else "当前按【暂挂待认证】计入 2221020 待认证进项税额；完成税局勾选后可切回抵扣。"
        )
        _add_issue(
            "pending_special_vat",
            "confirm",
            "税务与成本",
            f"有 {pending_spec_count} 张增值税专票尚未在系统标记认证（税额 ¥{_fmt(pending_spec_tax)}）",
            pending_spec_count,
            mode_desc,
            "/treasury/invoices-in",
            "查看专票",
            amount=pending_spec_tax,
        )
    if fixed_asset_candidates:
        _add_issue(
            "fixed_asset_review",
            "confirm",
            "进项发票",
            f"有 {len(fixed_asset_candidates)} 张单张≥¥2,000 设备/办公类发票需确认是否入固定资产",
            len(fixed_asset_candidates),
            "；".join(
                f"{x['counterparty_name']}（不含税 ¥{_fmt(_dec(x['amount_excl_tax']))}）" for x in fixed_asset_candidates[:3]
            ) + "。如需资本化入 1601 固定资产，请在进项发票指定科目并同步调整下月折旧。",
            "/treasury/invoices-in",
            "复核资产",
            amount=sum((_dec(x["amount_excl_tax"]) for x in fixed_asset_candidates), ZERO),
        )
    if exhibition_no_project_ids:
        _add_issue(
            "exhibition_missing_project",
            "confirm",
            "发票分类",
            f"有 {len(exhibition_no_project_ids)} 张会务项目发票尚未关联具体会务合同/项目",
            len(exhibition_no_project_ids),
            "已按会务履约成本/差旅正常生成草稿，如需按单场会务核算项目毛利，建议补挂会务项目。",
            "/projects/exhibitions",
            "关联会务项目",
        )

    # --- Rule 4: Output Invoices (preserving per-project and manual account dimensions) ---
    output_vouchers: list[dict[str, Any]] = []
    invoiced_output_total = _dec(db.execute(text("""
        SELECT COALESCE(SUM(base_total_amount),0) FROM invoices
        WHERE entity_id=:entity AND direction='output' AND period_ym=:period
          AND tax_status IS DISTINCT FROM 'void'
    """), {"entity":entity_id,"period":period_ym}).scalar_one())
    posted_pnl = _posted_pnl(db, entity_id, period_ym, prefix)
    dispatch_cost = sum((_dec(r[4]) for r in posted_pnl), ZERO)
    if ready_outputs:
        out_by_dim: dict[tuple[str, int | None, int | None], dict[str, Decimal]] = defaultdict(
            lambda: {"net": ZERO, "tax": ZERO, "tot": ZERO}
        )
        out_iids: list[int] = []
        for o in (piece for invoice in ready_outputs for piece in parts[invoice["id"]]):
            out_iids.append(int(o["id"]))
            o_bl = int(o["business_line_id"]) if o.get("business_line_id") is not None else None
            o_proj = int(o["project_id"]) if o.get("project_id") is not None else None
            o_aid = int(o["accounting_account_id"]) if o.get("accounting_account_id") is not None else None
            if o_aid is not None and o_aid not in acc_by_id:
                raise AppError("ACCOUNT_INVALID", "销项指定科目失效", status_code=422)
            rev_code = acc_by_id[o_aid][0] if (o_aid is not None and o_aid in acc_by_id) else "5001"
            net = _dec(o["amount_excl_tax"])
            tax = _dec(o["tax_amount"])
            tot = _dec(o["total_amount"])
            if net + tax != tot:
                tax = tot - net
            out_by_dim[(rev_code, o_bl, o_proj)]["net"] += net
            out_by_dim[(rev_code, o_bl, o_proj)]["tax"] += tax
            out_by_dim[(rev_code, o_bl, o_proj)]["tot"] += tot

        lines = []
        for (rev_code, bl_id, proj_id), vals in sorted(out_by_dim.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)):
            lines.append({"code": "2203", "debit": vals["tot"], "credit": ZERO, "memo": "销售收入冲减预收", "business_line_id": bl_id, "project_id": proj_id})
            lines.append({"code": rev_code, "debit": ZERO, "credit": vals["net"], "memo": "主营业务收入" if rev_code == "5001" else rev_code, "business_line_id": bl_id, "project_id": proj_id})
            lines.append({"code": "222100105", "debit": ZERO, "credit": vals["tax"], "memo": "应交增值税-销项税额", "business_line_id": bl_id, "project_id": proj_id})

        nos = "_".join(str(o["invoice_no"]) for o in ready_outputs[:3])
        output_vouchers.append(
            _make_voucher(
                voucher_key="output_sales_summary",
                rule_key="output_sales",
                entry_date=end,
                description=f"销项开票收入（{len(ready_outputs)}张）_{nos}",
                lines=lines,
                bl_names=bl_names,
                source_invoice_ids=out_iids,
            )
        )

    month_num = int(period_ym.split("-")[1])
    is_quarter_end = month_num in (3, 6, 9, 12)
    sales_cnt = int((sales_stat or {}).get("cnt") or 0)
    sales_amt = _dec((sales_stat or {}).get("amt") or 0)
    unchecked_sales_cnt = int((sales_stat or {}).get("unchecked_cnt") or 0)
    draft_gr_cnt = int((receipt_stat or {}).get("draft_cnt") or 0)
    draft_gr_cost = _dec((receipt_stat or {}).get("draft_cost") or 0)

    if sales_cnt > 0 or draft_gr_cnt > 0 or is_quarter_end:
        detail_parts = []
        if sales_cnt > 0:
            detail_parts.append(
                f"咖啡销售台账 {sales_cnt} 单（¥{_fmt(sales_amt)}，其中 {unchecked_sales_cnt} 单待核对）"
            )
        else:
            detail_parts.append("本月尚未导入咖啡销售台账")
        if draft_gr_cnt > 0:
            detail_parts.append(f"采购入库单有 {draft_gr_cnt} 张（¥{_fmt(draft_gr_cost)}）仍为草稿未确认")
        detail_parts.append(f"本主体销项含税净额 ¥{_fmt(invoiced_output_total)}（含红字，不含作废）")
        if dispatch_cost:
            detail_parts.append(f"本月出库已结转成本 ¥{_fmt(dispatch_cost)}，请勿重复入账")
        if is_quarter_end:
            detail_parts.append("请核对本季度无票收入和逐月已结转的销售成本，只处理核实后的差额。")
        else:
            detail_parts.append("请核对销售、开票和已入账成本的差额。")
        _add_issue(
            "sales_unbilled_cogs",
            "confirm",
            "税务与成本",
            "季末无票收入与销售成本结转提醒" if is_quarter_end else "销售台账与采购入库核对提醒",
            sales_cnt + draft_gr_cnt,
            "；".join(detail_parts),
            "/coffee/sales",
            "查看销售台账",
            amount=sales_amt if sales_amt > ZERO else draft_gr_cost,
        )

    if month_num == 12:
        _add_issue(
            "year_end_profit_transfer",
            "confirm",
            "期间与关账",
            "12 月年末结转利润分配提醒（3103 -> 3104006）",
            1,
            "完成 12 月全月损益结转后，关账前需补录年末结转凭证，将【3103 本年利润】余额转入【3104006 利润分配-未分配利润】。",
            "/yct/accounting?tab=journals&entry=create",
            "前往制单",
        )

    # --- Rule 5: Recurring Monthly Templates ---
    recurring_vouchers: list[dict[str, Any]] = []
    src_kind_label = "正式总账" if prior_tpl.get("source_kind") == "posted_ledger" else "柠檬云历史"
    tpl_map = [
        ("payroll_accrue", "计提工资"),
        ("payroll_pay", "发放工资"),
        ("social_accrue", "计提社保"),
        ("depreciation", "计提折旧"),
    ]
    tpl_summary_parts: list[str] = []
    for tkey, tlabel in tpl_map:
        tpl_lines = prior_tpl["vouchers"].get(tkey)
        if tpl_lines:
            v = _make_voucher(
                voucher_key=tkey,
                rule_key=tkey,
                entry_date=end,
                description=f"{tlabel}（沿用 {prior_tpl['source_period']} {src_kind_label}模板）",
                lines=tpl_lines,
                bl_names=bl_names,
            )
            v["needs_confirmation"] = True
            recurring_vouchers.append(v)
            tpl_summary_parts.append(f"{tlabel} ¥{v['total_debit']}")

    if recurring_vouchers:
        _add_issue(
            "recurring_template_confirm",
            "confirm",
            "薪酬折旧",
            f"根据 {prior_tpl['source_period']}（{src_kind_label}）发现 {len(recurring_vouchers)} 项待核对事项",
            len(recurring_vouchers),
            "包含：" + "、".join(tpl_summary_parts) + "。请按当月工资表、社保明细或折旧表单独制单，上期金额仅供参考。",
            "/yct/accounting?tab=journals",
            "核对草稿",
        )
    if not social_paid_via_bank and "social_pay" in prior_tpl["vouchers"] and not bank_tips_review_rows:
        _add_issue(
            "social_pay_missing",
            "confirm",
            "薪酬折旧",
            "本月未匹配到银行社保扣款流水",
            1,
            f"上期社保扣款基数为 ¥{_fmt(prior_tpl['social_pay_total'])}，本月未发现对应扣款，请确认是否漏导银行流水或社保已跨月扣缴。",
            "/treasury/bank",
            "核对流水",
            amount=prior_tpl["social_pay_total"],
        )

    all_pre_close = input_vouchers + output_vouchers + bank_vouchers
    blocker_count = sum(1 for x in issues if x["severity"] == "blocker")
    confirm_count = sum(1 for x in issues if x["severity"] == "confirm")
    incomplete = blocker_count > 0 or confirm_count > 0
    readiness_level = "blocked" if blocker_count > 0 else ("confirm" if confirm_count > 0 else "ready")

    # --- Project / Business Line Summary (from pre-closing rule-generated lines) ---
    proj_agg: dict[int | None, dict[str, Decimal]] = defaultdict(
        lambda: {
            "revenue": ZERO,
            "cost": ZERO,
            "expense": ZERO,
            "inventory": ZERO,
            "turnover_material": ZERO,
            "input_vat": ZERO,
        }
    )
    for v in all_pre_close:
        for ln in v["lines"]:
            code = ln["code"]
            bl_id = ln["business_line_id"]
            d = _dec(ln["debit"])
            c = _dec(ln["credit"])
            if code.startswith(("5001", "5051", "5301")):
                proj_agg[bl_id]["revenue"] += c - d
            elif code.startswith(("5401", "5403")):
                proj_agg[bl_id]["cost"] += d - c
            elif code.startswith(("5601", "5602", "5603", "5711")):
                proj_agg[bl_id]["expense"] += d - c
            elif code.startswith("1405"):
                proj_agg[bl_id]["inventory"] += d - c
            elif code.startswith("1411"):
                proj_agg[bl_id]["turnover_material"] += d - c
            elif code in ("222100101", "2221020"):
                proj_agg[bl_id]["input_vat"] += d - c

    project_summary = []
    for bl_id, vals in sorted(proj_agg.items(), key=lambda x: (9999 if x[0] is None else x[0])):
        net_profit = vals["revenue"] - vals["cost"] - vals["expense"]
        project_summary.append(
            {
                "business_line_id": bl_id,
                "business_line_name": bl_names.get(bl_id, "未分配/公共模板") if bl_id is not None else "未分配/公共模板",
                "revenue": _fmt(vals["revenue"]),
                "cost": _fmt(vals["cost"]),
                "expense": _fmt(vals["expense"]),
                "inventory": _fmt(vals["inventory"]),
                "turnover_material": _fmt(vals["turnover_material"]),
                "input_vat": _fmt(vals["input_vat"]),
                "net_profit_impact": _fmt(net_profit),
            }
        )

    # --- Rule 6: Month-End P&L Closing to 3103 (generated whenever blocker_count == 0) ---
    rev_balances, exp_balances = _pnl_totals(posted_pnl, all_pre_close)

    closing_vouchers = []
    for key, label, balances in (("close_revenue", "收入", rev_balances),
                                 ("close_expense", "成本费用", exp_balances)):
        lines = _closing_lines(period_ym, balances, revenue=key == "close_revenue")
        if lines:
            closing_vouchers.append(_make_voucher(
                voucher_key=key, rule_key="close_pnl", entry_date=end,
                description=f"{period_ym} 结转损益（{label}）", lines=lines, bl_names=bl_names,
            ))

    vouchers = all_pre_close if incomplete else all_pre_close + closing_vouchers
    grand_debit = sum((_dec(v["total_debit"]) for v in vouchers), ZERO)
    grand_credit = sum((_dec(v["total_credit"]) for v in vouchers), ZERO)

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "prior_template_period": prior_tpl["source_period"],
        "prior_template_source": prior_tpl.get("source_kind"),
        "vat_pending_mode": vat_mode,
        "readiness_level": readiness_level,
        "blocker_count": blocker_count,
        "confirm_count": confirm_count,
        "voucher_count": len(vouchers),
        "total_debit": _fmt(grand_debit),
        "total_credit": _fmt(grand_credit),
        "incomplete": incomplete,
        "issues": issues,
        "skipped_invoices": skipped_invoices,
        "skipped_bank_txns": skipped_bank_txns,
        "warnings": warnings,
        "stats": {
            "input_total": len(input_all),
            "input_ready": len(ready_inputs),
            "output_total": len(output_all),
            "output_invoiced_net": _fmt(invoiced_output_total),
            "posted_dispatch_cost": _fmt(dispatch_cost),
            "output_ready": len(ready_outputs),
            "bank_total": len(bank_rows),
            "bank_auto": len(bank_vouchers) + len(bank_matched_map) + len(verify_skip_ids),
            "passenger_eticket_deduct_count": passenger_deduct_count,
            "passenger_eticket_deduct_tax": _fmt(passenger_deduct_tax),
            "pending_special_vat_count": pending_spec_count,
            "pending_special_vat_tax": _fmt(pending_spec_tax),
        },
        "project_summary": project_summary,
        "vouchers": vouchers,
    }


def get_todo_summary(db: Session, entity_id: int = 1) -> dict[str, Any]:
    """Return compact pending-issues summary for the earliest open period (for sidebar badge & entry)."""
    open_periods = [
        str(r[0])
        for r in db.execute(
            text(
                """
                SELECT period_ym
                FROM accounting_periods
                WHERE entity_id = :eid AND status = 'open' AND (period_ym >= '2026-10' OR NOT EXISTS (
                    SELECT 1 FROM accounting_periods ap WHERE ap.entity_id = :eid
                    AND ap.entity_id = 1 AND ap.period_ym = '2026-10' AND ap.is_opening))
                ORDER BY period_ym ASC
                """
            ),
            {"eid": entity_id},
        ).fetchall()
    ]
    target_period = open_periods[0] if open_periods else date.today().strftime("%Y-%m")
    preview = preview_monthly_bookkeep(db, entity_id=entity_id, period_ym=target_period)
    return {
        "entity_id": entity_id,
        "period_ym": target_period,
        "open_periods": open_periods,
        "readiness_level": preview["readiness_level"],
        "blocker_count": preview["blocker_count"],
        "confirm_count": preview["confirm_count"],
        "total_issue_count": preview["blocker_count"] + preview["confirm_count"],
        "voucher_count": preview["voucher_count"],
        "top_issues": preview["issues"][:5],
    }


def review_version(preview):
    import hashlib
    import json
    fields = {k: v for k, v in preview.items() if k != "version"}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


def require_ready(preview, version, confirmed):
    issues = preview.get("issues", [])
    blockers = [i["title"] for i in issues if i["severity"] == "blocker"]
    if blockers or preview.get("blocker_count"):
        raise AppError("MISSING_DOCUMENTS", "资料不足，不能做账。请先处理：" + "、".join(blockers), status_code=409)
    if not preview.get("vouchers"):
        raise AppError("NO_DRAFTS", "没有可生成的凭证，请核查期间及单据。", status_code=409)
    if version != review_version(preview):
        raise AppError("STALE_PREVIEW", "资料已变化，请重新体检后再做账。", status_code=409)
    required = {i["key"] for i in issues if i["severity"] == "confirm"}
    if required != set(confirmed or []):
        raise AppError("REVIEW_REQUIRED", "请逐项核实待确认事项，缺资料请先补齐。", status_code=409)


def apply_monthly_bookkeep(
    db: Session,
    entity_id: int,
    period_ym: str,
    actor_user_id: int,
    actor_username: str,
    ip_address: str | None = None,
    rebuild_drafts: bool = False,
    preview_version: str | None = None,
    confirmed_issues: list[str] | None = None,
    vat_pending_mode: str = "deduct",
) -> dict[str, Any]:
    """Idempotently persist rule-generated draft vouchers (with project/business_line dimensions)
    and backfill `journal_entry_id` onto linked invoices and bank_transactions.
    When rebuild_drafts=True, safely deletes existing *draft* rule_bookkeep entries for this period
    (never posted entries) and regenerates them cleanly.
    """
    from app.modules.ledger.service import ensure_period_open
    start, end = _period_bounds(period_ym)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key": f"monthly:{entity_id}:{period_ym}"})
    ensure_period_open(db, entity_id, start)
    for table, column in (("invoices", "issue_date"), ("bank_transactions", "tx_date")):
        db.execute(text(f"SELECT id FROM {table} WHERE entity_id=:eid AND {column} BETWEEN :start AND :end ORDER BY id FOR UPDATE"),
                   {"eid":entity_id, "start":start, "end":end})
    preview = preview_monthly_bookkeep(
        db,
        entity_id=entity_id,
        period_ym=period_ym,
        vat_pending_mode=vat_pending_mode,
    )
    require_ready(preview, preview_version, confirmed_issues)
    if rebuild_drafts and preview.get("incomplete"):
        raise AppError("INCOMPLETE_MONTH", "请先补齐预览中提示的资料，保留现有草稿", status_code=409)
    for key in ("voucher_key", "source_invoice_ids", "source_bank_ids"):
        values = [value for v in preview["vouchers"] for value in ([v[key]] if key == "voucher_key" else v[key])]
        if len(values) != len(set(values)):
            raise AppError("DUPLICATE_SOURCE", "试算存在重复凭证或单据，已停止生成", status_code=409)
    code_to_id: dict[str, int] = {
        str(code).strip(): int(aid)
        for aid, code in db.execute(text("SELECT id, code FROM accounts WHERE is_active")).fetchall()
        if code
    }

    missing_codes: set[str] = set()
    for v in preview["vouchers"]:
        for ln in v["lines"]:
            if ln["code"] not in code_to_id:
                missing_codes.add(ln["code"])
    if missing_codes:
        raise AppError(
            "ACCOUNTS_MISSING",
            f"以下科目在 accounts 表中缺失：{', '.join(sorted(missing_codes))}",
            status_code=422,
        )

    prefix = f"rule_bookkeep_v1:{entity_id}:{period_ym}:"
    existing_rows = db.execute(
        text(
            """
            SELECT id, idempotency_key, status
            FROM journal_entries
            WHERE entity_id = :eid AND starts_with(idempotency_key, :p) FOR UPDATE
            """
        ),
        {"eid": entity_id, "p": prefix},
    ).fetchall()

    rebuilt_deleted = 0
    if rebuild_drafts and not preview["vouchers"]:
        raise AppError("EMPTY_REBUILD", "空试算不能覆盖已有草稿", status_code=409)
    if rebuild_drafts and existing_rows:
        non_draft = [int(eid) for eid, _, st in existing_rows if str(st) != "draft"]
        if non_draft:
            raise AppError(
                "POSTED_CANNOT_REBUILD",
                f"期间 {period_ym} 存在已过账或已冲销的规则凭证（ID: {non_draft}），禁止重建覆盖。",
                status_code=409,
            )
        old_ids = [int(eid) for eid, _, _ in existing_rows]
        db.execute(
            text("UPDATE invoices SET journal_entry_id = NULL, updated_at = now() WHERE entity_id = :eid AND journal_entry_id = ANY(:ids)"),
            {"eid": entity_id, "ids": old_ids},
        )
        db.execute(
            text("UPDATE bank_transactions SET journal_entry_id = NULL, updated_at = now() WHERE entity_id = :eid AND journal_entry_id = ANY(:ids)"),
            {"eid": entity_id, "ids": old_ids},
        )
        db.execute(text("DELETE FROM journal_lines WHERE entry_id = ANY(:ids)"), {"ids": old_ids})
        db.execute(text("DELETE FROM journal_entries WHERE id = ANY(:ids)"), {"ids": old_ids})
        rebuilt_deleted = len(old_ids)
        existing_rows = []

    existing_map: dict[str, tuple[int, str]] = {
        str(k): (int(eid), str(st)) for eid, k, st in existing_rows if k
    }

    if existing_map:
        expected = {prefix + v["voucher_key"]: v for v in preview["vouchers"]}
        actual = defaultdict(list)
        ids = [row[0] for row in existing_map.values()]
        for eid, aid, d, c, bl, proj in db.execute(text("""
            SELECT entry_id, account_id, base_debit, base_credit, business_line_id, project_id
            FROM journal_lines WHERE entry_id=ANY(:ids) ORDER BY entry_id,line_no FOR UPDATE
        """), {"ids":ids}):
            actual[eid].append((aid, _dec(d), _dec(c), bl, proj))
        sources = defaultdict(list)
        for table in ("invoices", "bank_transactions"):
            for eid, sid in db.execute(text(f"SELECT journal_entry_id,id FROM {table} WHERE journal_entry_id=ANY(:ids) ORDER BY id"), {"ids":ids}):
                sources[eid,table].append(sid)
        for key, (eid, status) in existing_map.items():
            v = expected.get(key)
            if (not v or status not in ("draft","posted") or
                    sources[eid,"invoices"] != v["source_invoice_ids"] or
                    sources[eid,"bank_transactions"] != v["source_bank_ids"] or
                    actual[eid] != [(code_to_id[l["code"]], _dec(l["debit"]), _dec(l["credit"]),
                                     l.get("business_line_id"), l.get("project_id")) for l in v["lines"]]):
                raise AppError("STALE_VOUCHER", f"凭证 #{eid} 与试算不一致，请核对后重建草稿，已过账凭证须单独处理", status_code=409)

    created_journals = 0
    skipped_journals = 0
    updated_draft_dimensions = 0
    created_lines = 0
    linked_invoices = 0
    linked_bank_txns = 0

    used_numbers = set(db.execute(text("SELECT entry_no FROM journal_entries WHERE entity_id=:eid AND period_ym=:period"),
                                  {"eid":entity_id,"period":period_ym}).scalars())
    seq = 0
    for v in preview["vouchers"]:
        idem_key = f"{prefix}{v['voucher_key']}"


        if idem_key in existing_map:
            skipped_journals += 1
            continue
        else:
            while True:
                seq += 1
                entry_no = f"RB-{period_ym.replace('-', '')}-{entity_id}-{seq:02d}"
                if entry_no not in used_numbers:
                    break
            entry_id = int(
                db.execute(
                    text(
                        """
                        INSERT INTO journal_entries (
                            entry_no, entity_id, entry_date, period_ym, entry_type,
                            description, source_type, source_id, idempotency_key,
                            status, total_base_debit, total_base_credit, created_by
                        ) VALUES (
                            :entry_no, :entity_id, :entry_date, :period_ym, 'auto',
                            :description, :source_type, :source_id, :idempotency_key,
                            'draft', :total_base_debit, :total_base_credit, :created_by
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "entry_no": entry_no,
                        "entity_id": entity_id,
                        "entry_date": date.fromisoformat(v["entry_date"]),
                        "period_ym": period_ym,
                        "description": f"[规则做账·{period_ym}] {v['description']}"[:500],
                        "source_type": f"rule_bookkeep:{v['rule_key']}",
                        "source_id": v["voucher_key"],
                        "idempotency_key": idem_key,
                        "total_base_debit": _dec(v["total_debit"]),
                        "total_base_credit": _dec(v["total_credit"]),
                        "created_by": actor_user_id,
                    },
                ).scalar_one()
            )
            existing_map[idem_key] = (entry_id, "draft")
            created_journals += 1

            insert_lines = [
                {
                    "entry_id": entry_id,
                    "line_no": idx,
                    "account_id": code_to_id[ln["code"]],
                    "business_line_id": ln.get("business_line_id"),
                    "project_id": ln.get("project_id"),
                    "memo": ln["memo"],
                    "orig_debit": _dec(ln["debit"]),
                    "orig_credit": _dec(ln["credit"]),
                    "base_debit": _dec(ln["debit"]),
                    "base_credit": _dec(ln["credit"]),
                }
                for idx, ln in enumerate(v["lines"], start=1)
            ]
            db.execute(
                text(
                    """
                    INSERT INTO journal_lines (
                        entry_id, line_no, account_id, business_line_id, project_id,
                        memo, currency_code, orig_debit, orig_credit, exchange_rate,
                        base_debit, base_credit
                    ) VALUES (
                        :entry_id, :line_no, :account_id, :business_line_id, :project_id,
                        :memo, 'CNY', :orig_debit, :orig_credit, 1,
                        :base_debit, :base_credit
                    )
                    """
                ),
                insert_lines,
            )
            created_lines += len(insert_lines)

        # Backfill journal_entry_id on source invoices and bank transactions (only where NULL)
        src_iids = v.get("source_invoice_ids") or []
        if src_iids:
            res_inv = db.execute(
                text(
                    """
                    UPDATE invoices
                    SET journal_entry_id = :eid, updated_at = now()
                    WHERE entity_id = :entity_id AND id = ANY(:ids) AND journal_entry_id IS NULL
                    """
                ),
                {"eid": entry_id, "entity_id": entity_id, "ids": src_iids},
            )
            if res_inv.rowcount != len(src_iids):
                raise AppError("SOURCE_CHANGED", "来源单据状态已变化，请刷新试算", status_code=409)
            linked_invoices += int(res_inv.rowcount or 0)

        src_bids = v.get("source_bank_ids") or []
        if src_bids:
            res_bnk = db.execute(
                text(
                    """
                    UPDATE bank_transactions
                    SET journal_entry_id = :eid, updated_at = now()
                    WHERE entity_id = :entity_id AND id = ANY(:ids) AND journal_entry_id IS NULL
                    """
                ),
                {"eid": entry_id, "entity_id": entity_id, "ids": src_bids},
            )
            if res_bnk.rowcount != len(src_bids):
                raise AppError("SOURCE_CHANGED", "来源单据状态已变化，请刷新试算", status_code=409)
            linked_bank_txns += int(res_bnk.rowcount or 0)

    write_audit_log(
        db,
        actor_user_id=actor_user_id,
        actor_username=actor_username,
        action="ledger.monthly_bookkeep_apply",
        after_snapshot={"confirmed_issues": confirmed_issues or [], "preview_version": preview_version,
                        "period": period_ym, "rebuild": rebuild_drafts, "vat_mode": vat_pending_mode},
        resource_type="ledger",
        resource_id=f"{entity_id}:{period_ym}",
        ip_address=ip_address,
    )
    db.commit()

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "total_vouchers": preview["voucher_count"],
        "rebuilt_deleted": rebuilt_deleted,
        "created_journals": created_journals,
        "skipped_journals": skipped_journals,
        "updated_draft_dimensions": updated_draft_dimensions,
        "created_lines": created_lines,
        "linked_invoices": linked_invoices,
        "linked_bank_txns": linked_bank_txns,
        "total_debit": preview["total_debit"],
        "total_credit": preview["total_credit"],
        "warnings": preview["warnings"],
        "skipped_invoices": preview["skipped_invoices"],
    }


def compare_with_lemon_period(db: Session, entity_id: int, period_ym: str) -> dict[str, Any]:
    """Post-hoc read-only account-by-account comparison between WORK-OS rule_bookkeep drafts
    and LemonCloud historical_vouchers for period_ym.
    """
    _period_bounds(period_ym)
    w_rows = db.execute(
        text(
            """
            SELECT a.code, a.name,
                   COALESCE(SUM(jl.base_debit), 0) AS d,
                   COALESCE(SUM(jl.base_credit), 0) AS c
            FROM journal_lines jl
            JOIN journal_entries je ON je.id = jl.entry_id
            JOIN accounts a ON a.id = jl.account_id
            WHERE je.entity_id = :eid
              AND je.period_ym = :p
              AND je.source_type LIKE 'rule_bookkeep:%'
            GROUP BY a.code, a.name
            """
        ),
        {"eid": entity_id, "p": period_ym},
    ).mappings().all()

    w_voucher_count = int(
        db.execute(
            text(
                """
                SELECT COUNT(*) FROM journal_entries
                WHERE entity_id = :eid AND period_ym = :p AND source_type LIKE 'rule_bookkeep:%'
                """
            ),
            {"eid": entity_id, "p": period_ym},
        ).scalar()
        or 0
    )

    h_rows = db.execute(
        text(
            """
            SELECT voucher_no, debit, credit, lines
            FROM historical_vouchers
            WHERE entity_id = :eid AND period_ym = :p
            ORDER BY voucher_no, id
            """
        ),
        {"eid": entity_id, "p": period_ym},
    ).mappings().all()

    w_map: dict[str, dict[str, Any]] = {}
    for r in w_rows:
        w_map[str(r["code"])] = {
            "name": str(r["name"]),
            "d": _dec(r["d"]),
            "c": _dec(r["c"]),
        }

    l_map: dict[str, dict[str, Any]] = defaultdict(lambda: {"name": "", "d": ZERO, "c": ZERO})
    for hr in h_rows:
        for ln in (hr["lines"] or []):
            code = str(ln.get("subject_code") or "").strip()
            if not code:
                continue
            name = str(ln.get("subject_name") or "").strip()
            if name.startswith(code):
                name = name[len(code):].strip()
            l_map[code]["name"] = name or code
            l_map[code]["d"] += _dec(ln.get("debit"))
            l_map[code]["c"] += _dec(ln.get("credit"))

    all_codes = sorted(set(w_map.keys()) | set(l_map.keys()))
    rows = []
    exact_matches = 0
    for code in all_codes:
        wd = w_map[code]["d"] if code in w_map else ZERO
        wc = w_map[code]["c"] if code in w_map else ZERO
        ld = l_map[code]["d"] if code in l_map else ZERO
        lc = l_map[code]["c"] if code in l_map else ZERO
        w_net = wd - wc
        l_net = ld - lc
        diff_d = wd - ld
        diff_c = wc - lc
        net_diff = w_net - l_net
        matched = (diff_d == ZERO and diff_c == ZERO)
        if matched:
            exact_matches += 1
        rows.append(
            {
                "code": code,
                "name": (w_map[code]["name"] if code in w_map else l_map[code]["name"]),
                "workos_debit": _fmt(wd),
                "workos_credit": _fmt(wc),
                "lemon_debit": _fmt(ld),
                "lemon_credit": _fmt(lc),
                "diff_debit": _fmt(diff_d),
                "diff_credit": _fmt(diff_c),
                "net_diff": _fmt(net_diff),
                "status": "match" if matched else "diff",
            }
        )

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "has_lemon_mirror": len(h_rows) > 0,
        "workos_voucher_count": w_voucher_count,
        "lemon_voucher_count": len(h_rows),
        "total_accounts": len(all_codes),
        "exact_match_accounts": exact_matches,
        "match_rate_pct": round((exact_matches / len(all_codes) * 100), 1) if all_codes else 0.0,
        "rows": rows,
    }
