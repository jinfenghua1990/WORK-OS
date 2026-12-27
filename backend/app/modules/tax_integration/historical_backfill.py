"""Read-only reverse-mapping and feature gap analysis from LemonCloud historical vouchers."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.foundation.service import write_audit_log

PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
BIZ_SUBJECT_RE = re.compile(r"^(140[35]|1601|5001|5051|5301|540[12]|560[123]|5711)")
CENT = Decimal("0.01")

JOURNAL_ENTRY_FK_TABLES: tuple[tuple[str, str], ...] = (
    ("invoices", "journal_entry_id"),
    ("bank_transactions", "journal_entry_id"),
    ("journal_entries", "reversed_by_entry_id"),
    ("journal_entries", "reverses_entry_id"),
    ("subledger_items", "journal_entry_id"),
    ("subledger_settlements", "journal_entry_id"),
    ("expense_allocations", "journal_entry_id"),
    ("expense_allocations", "recall_journal_entry_id"),
    ("invoice_tax_events", "journal_entry_id"),
    ("operating_expenses", "journal_entry_id"),
    ("personal_advances", "journal_entry_id"),
    ("tax_reconciliation_periods", "journal_entry_id"),
    ("goods_receipts", "journal_entry_id"),
    ("goods_receipts", "packaging_journal_entry_id"),
    ("inventory_movements", "journal_entry_id"),
    ("stocktakes", "journal_entry_id"),
    ("sales_dispatches", "journal_entry_id"),
    ("bank_tx_allocations", "journal_entry_id"),
)


def next_period_ym(period_ym: str) -> str:
    ym = (period_ym or "").strip()
    if not PERIOD_RE.match(ym):
        raise AppError("INVALID_PERIOD", "会计期间格式须为 YYYY-MM", status_code=422)
    year, month = int(ym[:4]), int(ym[5:7])
    if month == 12:
        return f"{year + 1:04d}-01"
    return f"{year:04d}-{month + 1:02d}"


def _max_allowed_before_period(today: date | None = None) -> str:
    ref = today or date.today()
    return next_period_ym(f"{ref.year:04d}-{ref.month:02d}")


def _validate_before_period(before_period: str | None, *, today: date | None = None) -> str:
    bp = (before_period or "2026-06").strip()
    max_bp = _max_allowed_before_period(today=today)
    if not PERIOD_RE.match(bp) or bp > max_bp:
        raise AppError("INVALID_PERIOD", f"截止期间格式须为有效的 YYYY-MM（不超过 {max_bp}）", status_code=422)
    return bp

# Ordered by classification priority (first matching rule wins).
# Strictly follows 《小企业会计准则》 codes.
CATEGORY_DEFS: list[dict[str, Any]] = [
    {
        "key": "closing_equity",
        "module": "会计中心",
        "label": "期末损益结转与权益",
        "workos_status": "部分覆盖",
        "workos_existing_note": "WORK-OS 已支持期末损益结转预览与 3103 本年利润科目，但 < 2026-06 历史期间尚未生成系统凭证。",
        "gap_note": "缺少实收资本/未分配利润年度结转与跨年权益初始化向导，且历史 3104006 细目未建立。",
    },
    {
        "key": "payroll_social",
        "module": "会计中心",
        "label": "工资社保与工会经费",
        "workos_status": "功能缺失",
        "workos_existing_note": "WORK-OS 暂无工资表、社保/公积金及工会经费计提发放模块。",
        "gap_note": "高频刚需：柠檬云按月计提并发放管理人员工资、社保、个人代扣社保（1221005）及工会经费，需新建薪酬社保模块或模板制证。",
    },
    {
        "key": "fixed_assets",
        "module": "会计中心",
        "label": "固定资产与月度折旧",
        "workos_status": "功能缺失",
        "workos_existing_note": "WORK-OS 暂无固定资产卡片、折旧政策配置及月度自动折旧制证功能。",
        "gap_note": "高频刚需：柠檬云存在 1601 固定资产采购与按月 1602 累计折旧 / 5602007 折旧费凭证，需补齐固定资产与折旧模块。",
    },
    {
        "key": "tax_filing",
        "module": "税务中心",
        "label": "增值税结转、附加税与所得税",
        "workos_status": "部分覆盖",
        "workos_existing_note": "WORK-OS 已有增值税与附加税底稿汇总面板，但无自动计提结转凭证与企业所得税申报底稿。",
        "gap_note": "缺少月末转出未交增值税（222100103→2221002）、城建税等附加税计提、企业所得税计提（2221006）及减免退税政府补助（5301002）。",
    },
    {
        "key": "sales_revenue_cogs",
        "module": "进销存",
        "label": "销售收入与成本结转",
        "workos_status": "部分覆盖",
        "workos_existing_note": "WORK-OS 已有销售订单台账、FIFO 出库成本及进销存汇总表，但缺少无票收入与预收冲减自动联动。",
        "gap_note": "柠檬云大量存在按月汇总无票/平台销售收入（5001）冲减预收账款（2203）及库存现金（1001），并汇总确认主营成本（5401）。",
    },
    {
        "key": "purchase_inventory",
        "module": "进销存",
        "label": "采购入库与库存商品",
        "workos_status": "已覆盖",
        "workos_existing_note": "WORK-OS 已有采购入库单（goods_receipts）及库存流水，支持确认入库与成本核算。",
        "gap_note": "历史 < 2026-06 期间仍需核对暂估入库、次月红冲及与柠檬云 1405 库存商品明细余额的衔接。",
    },
    {
        "key": "invoice_vat",
        "module": "发票中心",
        "label": "进销项税与认证/转出",
        "workos_status": "已覆盖",
        "workos_existing_note": "WORK-OS 已有统一发票池、红冲关联核销及进项税额（222100101）/转出（222100107）科目。",
        "gap_note": "缺少待认证进项税额（2221020）过渡科目及与历史发票认证状态的自动勾稽。",
    },
    {
        "key": "expense_reimbursement",
        "module": "财务中心",
        "label": "个人垫付报销与经营费用",
        "workos_status": "部分覆盖",
        "workos_existing_note": "WORK-OS 已有个人垫付报销单（personal_advances）与经营费用（operating_expenses）模块，但 < 2026-06 记录为空。",
        "gap_note": "需将柠檬云常用管理费用细目（5602002~5602019）与老板垫付往来（2241001 金锋华）建立标准映射并支持批量历史反推录入。",
    },
    {
        "key": "treasury_bank",
        "module": "财务中心",
        "label": "银行收付款与往来核销",
        "workos_status": "部分覆盖",
        "workos_existing_note": "WORK-OS 已有银行流水认领与应收应付账龄分析，但缺少平台钱包（1012001/1221002/1221004）与关联方借款专项核算。",
        "gap_note": "需补充网店资金池、支付宝/京东钱包余额核算以及股东/关联公司借款（1221*/2241*）往来自动匹配规则。",
    },
    {
        "key": "other_adjustment",
        "module": "会计中心",
        "label": "其他手工调整",
        "workos_status": "已覆盖",
        "workos_existing_note": "WORK-OS 支持手工记账凭证录入与审核。",
        "gap_note": "建议为历史导入的特殊调整凭证保留来源凭证号与原始摘要追溯。",
    },
]

CATEGORY_MAP: dict[str, dict[str, Any]] = {c["key"]: c for c in CATEGORY_DEFS}


def _to_dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _fmt(val: Decimal) -> str:
    return f"{val.quantize(CENT):.2f}"


def _clean_subject_name(code: str, raw_name: str) -> str:
    name = raw_name.strip()
    if code and name.startswith(code):
        name = name[len(code):].strip()
    return name or code


def _classify_voucher(lines: list[dict[str, Any]]) -> str:
    codes = set()
    has_1405_debit = False
    for ln in lines:
        code = str(ln.get("subject_code") or "").strip()
        if not code:
            continue
        codes.add(code)
        if code.startswith("1405") and _to_dec(ln.get("debit")) > 0:
            has_1405_debit = True

    if any(c == "3103" or c.startswith("3104") or c.startswith("3001") for c in codes):
        return "closing_equity"
    if any(
        c.startswith("2211")
        or c in {"5602001", "5602013", "5602015", "5602020", "1221005"}
        for c in codes
    ):
        return "payroll_social"
    if any(c.startswith("1601") or c.startswith("1602") or c == "5602007" for c in codes):
        return "fixed_assets"
    if any(
        c in {"222100103", "2221002", "2221006", "2221008", "2221026", "5301002"}
        or c.startswith("5403")
        for c in codes
    ):
        return "tax_filing"
    if any(c.startswith("5001") or c.startswith("5051") or c.startswith("5401") for c in codes):
        return "sales_revenue_cogs"
    if has_1405_debit:
        return "purchase_inventory"
    if any(c in {"222100101", "222100105", "2221020", "222100107"} for c in codes):
        return "invoice_vat"
    if any(c == "2241001" or c.startswith("5602") or c.startswith("5603") for c in codes):
        return "expense_reimbursement"
    if any(
        c.startswith("1002")
        or c.startswith("1001")
        or c.startswith("1012")
        or c.startswith("1122")
        or c.startswith("2202")
        or c.startswith("2203")
        or c.startswith("1221")
        or c.startswith("2241")
        for c in codes
    ):
        return "treasury_bank"
    return "other_adjustment"


def _safe_count(db: Session, sql: str, params: dict[str, Any]) -> int:
    try:
        with db.begin_nested():
            val = db.execute(text(sql), params).scalar()
        return int(val or 0)
    except Exception as exc:
        # A failed query cannot establish that a module contains zero records.
        raise AppError("HISTORICAL_COVERAGE_UNAVAILABLE", "部分模块记录无法核对，请检查数据库结构和权限", status_code=503) from exc


def build_historical_backfill_report(
    db: Session,
    entity_id: int = 1,
    before_period: str = "2026-06",
    period_ym: str | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    bp = (before_period or "2026-06").strip()
    if not PERIOD_RE.match(bp):
        raise AppError("INVALID_PERIOD", "截止期间格式须为 YYYY-MM", status_code=422)
    if period_ym and not PERIOD_RE.match(period_ym.strip()):
        raise AppError("INVALID_PERIOD", "筛选期间格式须为 YYYY-MM", status_code=422)
    if category and category not in CATEGORY_MAP:
        raise AppError("INVALID_CATEGORY", f"未知分类: {category}", status_code=422)

    cutoff_date = f"{bp}-01"

    rows = db.execute(
        text(
            """
            SELECT id, period_ym, voucher_date, voucher_no, debit, credit, lines
            FROM historical_vouchers
            WHERE entity_id = :entity_id AND period_ym < :before_period
            ORDER BY period_ym, voucher_no, id
            """
        ),
        {"entity_id": entity_id, "before_period": bp},
    ).mappings().all()

    cat_vouchers: Counter[str] = Counter()
    cat_lines: Counter[str] = Counter()
    cat_amount: dict[str, Decimal] = defaultdict(Decimal)

    subj_stats: dict[str, dict[str, Any]] = {}
    period_stats: dict[str, dict[str, Any]] = {}
    classified_vouchers: list[dict[str, Any]] = []

    total_debit = Decimal("0")
    total_credit = Decimal("0")

    for r in rows:
        lines = r["lines"] or []
        if not isinstance(lines, list):
            lines = []
        cat_key = _classify_voucher(lines)
        meta = CATEGORY_MAP[cat_key]

        v_debit = _to_dec(r["debit"])
        v_credit = _to_dec(r["credit"])
        total_debit += v_debit
        total_credit += v_credit

        cat_vouchers[cat_key] += 1
        cat_lines[cat_key] += len(lines)
        cat_amount[cat_key] += v_debit

        p_ym = str(r["period_ym"])
        p_entry = period_stats.setdefault(
            p_ym,
            {"period_ym": p_ym, "voucher_count": 0, "total_debit": Decimal("0"), "category_counts": Counter()},
        )
        p_entry["voucher_count"] += 1
        p_entry["total_debit"] += v_debit
        p_entry["category_counts"][cat_key] += 1

        memos: list[str] = []
        subj_labels: list[str] = []
        seen_subjs: set[str] = set()
        for ln in lines:
            code = str(ln.get("subject_code") or "").strip()
            raw_name = str(ln.get("subject_name") or "").strip()
            memo = str(ln.get("memo") or "").strip()
            d_amt = _to_dec(ln.get("debit"))
            c_amt = _to_dec(ln.get("credit"))
            if memo and memo not in memos:
                memos.append(memo)
            if code:
                clean_name = _clean_subject_name(code, raw_name)
                if code not in subj_stats:
                    subj_stats[code] = {
                        "code": code,
                        "name": clean_name,
                        "line_count": 0,
                        "total_debit": Decimal("0"),
                        "total_credit": Decimal("0"),
                    }
                subj_stats[code]["line_count"] += 1
                subj_stats[code]["total_debit"] += d_amt
                subj_stats[code]["total_credit"] += c_amt
                if code not in seen_subjs:
                    seen_subjs.add(code)
                    subj_labels.append(f"{code} {clean_name}")

        classified_vouchers.append(
            {
                "id": int(r["id"]),
                "period_ym": p_ym,
                "voucher_date": str(r["voucher_date"]) if r["voucher_date"] else "",
                "voucher_no": str(r["voucher_no"] or ""),
                "debit": _fmt(v_debit),
                "credit": _fmt(v_credit),
                "category_key": cat_key,
                "category_label": meta["label"],
                "module": meta["module"],
                "summary": "；".join(memos)[:180],
                "subjects": subj_labels,
            }
        )

    # Cross-check existing WORK-OS tables (read-only)
    params_dt = {"entity_id": entity_id, "cutoff": cutoff_date}
    params_ym = {"entity_id": entity_id, "bp": bp}
    existing_counts = {
        "invoices": _safe_count(
            db, "SELECT COUNT(*) FROM invoices WHERE entity_id = :entity_id AND issue_date < :cutoff", params_dt
        ),
        "bank_transactions": _safe_count(
            db, "SELECT COUNT(*) FROM bank_transactions WHERE entity_id = :entity_id AND tx_date < :cutoff", params_dt
        ),
        "sales_order_ledger": _safe_count(
            db, "SELECT COUNT(*) FROM sales_order_ledger WHERE entity_id = :entity_id AND order_date < :cutoff", params_dt
        ),
        "goods_receipts": _safe_count(
            db, "SELECT COUNT(*) FROM goods_receipts WHERE entity_id = :entity_id AND receipt_date < :cutoff", params_dt
        ),
        "journal_entries": _safe_count(
            db, "SELECT COUNT(*) FROM journal_entries WHERE entity_id = :entity_id AND entry_date < :cutoff", params_dt
        ),
        "operating_expenses": _safe_count(
            db, "SELECT COUNT(*) FROM operating_expenses WHERE entity_id = :entity_id AND expense_date < :cutoff", params_dt
        ),
        "personal_advances": _safe_count(
            db, "SELECT COUNT(*) FROM personal_advances WHERE entity_id = :entity_id AND claim_date < :cutoff", params_dt
        ),
        "historical_trial_balances": _safe_count(
            db, "SELECT COUNT(*) FROM historical_trial_balances WHERE entity_id = :entity_id AND period_ym < :bp", params_ym
        ),
    }

    # Global accounts table (no entity_id column)
    existing_codes = {
        str(r[0]).strip()
        for r in db.execute(text("SELECT code FROM accounts")).fetchall()
        if r[0]
    }
    used_codes = set(subj_stats.keys())
    present_codes = sorted(used_codes & existing_codes)
    missing_codes = sorted(used_codes - existing_codes)

    missing_subjects = [
        {
            "code": c,
            "name": subj_stats[c]["name"],
            "line_count": subj_stats[c]["line_count"],
            "total_debit": _fmt(subj_stats[c]["total_debit"]),
            "total_credit": _fmt(subj_stats[c]["total_credit"]),
        }
        for c in sorted(missing_codes, key=lambda x: (-subj_stats[x]["line_count"], x))
    ]

    categories_out = [
        {
            "key": c["key"],
            "module": c["module"],
            "label": c["label"],
            "voucher_count": cat_vouchers[c["key"]],
            "line_count": cat_lines[c["key"]],
            "total_amount": _fmt(cat_amount[c["key"]]),
            "workos_status": c["workos_status"],
            "workos_existing_note": c["workos_existing_note"],
            "gap_note": c["gap_note"],
        }
        for c in CATEGORY_DEFS
    ]

    # Build data-backed prioritized feature gaps
    def _cat_info(key: str) -> tuple[int, Decimal]:
        return cat_vouchers[key], cat_amount[key]

    payroll_cnt, payroll_amt = _cat_info("payroll_social")
    fa_cnt, fa_amt = _cat_info("fixed_assets")
    sales_cnt, sales_amt = _cat_info("sales_revenue_cogs")
    tax_cnt, tax_amt = _cat_info("tax_filing")
    exp_cnt, exp_amt = _cat_info("expense_reimbursement")
    bank_cnt, bank_amt = _cat_info("treasury_bank")
    close_cnt, close_amt = _cat_info("closing_equity")

    feature_gaps = [
        {
            "priority": "P0",
            "title": "柠檬云细目科目体系补齐与映射",
            "module": "会计中心",
            "status": "功能缺失" if missing_codes else "已覆盖",
            "voucher_count": len(rows),
            "amount": _fmt(total_debit),
            "impact": f"<{bp} 历史凭证共使用 {len(used_codes)} 个科目，WORK-OS accounts 已覆盖 {len(present_codes)} 个，缺失 {len(missing_codes)} 个细目科目（如银行/员工/费用/税费三级科目）。",
            "recommendation": "按《小企业会计准则》导入柠檬云细目科目并保留上下级关系与辅助核算映射。",
        },
        {
            "priority": "P0",
            "title": "工资、社保与工会经费模块",
            "module": "会计中心",
            "status": "功能缺失",
            "voucher_count": payroll_cnt,
            "amount": _fmt(payroll_amt),
            "impact": f"涉及 {payroll_cnt} 张凭证、金额 {_fmt(payroll_amt)}，包含管理人员薪酬、单位社保、个人代扣社保（1221005）与工会经费计提发放。",
            "recommendation": "新增薪酬社保月度台账及一键计提/发放自动凭证模板。",
        },
        {
            "priority": "P0",
            "title": "固定资产卡片与月度折旧",
            "module": "会计中心",
            "status": "功能缺失",
            "voucher_count": fa_cnt,
            "amount": _fmt(fa_amt),
            "impact": f"涉及 {fa_cnt} 张凭证、金额 {_fmt(fa_amt)}，包含 1601 固定资产入账与每月 1602/5602007 累计折旧自动计提。",
            "recommendation": "新增固定资产台账、折旧年限/残值率维护及月末自动计提折旧功能。",
        },
        {
            "priority": "P1",
            "title": "历史会计凭证未同步生成（<2026-06）",
            "module": "会计中心",
            "status": "功能缺失" if existing_counts["journal_entries"] == 0 else "部分覆盖",
            "voucher_count": len(rows),
            "amount": _fmt(total_debit),
            "impact": f"柠檬云 <{bp} 共有 {len(rows)} 张已记账凭证，WORK-OS journal_entries 同期仅 {existing_counts['journal_entries']} 张。",
            "recommendation": "在补齐细目科目与期初余额后，支持按期间安全批量导入历史镜像凭证或以期初余额切换建账。",
        },
        {
            "priority": "P1",
            "title": "无票/平台销售收入与预收账款（2203）冲减",
            "module": "进销存",
            "status": "部分覆盖",
            "voucher_count": sales_cnt,
            "amount": _fmt(sales_amt),
            "impact": f"涉及 {sales_cnt} 张凭证、金额 {_fmt(sales_amt)}，真实账套普遍按月汇总收入（5001）并冲减预收账款（2203）或现金（1001）。",
            "recommendation": "打通平台销售订单台账、收款流水（2203）与月末无票收入价税分离凭证生成。",
        },
        {
            "priority": "P1",
            "title": "经营费用与个人垫付报销历史数据缺口",
            "module": "财务中心",
            "status": "部分覆盖",
            "voucher_count": exp_cnt,
            "amount": _fmt(exp_amt),
            "impact": f"涉及 {exp_cnt} 张凭证、金额 {_fmt(exp_amt)}；WORK-OS operating_expenses={existing_counts['operating_expenses']}、personal_advances={existing_counts['personal_advances']}。",
            "recommendation": "补齐费用细目映射（差旅/福利/办公/招待/代理费/交通/信息服务）并支持历史报销反推草稿。",
        },
        {
            "priority": "P1",
            "title": "增值税结转、附加税与企业所得税自动计提",
            "module": "税务中心",
            "status": "部分覆盖",
            "voucher_count": tax_cnt,
            "amount": _fmt(tax_amt),
            "impact": f"涉及 {tax_cnt} 张凭证、金额 {_fmt(tax_amt)}，含未交增值税结转、城建税等附加税、企业所得税计提与政府补助。",
            "recommendation": "在税务底稿基础上增加月末税金计提/结转凭证预览与企业所得税季度申报底稿。",
        },
        {
            "priority": "P2",
            "title": "平台钱包资金与关联方借款往来核算",
            "module": "财务中心",
            "status": "部分覆盖",
            "voucher_count": bank_cnt,
            "amount": _fmt(bank_amt),
            "impact": f"涉及 {bank_cnt} 张凭证、金额 {_fmt(bank_amt)}，涵盖网店/支付宝/京东钱包（1012001/1221002/1221004）及关联公司借款。",
            "recommendation": "扩充资金账户类型支持平台虚拟户，并完善 1221/2241 往来自动认领规则。",
        },
        {
            "priority": "P2",
            "title": "跨年利润分配与实收资本权益结转",
            "module": "会计中心",
            "status": "部分覆盖",
            "voucher_count": close_cnt,
            "amount": _fmt(close_amt),
            "impact": f"涉及 {close_cnt} 张凭证、金额 {_fmt(close_amt)}，涵盖年度 3103 本年利润结转未分配利润及股东实收资本投入。",
            "recommendation": "完善年末损益自动结转至未分配利润及股东资本变动台账。",
        },
    ]

    periods_list = sorted(period_stats.keys())
    periods_out = [
        {
            "period_ym": p,
            "voucher_count": period_stats[p]["voucher_count"],
            "total_debit": _fmt(period_stats[p]["total_debit"]),
            "category_counts": dict(period_stats[p]["category_counts"]),
        }
        for p in periods_list
    ]

    filtered = classified_vouchers
    if period_ym:
        p_filter = period_ym.strip()
        filtered = [v for v in filtered if v["period_ym"] == p_filter]
    if category:
        filtered = [v for v in filtered if v["category_key"] == category]

    total_filtered = len(filtered)
    capped_vouchers = filtered[:200]

    return {
        "summary": {
            "entity_id": entity_id,
            "before_period": bp,
            "period_from": periods_list[0] if periods_list else None,
            "period_to": periods_list[-1] if periods_list else None,
            "period_count": len(periods_list),
            "voucher_count": len(rows),
            "total_debit": _fmt(total_debit),
            "total_credit": _fmt(total_credit),
            "distinct_subject_count": len(used_codes),
            "accounts_present_count": len(present_codes),
            "accounts_missing_count": len(missing_codes),
            "workos_existing_counts": existing_counts,
        },
        "categories": categories_out,
        "feature_gaps": feature_gaps,
        "missing_subjects": missing_subjects,
        "periods": periods_out,
        "vouchers": capped_vouchers,
        "total_filtered": total_filtered,
    }


def _normalize_line_amounts(debit_raw: Any, credit_raw: Any) -> tuple[Decimal, Decimal, bool]:
    """Normalize Chinese red-ink (negative) single-sided entries to non-negative debit/credit.

    Returns (norm_debit, norm_credit, was_flipped).
    """
    debit, credit = _to_dec(debit_raw), _to_dec(credit_raw)
    if not debit.is_finite() or not credit.is_finite() or any(
        value != value.quantize(Decimal("0.0001")) for value in (debit, credit)
    ):
        raise AppError("HISTORICAL_PRECISION", "历史分录金额超出凭证精度", status_code=422)
    d_amt, c_amt = debit, credit
    flipped = False
    if d_amt < 0 and c_amt == 0:
        d_amt, c_amt, flipped = Decimal("0.00"), -d_amt, True
    elif c_amt < 0 and d_amt == 0:
        d_amt, c_amt, flipped = -c_amt, Decimal("0.00"), True
    elif d_amt < 0 or c_amt < 0:
        net = d_amt - c_amt
        flipped = True
        if net >= 0:
            d_amt, c_amt = net, Decimal("0.00")
        else:
            d_amt, c_amt = Decimal("0.00"), -net
    return d_amt, c_amt, flipped


def account_identity_issues(rows, accounts):
    from app.modules.ledger.historical_classification import normalized_subject
    issues = set()
    for row in rows:
        for line in row["lines"] or []:
            code = str(line.get("subject_code") or "").strip()
            name = str(line.get("subject_name") or "").strip()
            account = accounts.get(code)
            if not code or not account or not account[3] or not name or (
                normalized_subject(name, code) != normalized_subject(account[2], code)
            ):
                issues.add(code or "空编码")
    return sorted(issues)


def existing_journal_conflicts(db, entity_id, rows):
    """Check existing idempotent journals against the source, including each line."""
    entries = {}
    for r in db.execute(text("""
        SELECT j.id,j.idempotency_key,l.line_no,a.code,l.base_debit,l.base_credit
        FROM journal_entries j LEFT JOIN journal_lines l ON l.entry_id=j.id
        LEFT JOIN accounts a ON a.id=l.account_id
        WHERE j.entity_id=:entity_id AND j.idempotency_key LIKE 'lemon_hist_v1:%'
    """), {"entity_id": entity_id}):
        lines = entries.setdefault(r.idempotency_key, {})
        if r.line_no is not None:
            lines[r.line_no] = (r.code, r.base_debit, r.base_credit)
    conflicts = []
    for row in rows:
        key = f"lemon_hist_v1:{entity_id}:{row['id']}"
        if key not in entries:
            continue
        expected = {}
        for n, line in enumerate(row["lines"] or [], 1):
            debit, credit, _ = _normalize_line_amounts(line.get("debit"), line.get("credit"))
            expected[n] = (str(line.get("subject_code") or "").strip(), debit, credit)
        if expected != entries[key]:
            conflicts.append({"period": row["period_ym"], "voucher_no": row["voucher_no"]})
    return conflicts


def preview_historical_backfill(db, entity_id, before_period):
    bp = _validate_before_period(before_period)
    rows = db.execute(text("""
        SELECT id, period_ym, voucher_no, lines FROM historical_vouchers
        WHERE entity_id=:entity_id AND period_ym < :bp ORDER BY period_ym,id
    """), {"entity_id": entity_id, "bp": bp}).mappings().all()
    accounts = {str(r[1]).strip(): r for r in db.execute(
        text("SELECT id,code,name,is_active FROM accounts")).fetchall() if r[1]}
    issues = account_identity_issues(rows, accounts)
    existing = set(db.scalars(text("""
        SELECT idempotency_key FROM journal_entries WHERE entity_id=:entity_id
        AND idempotency_key LIKE 'lemon_hist_v1:%'
    """), {"entity_id": entity_id}))
    conflicts = existing_journal_conflicts(db, entity_id, rows)
    unbalanced, red_lines, already = [], 0, 0
    for row in rows:
        already += f"lemon_hist_v1:{entity_id}:{row['id']}" in existing
        pairs = [_normalize_line_amounts(l.get("debit"), l.get("credit")) for l in row["lines"]]
        red_lines += sum(p[2] for p in pairs)
        if not pairs or sum((p[0] for p in pairs), Decimal(0)) != sum((p[1] for p in pairs), Decimal(0)):
            unbalanced.append({"period": row["period_ym"], "voucher_no": row["voucher_no"]})
    return {"entity_id": entity_id, "before_period": bp, "vouchers": len(rows),
            "existing": already, "new_drafts": len(rows) - already, "red_lines": red_lines,
            "account_issues": issues, "unbalanced": unbalanced, "existing_conflicts": conflicts,
            "ready": not issues and not unbalanced and not conflicts}


def apply_historical_backfill(
    db: Session,
    entity_id: int,
    before_period: str,
    actor_user_id: int,
    actor_username: str,
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Backfill draft journals only. Expense claims require independent source documents."""
    from app.modules.ledger.archive_cutover import enabled
    if enabled(db, entity_id):
        raise AppError("ARCHIVED_PERIOD", "历史账已归档，禁止再次迁移或清除草稿", status_code=409)
    bp = _validate_before_period(before_period)

    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key": f"historical-journal-backfill:{entity_id}"})

    accounts = {str(row[1]).strip(): row for row in db.execute(
        text("SELECT id, code, name, is_active FROM accounts")).fetchall() if row[1]}
    code_to_id = {code: int(row[0]) for code, row in accounts.items()}

    rows = db.execute(
        text(
            """
            SELECT id, period_ym, voucher_date, voucher_no, debit, credit, lines
            FROM historical_vouchers
            WHERE entity_id = :entity_id AND period_ym < :before_period
            ORDER BY period_ym, voucher_no, id
            """
        ),
        {"entity_id": entity_id, "before_period": bp},
    ).mappings().all()

    conflicts = existing_journal_conflicts(db, entity_id, rows)
    if conflicts:
        raise AppError("HISTORICAL_JOURNAL_CONFLICT", "已有反推凭证与来源分录不一致，请先核对", status_code=409)

    # Code, name and active status must agree before any draft is written.
    missing_codes = account_identity_issues(rows, accounts)
    if missing_codes:
        raise AppError(
            "ACCOUNTS_MISSING",
            f"以下历史科目缺失、停用或名称不一致：{', '.join(missing_codes)}",
            status_code=422,
        )

    existing_idem_keys: set[str] = {
        str(k)
        for (k,) in db.execute(
            text(
                """
                SELECT idempotency_key
                FROM journal_entries
                WHERE entity_id = :entity_id AND idempotency_key LIKE 'lemon_hist_v1:%'
                """
            ),
            {"entity_id": entity_id},
        ).fetchall()
        if k
    }

    created_journals = 0
    skipped_journals = 0
    created_lines = 0
    created_expenses = 0
    skipped_expenses = 0
    flipped_lines = 0

    lines_to_insert: list[dict[str, Any]] = []

    for r in rows:
        hv_id = int(r["id"])
        p_ym = str(r["period_ym"])
        v_date = r["voucher_date"]
        v_no = str(r["voucher_no"] or "")
        raw_lines = r["lines"] if isinstance(r["lines"], list) else []

        cat_key = _classify_voucher(raw_lines)
        meta = CATEGORY_MAP[cat_key]
        idem_key = f"lemon_hist_v1:{entity_id}:{hv_id}"

        if idem_key in existing_idem_keys:
            skipped_journals += 1
            continue

        norm_lines: list[dict[str, Any]] = []
        memos: list[str] = []
        sum_debit = Decimal("0.00")
        sum_credit = Decimal("0.00")
        for idx, ln in enumerate(raw_lines, start=1):
            code = str(ln.get("subject_code") or "").strip()
            if not code:
                continue
            d_amt, c_amt, was_flipped = _normalize_line_amounts(ln.get("debit"), ln.get("credit"))
            if was_flipped:
                flipped_lines += 1
            memo = str(ln.get("memo") or "").strip()
            if memo and memo not in memos:
                memos.append(memo)
            line_memo = f"{memo} [红字转正]".strip() if was_flipped else memo
            sum_debit += d_amt
            sum_credit += c_amt
            norm_lines.append(
                {
                    "line_no": idx,
                    "code": code,
                    "account_id": code_to_id[code],
                    "memo": line_memo[:255],
                    "raw_memo": memo,
                    "d_amt": d_amt,
                    "c_amt": c_amt,
                }
            )

        if not norm_lines or sum_debit != sum_credit:
            raise AppError("HISTORICAL_UNBALANCED", f"历史凭证 {v_no} 借贷不平，未写入", status_code=422)
        summary_text = "；".join(memos)
        desc = f"[柠檬云反推·{meta['module']}·{meta['label']}] {v_no} {summary_text}".strip()[:500]
        entry_no = f"LM-{p_ym.replace('-', '')}-{hv_id}"

        entry_id = int(
            db.execute(
                text(
                    """
                    INSERT INTO journal_entries (
                        entry_no, entity_id, entry_date, period_ym, entry_type,
                        description, source_type, source_id, idempotency_key,
                        status, total_base_debit, total_base_credit, created_by
                    ) VALUES (
                        :entry_no, :entity_id, :entry_date, :period_ym, 'manual',
                        :description, :source_type, :source_id, :idempotency_key,
                        'draft', :total_base_debit, :total_base_credit, :created_by
                    )
                    RETURNING id
                    """
                ),
                {
                    "entry_no": entry_no,
                    "entity_id": entity_id,
                    "entry_date": v_date,
                    "period_ym": p_ym,
                    "description": desc,
                    "source_type": f"lemon_backfill:{cat_key}",
                    "source_id": str(hv_id),
                    "idempotency_key": idem_key,
                    "total_base_debit": sum_debit,
                    "total_base_credit": sum_credit,
                    "created_by": actor_user_id,
                },
            ).scalar_one()
        )
        existing_idem_keys.add(idem_key)
        created_journals += 1

        for nl in norm_lines:
            lines_to_insert.append(
                {
                    "entry_id": entry_id,
                    "line_no": nl["line_no"],
                    "account_id": nl["account_id"],
                    "memo": nl["memo"],
                    "orig_debit": nl["d_amt"],
                    "orig_credit": nl["c_amt"],
                    "base_debit": nl["d_amt"],
                    "base_credit": nl["c_amt"],
                }
            )
    if lines_to_insert:
        db.execute(
            text(
                """
                INSERT INTO journal_lines (
                    entry_id, line_no, account_id, memo, currency_code,
                    orig_debit, orig_credit, exchange_rate, base_debit, base_credit
                ) VALUES (
                    :entry_id, :line_no, :account_id, :memo, 'CNY',
                    :orig_debit, :orig_credit, 1, :base_debit, :base_credit
                )
                """
            ),
            lines_to_insert,
        )
        created_lines = len(lines_to_insert)

    write_audit_log(
        db,
        actor_user_id=actor_user_id,
        actor_username=actor_username,
        action="tax.historical_backfill_apply",
        resource_type="tax_integration",
        resource_id=f"{entity_id}:{bp}",
        ip_address=ip_address,
    )
    db.commit()

    return {
        "entity_id": entity_id,
        "before_period": bp,
        "total_vouchers": len(rows),
        "created_journals": created_journals,
        "skipped_journals": skipped_journals,
        "created_lines": created_lines,
        "flipped_red_lines": flipped_lines,
        "created_expenses": created_expenses,
        "skipped_expenses": skipped_expenses,
    }


