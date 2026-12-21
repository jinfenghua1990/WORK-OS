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


def has_invoice_account_column(db: Session) -> bool:
    """Runtime guard: check whether additive migration 0057 column exists on invoices."""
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
    return bool(val)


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


def _load_prior_recurring_templates(db: Session, entity_id: int, period_ym: str) -> dict[str, Any]:
    """Read recurring payroll / social / depreciation templates strictly from the latest period < period_ym."""
    latest_period = db.execute(
        text(
            """
            SELECT MAX(period_ym)
            FROM historical_vouchers
            WHERE entity_id = :entity_id AND period_ym < :period_ym
            """
        ),
        {"entity_id": entity_id, "period_ym": period_ym},
    ).scalar()

    templates: dict[str, Any] = {
        "source_period": latest_period,
        "vouchers": {},
        "social_pay_unit": ZERO,
        "social_pay_personal": ZERO,
        "social_pay_total": ZERO,
    }
    if not latest_period:
        return templates

    rows = db.execute(
        text(
            """
            SELECT voucher_no, lines
            FROM historical_vouchers
            WHERE entity_id = :entity_id AND period_ym = :p
            ORDER BY voucher_no, id
            """
        ),
        {"entity_id": entity_id, "p": latest_period},
    ).mappings().all()

    keywords = {
        "payroll_accrue": "计提工资",
        "payroll_pay": "发放工资",
        "social_accrue": "计提社保",
        "social_pay": "缴纳社保",
        "depreciation": "计提折旧",
    }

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
                        unit_amt = sum((l["debit"] for l in norm_lines if l["code"] == "2211002"), ZERO)
                        pers_amt = sum((l["debit"] for l in norm_lines if l["code"] == "1221005"), ZERO)
                        templates["social_pay_unit"] = unit_amt
                        templates["social_pay_personal"] = pers_amt
                        templates["social_pay_total"] = unit_amt + pers_amt

    return templates