UNLINKABLE_RULE_BOOKKEEP_FKS = frozenset(
    {
        "invoices.journal_entry_id",
        "bank_transactions.journal_entry_id",
    }
)


def inspect_rule_bookkeep_drafts(
    db: Session,
    entity_id: int,
    through_period: str,
) -> dict[str, Any]:
    tp = (through_period or "").strip()
    if not PERIOD_RE.match(tp):
        raise AppError("INVALID_PERIOD", "截止期间格式须为 YYYY-MM", status_code=422)

    rows = db.execute(
        text(
            """
            SELECT id, entry_no, period_ym, status, source_type
            FROM journal_entries
            WHERE entity_id = :entity_id
              AND source_type LIKE 'rule_bookkeep:%'
              AND period_ym <= :through_period
            ORDER BY period_ym, id
            """
        ),
        {"entity_id": entity_id, "through_period": tp},
    ).mappings().all()

    by_status: Counter[str] = Counter(str(r["status"]) for r in rows)
    draft_ids = [int(r["id"]) for r in rows if r["status"] == "draft"]
    entry_nos = [str(r["entry_no"]) for r in rows if r["status"] == "draft"]
    non_draft_entries = [
        {"id": int(r["id"]), "entry_no": str(r["entry_no"]), "period_ym": str(r["period_ym"]), "status": str(r["status"])}
        for r in rows
        if r["status"] != "draft"
    ]

    fk_counts: dict[str, int] = {}
    if draft_ids:
        for table_name, col_name in JOURNAL_ENTRY_FK_TABLES:
            cnt = int(
                db.execute(
                    text(f"SELECT COUNT(*) FROM {table_name} WHERE {col_name} = ANY(:ids)"),
                    {"ids": draft_ids},
                ).scalar()
                or 0
            )
            if cnt > 0:
                fk_counts[f"{table_name}.{col_name}"] = cnt

    return {
        "entity_id": entity_id,
        "through_period": tp,
        "total": len(rows),
        "by_status": dict(by_status),
        "draft_ids": draft_ids,
        "draft_entry_nos": entry_nos,
        "non_draft_entries": non_draft_entries,
        "fk_counts": fk_counts,
    }


def remove_rule_bookkeep_drafts(
    db: Session,
    entity_id: int,
    through_period: str,
    actor: Any,
) -> dict[str, Any]:
    """Delete superseded rule_bookkeep draft journals <= through_period and unlink invoices/bank_transactions."""
    from app.modules.ledger.archive_cutover import enabled
    if enabled(db, entity_id):
        raise AppError("ARCHIVED_PERIOD", "历史账已归档，禁止再次迁移或清除草稿", status_code=409)
    tp = (through_period or "").strip()
    if not PERIOD_RE.match(tp):
        raise AppError("INVALID_PERIOD", "截止期间格式须为 YYYY-MM", status_code=422)

    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"historical-journal-backfill:{entity_id}"},
    )

    info = inspect_rule_bookkeep_drafts(db, entity_id, tp)
    if info["non_draft_entries"]:
        raise AppError(
            "RULE_BOOKKEEP_NOT_DRAFT",
            f"存在 {len(info['non_draft_entries'])} 张非草稿状态的 rule_bookkeep 凭证，拒绝删除",
            status_code=409,
        )

    unexpected_fks = {
        k: v for k, v in info["fk_counts"].items() if k not in UNLINKABLE_RULE_BOOKKEEP_FKS and v > 0
    }
    if unexpected_fks:
        raise AppError(
            "RULE_BOOKKEEP_UNEXPECTED_FK",
            f"除发票与银行流水外仍有其他业务表引用 rule_bookkeep 草稿凭证，拒绝自动删除：{unexpected_fks}",
            status_code=409,
        )

    draft_ids: list[int] = info["draft_ids"]
    if not draft_ids:
        return {
            "entity_id": entity_id,
            "through_period": tp,
            "deleted_journals": 0,
            "unlinked_invoices": 0,
            "unlinked_bank_transactions": 0,
            "fk_counts": {},
        }

    unlinked_invoice_ids = [
        int(r[0])
        for r in db.execute(
            text(
                """
                UPDATE invoices
                SET journal_entry_id = NULL
                WHERE entity_id = :entity_id AND journal_entry_id = ANY(:ids)
                RETURNING id
                """
            ),
            {"entity_id": entity_id, "ids": draft_ids},
        ).fetchall()
    ]

    unlinked_bank_tx_ids = [
        int(r[0])
        for r in db.execute(
            text(
                """
                UPDATE bank_transactions
                SET journal_entry_id = NULL
                WHERE entity_id = :entity_id AND journal_entry_id = ANY(:ids)
                RETURNING id
                """
            ),
            {"entity_id": entity_id, "ids": draft_ids},
        ).fetchall()
    ]

    deleted_rows = db.execute(
        text(
            """
            DELETE FROM journal_entries
            WHERE entity_id = :entity_id
              AND id = ANY(:ids)
              AND status = 'draft'
              AND source_type LIKE 'rule_bookkeep:%'
            RETURNING id, entry_no
            """
        ),
        {"entity_id": entity_id, "ids": draft_ids},
    ).mappings().all()

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="ledger.rule_draft_superseded",
        resource_type="ledger_migration",
        resource_id=f"{entity_id}:{tp}",
        before_snapshot={
            "deleted_entry_ids": [int(r["id"]) for r in deleted_rows],
            "deleted_entry_nos": [str(r["entry_no"]) for r in deleted_rows],
            "unlinked_invoice_ids": unlinked_invoice_ids,
            "unlinked_bank_tx_ids": unlinked_bank_tx_ids,
        },
        after_snapshot={
            "deleted_journals": len(deleted_rows),
            "unlinked_invoices": len(unlinked_invoice_ids),
            "unlinked_bank_transactions": len(unlinked_bank_tx_ids),
        },
        ip_address=getattr(actor, "ip_address", None),
    )
    db.commit()

    return {
        "entity_id": entity_id,
        "through_period": tp,
        "deleted_journals": len(deleted_rows),
        "unlinked_invoices": len(unlinked_invoice_ids),
        "unlinked_invoice_ids": unlinked_invoice_ids,
        "unlinked_bank_transactions": len(unlinked_bank_tx_ids),
        "unlinked_bank_tx_ids": unlinked_bank_tx_ids,
        "fk_counts": info["fk_counts"],
    }