def _classify_input_invoice(item_names: list[str], invoice_type: str) -> dict[str, Any]:
    """Deterministic 《小企业会计准则》 classification from invoice_lines.item_name.

    Never falls back to 1405 inventory: unmatched invoices go to 5602 with matched_rule=False
    so a clear warning is emitted for manual review.
    """
    joined = " | ".join(n.strip() for n in item_names if n)

    if any(k in joined for k in ("*纸制品*", "包装盒", "纸盒", "*印刷品*", "*塑料制品*", "*日用杂品*")):
        return {
            "category": "packaging",
            "account": "1411",
            "credit_mode": "ap_only",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "周转材料",
        }
    if any(k in joined for k in ("仓储", "物流", "快递", "货运")):
        return {
            "category": "warehouse_cost",
            "account": "5401",
            "credit_mode": "bank_or_owner",
            "allow_vat_deduct": True,
            "matched_rule": True,
            "label": "仓储物流成本",
        }
    if any(k in joined for k in ("软件服务", "信息技术", "技术服务", "广告发布", "推广服务", "云服务")):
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
    if any(
        k in joined
        for k in ("住宿", "酒店", "宾馆", "机票", "航空", "铁路", "高铁", "火车", "*代收转付境内机票费*", "旅客运输")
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
    """Net off same-period blue+red invoice pairs with identical counterparty and opposite total."""
    netted_ids: set[int] = set()
    reds = [r for r in rows if r["is_red"] or _dec(r["total_amount"]) < ZERO]
    blues = [r for r in rows if not r["is_red"] and _dec(r["total_amount"]) > ZERO]
    for red in reds:
        red_tot = _dec(red["total_amount"])
        red_cp = str(red["counterparty_name"] or "").strip()
        match_blue = None
        for b in blues:
            if int(b["id"]) in netted_ids:
                continue
            if str(b["counterparty_name"] or "").strip() == red_cp and (_dec(b["total_amount"]) + red_tot) == ZERO:
                match_blue = b
                break
        if match_blue:
            netted_ids.add(int(red["id"]))
            netted_ids.add(int(match_blue["id"]))
            skipped_invoices.append(
                {
                    "reason": "same_period_red_blue_offset",
                    "direction": direction_label,
                    "invoice_ids": [int(match_blue["id"]), int(red["id"])],
                    "counterparty": red_cp,
                    "amount": _fmt(red_tot),
                    "note": f"同月{direction_label}蓝红全额对冲，自动抵销不入账",
                }
            )
        else:
            netted_ids.add(int(red["id"]))
            skipped_invoices.append(
                {
                    "reason": "cross_period_red_unmatched",
                    "direction": direction_label,
                    "invoice_ids": [int(red["id"])],
                    "counterparty": red_cp,
                    "amount": _fmt(red_tot),
                    "note": f"跨期{direction_label}红冲票（{red['invoice_no']}），备注：{str(red.get('remark') or '')[:60]}",
                }
            )
            warnings.append(
                f"发现跨期未匹配红字{direction_label}票 #{red['id']}（{red_cp}，{_fmt(red_tot)}），暂跳过当月入账，请人工核对原蓝票。"
            )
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


def preview_monthly_bookkeep(db: Session, entity_id: int, period_ym: str) -> dict[str, Any]:
    """Build balanced draft vouchers for period_ym purely from WORK-OS data + prior-period templates."""
    start, end = _period_bounds(period_ym)
    bl_names = _load_business_line_names(db)
    warnings: list[str] = []
    skipped_invoices: list[dict[str, Any]] = []

    prior_tpl = _load_prior_recurring_templates(db, entity_id, period_ym)
    has_acc_col = has_invoice_account_column(db)
    acc_by_id: dict[int, tuple[str, str]] = {
        int(aid): (str(code).strip(), str(name).strip())
        for aid, code, name in db.execute(text("SELECT id, code, name FROM accounts WHERE is_active")).fetchall()
        if code
    }
    acc_select = "i.accounting_account_id," if has_acc_col else "NULL::bigint AS accounting_account_id,"

    prefix = f"rule_bookkeep_v1:{entity_id}:{period_ym}:"
    # Load invoices with business_line_id (falling back to active biz_invoice_allocations) and project_id
    inv_rows = db.execute(
        text(
            f"""
            SELECT i.id, i.direction, i.invoice_no, i.invoice_type, i.is_red, i.issue_date,
                   i.counterparty_name, i.amount_excl_tax, i.tax_amount, i.total_amount, i.remark,
                   {acc_select}
                   i.business_line_id,
                   i.project_id
            FROM invoices i
            WHERE i.entity_id = :entity_id
              AND i.tax_status IS DISTINCT FROM 'void'
              AND (i.journal_entry_id IS NULL OR EXISTS (
                SELECT 1 FROM journal_entries je WHERE je.id=i.journal_entry_id
                AND je.entity_id=:entity_id AND starts_with(je.idempotency_key, :prefix)))
              AND i.issue_date >= :start AND i.issue_date <= :end
            ORDER BY i.direction, i.issue_date, i.id
            """
        ),
        {"entity_id": entity_id, "start": start, "end": end, "prefix": prefix},
    ).mappings().all()

    inv_ids = [int(r["id"]) for r in inv_rows]
    inv_items: dict[int, list[str]] = defaultdict(list)
    if inv_ids:
        item_rows = db.execute(
            text(
                """
                SELECT invoice_id, item_name
                FROM invoice_lines
                WHERE invoice_id = ANY(:ids)
                ORDER BY invoice_id, line_no, id
                """
            ),
            {"ids": inv_ids},
        ).fetchall()
        for iid, iname in item_rows:
            if iname and iname not in inv_items[int(iid)]:
                inv_items[int(iid)].append(str(iname))

    bank_rows = db.execute(
        text(
            """
            SELECT id, tx_date, direction, amount, counterparty_raw, raw_summary, claim_status,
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

    sales_stat = db.execute(
        text(
            """
            SELECT COUNT(*) AS cnt, COALESCE(SUM(total_sales_amount), 0) AS amt
            FROM sales_order_ledger
            WHERE entity_id = :entity_id AND order_date >= :start AND order_date <= :end
            """
        ),
        {"entity_id": entity_id, "start": start, "end": end},
    ).mappings().first()

    # --- Rule 1: Red-Ink Filtering (BOTH input AND output) ---
    from app.modules.treasury.account_choices import choices
    invoice_choices = choices(db, "invoice", inv_ids)
    inv_rows = [{**r, "accounting_account_id":invoice_choices.get(r["id"],r["accounting_account_id"])} for r in inv_rows]
    bank_choices = choices(db, "bank", [r["id"] for r in bank_rows])
    input_all = [dict(r) for r in inv_rows if r["direction"] == "input"]
    output_all = [dict(r) for r in inv_rows if r["direction"] == "output"]

    valid_inputs = _filter_red_blue_pairs(input_all, "进项", skipped_invoices, warnings)
    valid_outputs = _filter_red_blue_pairs(output_all, "销项", skipped_invoices, warnings)

    splits = defaultdict(list)
    if inv_ids:
        for row in db.execute(text("""
            SELECT a.invoice_id, a.business_line_id, l.project_id,
                   coalesce(c.net,a.net) AS net, coalesce(c.tax,a.tax) AS tax
            FROM biz_invoice_allocations a
            LEFT JOIN biz_invoice_classifications c ON c.allocation_id=a.id AND c.active
            LEFT JOIN exhibition_invoice_links l ON l.claim_id=c.id
            WHERE a.invoice_id=ANY(:ids) AND a.active ORDER BY a.id,c.id
        """), {"ids":inv_ids}).mappings():
            splits[row["invoice_id"]].append(row)
    parts = {v["id"]:_invoice_parts(v,splits[v["id"]]) for v in valid_inputs + valid_outputs}

    # --- Rule 2: Bank Transaction Matching ---
    bank_matched_map: dict[int, int] = {}  # invoice_id -> bank_txn_id
    bank_vouchers: list[dict[str, Any]] = []
    social_paid_via_bank = False

    for b in bank_rows:
        bid = int(b["id"])
        amt = _dec(b["amount"])
        cp = str(b["counterparty_raw"] or "").strip()
        summ = str(b["raw_summary"] or "").strip()
        b_bl = int(b["business_line_id"]) if b.get("business_line_id") is not None else None
        b_proj = int(b["project_id"]) if b.get("project_id") is not None else None
        if bank_choices.get(bid) and b["claim_status"] == "unclaimed":
            if bank_choices[bid] not in acc_by_id:
                raise AppError("ACCOUNT_INVALID", f"流水 #{bid} 指定科目失效", status_code=422)
            code = acc_by_id[bank_choices[bid]][0]
            if b["direction"] == "out" and cp and code != "2202" and any(
                    str(i["counterparty_name"] or "").strip() == cp and _dec(i["total_amount"]) == amt
                    for i in valid_inputs):
                raise AppError("BANK_MATCH_REVIEW", f"流水 #{bid} 与进项同名同额，请核实后取消指定或选择应付账款，避免重复计费", status_code=409)
            bank = b["bank_code"]
            if not bank or bank == code:
                raise AppError("BANK_ACCOUNT_INVALID", "请核对银行账户与对方科目", status_code=422)
            debit, credit = (bank,code) if b["direction"] == "in" else (code,bank)
            dims = {"business_line_id":b_bl,"project_id":b_proj,"memo":summ or cp}
            bank_vouchers.append(_make_voucher(voucher_key=f"bank_manual_{bid}",rule_key="bank_manual",
                entry_date=end,description=f"银行流水指定科目 - {cp}",bl_names=bl_names,source_bank_ids=[bid],
                lines=[{**dims,"code":debit,"debit":amt,"credit":ZERO},
                       {**dims,"code":credit,"debit":ZERO,"credit":amt}]))
            continue
        if b["direction"] == "in":
            bank_vouchers.append(
                _make_voucher(
                    voucher_key=f"bank_in_{bid}",
                    rule_key="bank_inflow",
                    entry_date=end,
                    description=f"收货款/平台清算 - {cp}",
                    lines=[
                        {"code": "1002001", "debit": amt, "credit": ZERO, "memo": f"收货款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                        {"code": "2203", "debit": ZERO, "credit": amt, "memo": f"收货款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                    ],
                    bl_names=bl_names,
                    source_bank_ids=[bid],
                )
            )
        else:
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
                                {"code": "1002001", "debit": ZERO, "credit": amt, "memo": "缴纳社保", "business_line_id": b_bl, "project_id": b_proj},
                            ],
                            bl_names=bl_names,
                            source_bank_ids=[bid],
                        )
                    )
                else:
                    bank_vouchers.append(
                        _make_voucher(
                            voucher_key=f"tax_pay_{bid}",
                            rule_key="tax_pay",
                            entry_date=end,
                            description=f"缴纳税金及附加（TIPS扣款 #{bid}）",
                            lines=[
                                {"code": "5403", "debit": amt, "credit": ZERO, "memo": "缴纳税金及附加", "business_line_id": b_bl, "project_id": b_proj},
                                {"code": "1002001", "debit": ZERO, "credit": amt, "memo": "缴纳税金及附加", "business_line_id": b_bl, "project_id": b_proj},
                            ],
                            bl_names=bl_names,
                            source_bank_ids=[bid],
                        )
                    )
            else:
                matched = None
                for inv in valid_inputs:
                    iid = int(inv["id"])
                    if iid in bank_matched_map:
                        continue
                    icp = str(inv["counterparty_name"] or "").strip()
                    if cp and icp == cp and _dec(inv["total_amount"]) == amt:
                        matched = inv
                        break
                if matched:
                    bank_matched_map[int(matched["id"])] = bid
                else:
                    bank_vouchers.append(
                        _make_voucher(
                            voucher_key=f"bank_out_{bid}",
                            rule_key="bank_outflow",
                            entry_date=end,
                            description=f"银行付款 - {cp}",
                            lines=[
                                {"code": "2202", "debit": amt, "credit": ZERO, "memo": f"付货款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                                {"code": "1002001", "debit": ZERO, "credit": amt, "memo": f"付货款 {cp}", "business_line_id": b_bl, "project_id": b_proj},
                            ],
                            bl_names=bl_names,
                            source_bank_ids=[bid],
                        )
                    )

    # --- Rule 3: Input Invoice Classification & Grouping (preserving per-project dimensions) ---
    input_vouchers: list[dict[str, Any]] = []
    grouped: dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)

    for inv in valid_inputs:
        iid = int(inv["id"])
        cls = _classify_input_invoice(inv_items[iid], str(inv["invoice_type"] or ""))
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
                "allow_vat_deduct": cls["allow_vat_deduct"] and o_code not in {"5602016", "5603002"},
            }
        if not cls.get("matched_rule", True):
            warnings.append(
                f"进项发票 #{iid}（{inv['counterparty_name']}，¥{_fmt(_dec(inv['total_amount']))}，明细：{' / '.join(inv_items[iid])[:60] or '无'}）未命中明确分类规则，暂归入 5602 待人工确认。"
            )
        if iid in bank_matched_map:
            matched_bid = bank_matched_map[iid]
            lines = []
            for piece in parts[iid]:
                i_bl, i_proj = piece["business_line_id"], piece["project_id"]
                net = _dec(piece["amount_excl_tax"])
                tax = _dec(piece["tax_amount"])
                tot = _dec(piece["total_amount"])
                is_spec = "专用发票" in str(piece["invoice_type"] or "")
                deduct = is_spec and cls["allow_vat_deduct"] and tax > ZERO
                if deduct:
                    lines.append({"code": cls["account"], "debit": net, "credit": ZERO, "memo": f"{cls['label']}_{piece['invoice_no']}", "business_line_id": i_bl, "project_id": i_proj})
                    lines.append({"code": "222100101", "debit": tax, "credit": ZERO, "memo": f"进项税_{piece['invoice_no']}", "business_line_id": i_bl, "project_id": i_proj})
                else:
                    lines.append({"code": cls["account"], "debit": tot, "credit": ZERO, "memo": f"{cls['label']}_{piece['invoice_no']}", "business_line_id": i_bl, "project_id": i_proj})
                lines.append({"code": "2202", "debit": ZERO, "credit": tot, "memo": f"应付_{piece['counterparty_name']}", "business_line_id": i_bl, "project_id": i_proj})
                lines.append({"code": "2202", "debit": tot, "credit": ZERO, "memo": f"付_{piece['counterparty_name']}", "business_line_id": i_bl, "project_id": i_proj})
                lines.append({"code": "1002001", "debit": ZERO, "credit": tot, "memo": f"付_{piece['counterparty_name']}", "business_line_id": i_bl, "project_id": i_proj})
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
                is_spec = "专用发票" in str(inv["invoice_type"] or "")
                g_key = ("packaging", "专票" if is_spec else "普票")
            elif cls["category"] == "agent_service":
                g_key = ("agent_service", str(inv["counterparty_name"] or "").strip())
            elif cls["category"] == "inventory":
                g_key = ("inventory", _supplier_group_key(str(inv["counterparty_name"] or "")))
            elif cls["category"] == "office":
                g_key = ("office", "all")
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
            is_spec = "专用发票" in str(inv["invoice_type"] or "")
            deduct = is_spec and cls["allow_vat_deduct"] and tax > ZERO
            if deduct:
                debit_totals[(cls["account"], i_bl, i_proj)] += net
                debit_totals[("222100101", i_bl, i_proj)] += tax
            else:
                debit_totals[(cls["account"], i_bl, i_proj)] += tot
            credit_code = "2202" if cls["credit_mode"] == "ap_only" else "2241001"
            credit_totals[(credit_code, i_bl, i_proj)] += tot

        lines = []
        for (code, bl_id, proj_id), amt in sorted(debit_totals.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)):
            if amt > ZERO:
                memo = f"进项税额（{len(inv_nos)}张）" if code == "222100101" else f"{label}（{subkey}）"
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

    # --- Rule 4: Output Invoices (preserving per-project and manual account dimensions) ---
    output_vouchers: list[dict[str, Any]] = []
    if valid_outputs:
        out_by_dim: dict[tuple[str, int | None, int | None], dict[str, Decimal]] = defaultdict(
            lambda: {"net": ZERO, "tax": ZERO, "tot": ZERO}
        )
        out_iids: list[int] = []
        for o in (piece for invoice in valid_outputs for piece in parts[invoice["id"]]):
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

        nos = "_".join(str(o["invoice_no"]) for o in valid_outputs[:3])
        output_vouchers.append(
            _make_voucher(
                voucher_key="output_sales_summary",
                rule_key="output_sales",
                entry_date=end,
                description=f"销项开票收入（{len(valid_outputs)}张）_{nos}",
                lines=lines,
                bl_names=bl_names,
                source_invoice_ids=out_iids,
            )
        )

    if sales_stat and int(sales_stat["cnt"] or 0) > 0:
        warnings.append(
            f"业务销售订单台账 {period_ym} 共有 {sales_stat['cnt']} 单 / ¥{_fmt(_dec(sales_stat['amt']))}，"
            f"远大于当月已开票销项金额；按现有规则仅以已开票金额确认 5001 收入，未开票订单需人工确认是否补计无票收入。"
        )

    # --- Rule 5: Recurring Monthly Templates ---
    recurring_vouchers: list[dict[str, Any]] = []
    tpl_map = [
        ("payroll_accrue", "计提工资（沿用上期模板）"),
        ("payroll_pay", "发放工资（沿用上期模板）"),
        ("social_accrue", "计提社保（沿用上期模板）"),
        ("depreciation", "计提折旧（沿用上期模板）"),
    ]
    for tkey, tlabel in tpl_map:
        tpl_lines = prior_tpl["vouchers"].get(tkey)
        if tpl_lines:
            recurring_vouchers.append(
                _make_voucher(
                    voucher_key=tkey,
                    rule_key=tkey,
                    entry_date=end,
                    description=f"{tlabel} · 来源 {prior_tpl['source_period']}",
                    lines=tpl_lines,
                    bl_names=bl_names,
                )
            )
    if "depreciation" in prior_tpl["vouchers"]:
        warnings.append(
            f"折旧凭证暂沿用上期（{prior_tpl['source_period']}）模板金额；因 WORK-OS 尚未建立固定资产卡片模块，新增/报废资产导致的折旧变动需人工复核。"
        )
    if not social_paid_via_bank and "social_pay" in prior_tpl["vouchers"]:
        warnings.append("本月银行流水中未匹配到与上期金额一致的社保扣款，未自动生成缴纳社保凭证。")

    all_pre_close = input_vouchers + output_vouchers + bank_vouchers + recurring_vouchers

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
            elif code == "222100101":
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

    # --- Rule 6: Month-End P&L Closing to 3103 (grouped by code + business_line_id + project_id) ---
    rev_balances: dict[tuple[str, int | None, int | None], Decimal] = defaultdict(Decimal)
    exp_balances: dict[tuple[str, int | None, int | None], Decimal] = defaultdict(Decimal)
    for v in all_pre_close:
        for ln in v["lines"]:
            code = ln["code"]
            bl_id = ln["business_line_id"]
            proj_id = ln["project_id"]
            d = _dec(ln["debit"])
            c = _dec(ln["credit"])
            if code.startswith(("5001", "5051", "5301")):
                rev_balances[(code, bl_id, proj_id)] += c - d
            elif code.startswith(("5401", "5403", "5601", "5602", "5603", "5711")):
                exp_balances[(code, bl_id, proj_id)] += d - c

    closing_vouchers: list[dict[str, Any]] = []
    rev_lines = []
    rev_by_dim: dict[tuple[int | None, int | None], Decimal] = defaultdict(Decimal)
    for (code, bl_id, proj_id), amt in sorted(rev_balances.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)):
        if amt > ZERO:
            rev_lines.append({"code": code, "debit": amt, "credit": ZERO, "memo": f"{period_ym} 结转损益", "business_line_id": bl_id, "project_id": proj_id})
            rev_by_dim[(bl_id, proj_id)] += amt
    if rev_lines:
        for (bl_id, proj_id), amt in sorted(rev_by_dim.items(), key=lambda x: (x[0][0] or 0, x[0][1] or 0)):
            rev_lines.append({"code": "3103", "debit": ZERO, "credit": amt, "memo": f"{period_ym} 结转损益", "business_line_id": bl_id, "project_id": proj_id})
        closing_vouchers.append(
            _make_voucher(
                voucher_key="close_revenue",
                rule_key="close_pnl",
                entry_date=end,
                description=f"{period_ym} 结转损益（收入）",
                lines=rev_lines,
                bl_names=bl_names,
            )
        )

    exp_lines = []
    exp_by_dim: dict[tuple[int | None, int | None], Decimal] = defaultdict(Decimal)
    for (code, bl_id, proj_id), amt in sorted(exp_balances.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2] or 0)):
        if amt > ZERO:
            exp_lines.append({"code": code, "debit": ZERO, "credit": amt, "memo": f"{period_ym} 结转损益", "business_line_id": bl_id, "project_id": proj_id})
            exp_by_dim[(bl_id, proj_id)] += amt
    if exp_lines:
        debit_3103 = [
            {"code": "3103", "debit": amt, "credit": ZERO, "memo": f"{period_ym} 结转损益", "business_line_id": bl_id, "project_id": proj_id}
            for (bl_id, proj_id), amt in sorted(exp_by_dim.items(), key=lambda x: (x[0][0] or 0, x[0][1] or 0))
        ]
        closing_vouchers.append(
            _make_voucher(
                voucher_key="close_expense",
                rule_key="close_pnl",
                entry_date=end,
                description=f"{period_ym} 结转损益（成本费用）",
                lines=debit_3103 + exp_lines,
                bl_names=bl_names,
            )
        )

    vouchers = all_pre_close + closing_vouchers
    grand_debit = sum((_dec(v["total_debit"]) for v in vouchers), ZERO)
    grand_credit = sum((_dec(v["total_credit"]) for v in vouchers), ZERO)

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "prior_template_period": prior_tpl["source_period"],
        "voucher_count": len(vouchers),
        "total_debit": _fmt(grand_debit),
        "total_credit": _fmt(grand_credit),
        "skipped_invoices": skipped_invoices,
        "warnings": warnings,
        "project_summary": project_summary,
        "vouchers": vouchers,
    }


def apply_monthly_bookkeep(
    db: Session,
    entity_id: int,
    period_ym: str,
    actor_user_id: int,
    actor_username: str,
    ip_address: str | None = None,
    rebuild_drafts: bool = False,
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
    preview = preview_monthly_bookkeep(db, entity_id=entity_id, period_ym=period_ym)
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