def post_lemon_migration(
    db: Session,
    entity_id: int,
    through_period: str,
    actor: Any,
    note: str = "用户2026-12-21授权：柠檬云已审核凭证原样迁移为正式凭证，免双人审批",
) -> dict[str, Any]:
    """Post all draft LemonCloud backfill journals <= through_period in a single transaction."""
    from app.modules.ledger import service as ledger_service
    from app.modules.ledger.models import AccountingPeriod, JournalEntry

    from app.modules.ledger.archive_cutover import enabled
    if enabled(db, entity_id):
        raise AppError("ARCHIVED_PERIOD", "历史账已归档，禁止再次迁移或清除草稿", status_code=409)
    tp = (through_period or "").strip()
    if not PERIOD_RE.match(tp):
        raise AppError("INVALID_PERIOD", "截止期间格式须为 YYYY-MM", status_code=422)

    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"lemon-migration-post:{entity_id}"},
    )

    entries = (
        db.scalars(
            select(JournalEntry)
            .where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.idempotency_key.like("lemon_hist_v1:%"),
                JournalEntry.status == "draft",
                JournalEntry.period_ym <= tp,
            )
            .order_by(JournalEntry.period_ym, JournalEntry.entry_date, JournalEntry.id)
            .with_for_update()
        )
        .all()
    )

    needed_periods: set[str] = set()
    for entry in entries:
        if getattr(entry, "period_ym", None):
            needed_periods.add(str(entry.period_ym))
        entry_date = getattr(entry, "entry_date", None)
        if entry_date is not None and hasattr(entry_date, "strftime"):
            needed_periods.add(entry_date.strftime("%Y-%m"))

    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")
    periods_seen: set[str] = set()
    created_periods: list[str] = []
    try:
        if needed_periods:
            existing_periods = {
                str(r[0])
                for r in db.execute(
                    text(
                        """
                        SELECT period_ym
                        FROM accounting_periods
                        WHERE entity_id = :entity_id AND period_ym = ANY(:periods)
                        """
                    ),
                    {"entity_id": entity_id, "periods": sorted(needed_periods)},
                ).fetchall()
            }
            missing_periods = sorted(needed_periods - existing_periods)
            for ym in missing_periods:
                db.add(
                    AccountingPeriod(
                        entity_id=entity_id,
                        period_ym=ym,
                        status="open",
                        is_opening=False,
                        created_by=actor.id,
                    )
                )
            if missing_periods:
                db.flush()
                created_periods = missing_periods

        for entry in entries:
            posted = ledger_service._post_journal_entry_internal(db, entry, actor)
            total_debit += _to_dec(posted.total_base_debit)
            total_credit += _to_dec(posted.total_base_credit)
            periods_seen.add(str(posted.period_ym))

        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="ledger.lemon_migration_post",
            resource_type="ledger_migration",
            resource_id=f"{entity_id}:{tp}",
            after_snapshot={
                "posted_count": len(entries),
                "total_base_debit": _fmt(total_debit),
                "total_base_credit": _fmt(total_credit),
                "periods": sorted(periods_seen),
                "created_periods": created_periods,
                "note": note,
            },
            ip_address=getattr(actor, "ip_address", None),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "entity_id": entity_id,
        "through_period": tp,
        "posted_count": len(entries),
        "total_base_debit": _fmt(total_debit),
        "total_base_credit": _fmt(total_credit),
        "periods": sorted(periods_seen),
        "created_periods": created_periods,
    }


def link_invoices_to_lemon_journals(
    db: Session,
    entity_id: int,
    through_period: str,
    actor: Any,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Link Category A (exact single) and Category B (exact non-inferred group) invoices to LemonCloud journals."""
    from app.modules.foundation.models import Entity
    from app.modules.ledger.historical_subject_snapshot import read_subject_snapshot

    tp = (through_period or "").strip()
    if not PERIOD_RE.match(tp):
        raise AppError("INVALID_PERIOD", "截止期间格式须为 YYYY-MM", status_code=422)

    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", f"主体 {entity_id} 不存在", status_code=404)

    snapshot = read_subject_snapshot(entity_id, entity.name, db=db)
    if not snapshot:
        raise AppError("SUBJECT_SNAPSHOT_MISSING", "未找到历史科目快照，无法关联发票与凭证", status_code=404)

    # Index historical_vouchers -> journal_entries
    hv_rows = db.execute(
        text(
            """
            SELECT hv.id AS hv_id,
                   hv.period_ym,
                   hv.voucher_no,
                   hv.source_header->>'凭证ID' AS cloud_vid,
                   je.id AS je_id,
                   je.entry_no,
                   je.status AS je_status
            FROM historical_vouchers hv
            LEFT JOIN journal_entries je
              ON je.entity_id = hv.entity_id
             AND je.idempotency_key = ('lemon_hist_v1:' || hv.entity_id::text || ':' || hv.id::text)
            WHERE hv.entity_id = :entity_id
              AND hv.period_ym <= :through_period
            """
        ),
        {"entity_id": entity_id, "through_period": tp},
    ).mappings().all()

    by_hv_id: dict[int, dict[str, Any]] = {}
    by_period_vno: dict[tuple[str, str], dict[str, Any]] = {}
    by_period_cid: dict[tuple[str, str], dict[str, Any]] = {}
    for r in hv_rows:
        item = dict(r)
        by_hv_id[int(r["hv_id"])] = item
        p_ym = str(r["period_ym"] or "").strip()
        v_no = str(r["voucher_no"] or "").strip()
        c_vid = str(r["cloud_vid"] or "").strip()
        if p_ym and v_no:
            by_period_vno[(p_ym, v_no)] = item
        if p_ym and c_vid:
            by_period_cid[(p_ym, c_vid)] = item

    inv_rows = db.execute(
        text(
            """
            SELECT id, entity_id, invoice_no, direction, issue_date, total_amount,
                   tax_status, journal_entry_id
            FROM invoices
            WHERE entity_id = :entity_id
            """
        ),
        {"entity_id": entity_id},
    ).mappings().all()
    inv_by_id = {int(r["id"]): dict(r) for r in inv_rows}

    to_link: list[tuple[int, int, str, str]] = []  # (invoice_id, je_id, cat, entry_no)
    counts = {
        "linked_A": 0,
        "linked_B": 0,
        "already_linked": 0,
        "unmatched_or_not_AB": 0,
        "unresolved_voucher": 0,
        "out_of_cutover": 0,
    }

    for r in snapshot.get("invoices") or []:
        local_id = r.get("local_id")
        if local_id is None:
            counts["unmatched_or_not_AB"] += 1
            continue
        inv = inv_by_id.get(int(local_id))
        if not inv:
            counts["unmatched_or_not_AB"] += 1
            continue
        if (inv["invoice_no"], inv["direction"]) != (r.get("number"), r.get("direction")):
            counts["unmatched_or_not_AB"] += 1
            continue
        if inv["tax_status"] == "void":
            counts["unmatched_or_not_AB"] += 1
            continue
        if inv["journal_entry_id"] is not None:
            counts["already_linked"] += 1
            continue

        lc = r.get("line_comparison") or {}
        if lc.get("cloud_only") or lc.get("local_only"):
            counts["unmatched_or_not_AB"] += 1
            continue

        cat_key: str | None = None
        hv_target: dict[str, Any] | None = None
        target_period: str | None = None

        subs = r.get("subjects") or []
        grp = r.get("group_match")
        if subs:
            biz = sorted(
                {
                    str(l.get("subject_code") or "").strip()
                    for l in subs
                    if BIZ_SUBJECT_RE.match(str(l.get("subject_code") or "").strip())
                }
            )
            same_total = abs(
                _to_dec(str(r.get("total", 0)).replace(",", "")) - _to_dec(inv["total_amount"])
            ) < Decimal("0.01")
            vc = r.get("voucher_context") or []
            if len(biz) == 1 and same_total and len(vc) == 1:
                cat_key = "A"
                p_ym = str(vc[0].get("period") or "").strip()
                v_no = str(vc[0].get("number") or "").strip()
                c_vid = str(r.get("cloud_voucher_id") or "").strip()
                target_period = p_ym
                if p_ym > tp:
                    counts["out_of_cutover"] += 1
                    continue
                cand = by_period_vno.get((p_ym, v_no))
                if cand and c_vid and cand.get("cloud_vid") and str(cand["cloud_vid"]) != c_vid:
                    cand = by_period_cid.get((p_ym, c_vid))
                elif not cand and c_vid:
                    cand = by_period_cid.get((p_ym, c_vid))
                hv_target = cand
        elif grp and "推断" not in str(grp.get("status") or ""):
            cat_key = "B"
            p_ym = str(grp.get("period") or "").strip()
            v_no = str(grp.get("voucher_no") or "").strip()
            g_vid = grp.get("voucher_id")
            target_period = p_ym
            if p_ym > tp:
                counts["out_of_cutover"] += 1
                continue
            cand = None
            if g_vid is not None:
                c0 = by_hv_id.get(int(g_vid))
                if c0 and c0["period_ym"] == p_ym and (not v_no or c0["voucher_no"] == v_no):
                    cand = c0
            if not cand and p_ym and v_no:
                cand = by_period_vno.get((p_ym, v_no))
            hv_target = cand

        if not cat_key:
            counts["unmatched_or_not_AB"] += 1
            continue
        if not hv_target or not target_period:
            counts["unresolved_voucher"] += 1
            continue

        if dry_run:
            counts[f"linked_{cat_key}"] += 1
            to_link.append((int(inv["id"]), int(hv_target["je_id"] or 0), cat_key, str(hv_target.get("entry_no") or f"LM-{hv_target['hv_id']}")))
        else:
            if not hv_target.get("je_id") or hv_target.get("je_status") != "posted":
                counts["unresolved_voucher"] += 1
                continue
            counts[f"linked_{cat_key}"] += 1
            to_link.append((int(inv["id"]), int(hv_target["je_id"]), cat_key, str(hv_target["entry_no"])))

    # Bank transactions in snapshot are heuristic candidates ("候选待复核"), never auto-linked unless confirmed exact.
    btxs = snapshot.get("bank_transactions") or []
    bank_candidate_skipped = sum(1 for b in btxs if b.get("references"))
    bank_unmatched = len(btxs) - bank_candidate_skipped

    written = 0
    if not dry_run and to_link:
        for inv_id, je_id, cat_key, entry_no in to_link:
            res = db.execute(
                text(
                    """
                    UPDATE invoices
                    SET journal_entry_id = :je_id
                    WHERE id = :inv_id AND entity_id = :entity_id AND journal_entry_id IS NULL
                    """
                ),
                {"je_id": je_id, "inv_id": inv_id, "entity_id": entity_id},
            )
            if res.rowcount:
                written += 1
                write_audit_log(
                    db,
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    action="treasury.voucher_link",
                    resource_type="invoice",
                    resource_id=inv_id,
                    after_snapshot={"journal_entry_id": je_id, "entry_no": entry_no, "category": cat_key},
                    ip_address=getattr(actor, "ip_address", None),
                )
        db.commit()

    return {
        "entity_id": entity_id,
        "through_period": tp,
        "dry_run": dry_run,
        "linked_total": len(to_link) if dry_run else written,
        **counts,
        "bank_linked": 0,
        "bank_candidate_skipped": bank_candidate_skipped,
        "bank_unmatched": bank_unmatched,
    }


def lock_migrated_periods(
    db: Session,
    entity_id: int,
    through_period: str,
    actor: Any,
) -> dict[str, Any]:
    """Close and lock all accounting_periods <= through_period after verifying zero draft journals."""
    tp = (through_period or "").strip()
    if not PERIOD_RE.match(tp):
        raise AppError("INVALID_PERIOD", "截止期间格式须为 YYYY-MM", status_code=422)

    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"lemon-migration-lock:{entity_id}"},
    )

    remaining_drafts = int(
        db.execute(
            text(
                """
                SELECT COUNT(*)
                FROM journal_entries
                WHERE entity_id = :entity_id
                  AND period_ym <= :through_period
                  AND status = 'draft'
                """
            ),
            {"entity_id": entity_id, "through_period": tp},
        ).scalar()
        or 0
    )
    if remaining_drafts > 0:
        raise AppError(
            "PERIOD_LOCK_DRAFT_REMAINING",
            f"截至 {tp} 仍有 {remaining_drafts} 张未过账草稿凭证，禁止锁账",
            status_code=409,
        )

    now = datetime.now(timezone.utc)
    locked_periods = [
        str(r[0])
        for r in db.execute(
            text(
                """
                UPDATE accounting_periods
                SET status = 'closed',
                    locked_at = :now,
                    locked_by = :locked_by,
                    updated_at = :now
                WHERE entity_id = :entity_id
                  AND period_ym <= :through_period
                  AND status <> 'closed'
                RETURNING period_ym
                """
            ),
            {"entity_id": entity_id, "through_period": tp, "now": now, "locked_by": actor.id},
        ).fetchall()
    ]
    locked_periods.sort()

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="period.migration_lock",
        resource_type="accounting_period",
        resource_id=f"{entity_id}:{tp}",
        after_snapshot={"through_period": tp, "locked_count": len(locked_periods), "locked_periods": locked_periods},
        ip_address=getattr(actor, "ip_address", None),
    )
    db.commit()

    return {
        "entity_id": entity_id,
        "through_period": tp,
        "locked_count": len(locked_periods),
        "locked_periods": locked_periods,
    }
