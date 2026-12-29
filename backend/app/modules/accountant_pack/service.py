from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from email.header import Header
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from io import BytesIO
import ipaddress
import json
import logging
import os
import re
import smtplib
import socket
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT, get_settings
from app.core.errors import AppError
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_excel_cell(val: Any) -> Any:
    if isinstance(val, str) and val.startswith(_FORMULA_PREFIXES):
        return "'" + val
    return val


def _sanitize_row(values: list[Any]) -> list[Any]:
    return [_safe_excel_cell(v) for v in values]


def _validate_email_addr(addr: str) -> str:
    cleaned = addr.strip()
    if not cleaned or "\r" in cleaned or "\n" in cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise AppError(code="INVALID_EMAIL_ADDRESS", message=f"邮箱地址格式无效：{cleaned[:64]}", status_code=422)
    return cleaned


def _validate_smtp_host(host: str) -> str:
    cleaned = host.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned) or "/" in cleaned:
        raise AppError(code="INVALID_SMTP_HOST", message="SMTP 服务器地址格式无效", status_code=422)
    lowered = cleaned.lower()
    if lowered in ("localhost", "localhost.localdomain") or lowered.endswith(".local") or lowered.endswith(".internal"):
        raise AppError(code="SMTP_HOST_BLOCKED", message="禁止配置内网或本地 SMTP 地址", status_code=400)
    try:
        ip = ipaddress.ip_address(cleaned)
        if not ip.is_global:
            raise AppError(code="SMTP_HOST_BLOCKED", message="禁止配置内网或保留网段 SMTP 地址", status_code=400)
        return cleaned
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(cleaned, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return cleaned
    for info in infos:
        addr_str = info[4][0]
        try:
            ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if not ip.is_global:
            raise AppError(code="SMTP_HOST_BLOCKED", message="SMTP 域名解析到内网或保留地址，已拦截", status_code=400)
    return cleaned

LOCAL_DIR = REPO_ROOT / ".local"
MAIL_CONFIG_PATH = LOCAL_DIR / "accountant_mail_config.json"
DELIVERY_LOG_PATH = LOCAL_DIR / "accountant_delivery_logs.json"


def _month_bounds(year: int, month: int) -> tuple[date, date, str]:
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    return start, end, f"{year:04d}-{month:02d}"


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def _dec_str(val: Any, places: int = 2) -> str:
    d = Decimal(val or 0)
    fmt = f"0.{'0' * places}" if places > 0 else "0"
    return str(d.quantize(Decimal(fmt)))


def get_monthly_overview(db: Session, entity_id: int, year: int, month: int) -> dict[str, Any]:
    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError(code="ENTITY_NOT_FOUND", message=f"经营主体 #{entity_id} 不存在", status_code=404)

    start_date, end_date, period = _month_bounds(year, month)

    # 1. 银行流水汇总与明细
    bank_rows = db.execute(
        text(
            """
            SELECT
                bt.id,
                bt.tx_date,
                bt.direction,
                bt.amount,
                bt.currency_code,
                bt.counterparty_raw,
                bt.raw_summary,
                bt.claim_status,
                ba.bank_name,
                ba.account_name,
                ba.account_number_mask
            FROM bank_transactions bt
            LEFT JOIN bank_accounts ba ON ba.id = bt.bank_account_id
            WHERE bt.entity_id = :eid
              AND bt.tx_date >= :start_date
              AND bt.tx_date < :end_date
            ORDER BY bt.tx_date ASC, bt.id ASC
            """
        ),
        {"eid": entity_id, "start_date": start_date, "end_date": end_date},
    ).mappings().all()

    bank_in_amt = Decimal("0")
    bank_out_amt = Decimal("0")
    bank_in_count = 0
    bank_out_count = 0
    bank_claimed_count = 0
    bank_items: list[dict[str, Any]] = []
    for r in bank_rows:
        amt = Decimal(r["amount"] or 0)
        direction = str(r["direction"] or "")
        if direction == "in":
            bank_in_amt += amt
            bank_in_count += 1
        else:
            bank_out_amt += amt
            bank_out_count += 1
        if str(r["claim_status"] or "") in ("claimed", "posted", "claimed_direct", "claimed_transfer", "claimed_subledger"):
            bank_claimed_count += 1
        acct_label = " · ".join(
            [x for x in [r["bank_name"], r["account_number_mask"]] if x]
        ) or str(r["account_name"] or "—")
        bank_items.append(
            {
                "id": int(r["id"]),
                "tx_date": str(r["tx_date"]),
                "account_label": acct_label,
                "direction": direction,
                "amount": _dec_str(amt, 2),
                "currency": str(r["currency_code"] or "CNY"),
                "counterparty": str(r["counterparty_raw"] or "—"),
                "summary": str(r["raw_summary"] or "—"),
                "claim_status": str(r["claim_status"] or "unclaimed"),
            }
        )

    # 2. 销售金额汇总（按平台/店铺 & 按日）
    sales_summary_row = db.execute(
        text(
            """
            SELECT
                count(*) AS order_count,
                coalesce(sum(total_sales_amount), 0) AS total_sales,
                coalesce(sum(total_paid_amount), 0) AS total_paid
            FROM sales_order_ledger
            WHERE entity_id = :eid
              AND dispatch_status <> 'skipped_cancelled'
              AND order_date >= :start_date
              AND order_date < :end_date
            """
        ),
        {"eid": entity_id, "start_date": start_date, "end_date": end_date},
    ).mappings().one()

    sales_by_platform = db.execute(
        text(
            """
            SELECT
                coalesce(nullif(platform, ''), '未分类平台') AS platform,
                coalesce(nullif(shop_name, ''), '默认店铺') AS shop_name,
                count(*) AS order_count,
                coalesce(sum(total_sales_amount), 0) AS sales_amount,
                coalesce(sum(total_paid_amount), 0) AS paid_amount
            FROM sales_order_ledger
            WHERE entity_id = :eid
              AND dispatch_status <> 'skipped_cancelled'
              AND order_date >= :start_date
              AND order_date < :end_date
            GROUP BY 1, 2
            ORDER BY sum(total_sales_amount) DESC
            """
        ),
        {"eid": entity_id, "start_date": start_date, "end_date": end_date},
    ).mappings().all()

    sales_daily = db.execute(
        text(
            """
            SELECT
                order_date,
                count(*) AS order_count,
                coalesce(sum(total_sales_amount), 0) AS sales_amount,
                coalesce(sum(total_paid_amount), 0) AS paid_amount
            FROM sales_order_ledger
            WHERE entity_id = :eid
              AND dispatch_status <> 'skipped_cancelled'
              AND order_date >= :start_date
              AND order_date < :end_date
            GROUP BY order_date
            ORDER BY order_date ASC
            """
        ),
        {"eid": entity_id, "start_date": start_date, "end_date": end_date},
    ).mappings().all()

    # 3. 销售出库按实际流水及对应出库单归月；不把孤立流水作为报税依据。
    # A new dispatch may reuse the order, warehouse and date. Exclude the
    # cancelled movement itself before checking for a matching dispatch.
    active_outbound_sql = """
        im.movement_type <> 'reversal'
        AND NOT EXISTS (
            SELECT 1 FROM inventory_movements rev
            WHERE rev.entity_id = im.entity_id AND rev.movement_type = 'reversal'
              AND rev.idempotency_key IN ('sd_rev:' || CAST(im.id AS text),
                                          'pkg_rev:' || CAST(im.id AS text))
        )
    """
    verified_dispatch_sql = """
        EXISTS (SELECT 1 FROM sales_dispatches sd
                WHERE sd.entity_id = im.entity_id
                  AND CAST(sd.sales_order_id AS text) = im.source_id
                  AND sd.warehouse_id = im.warehouse_id
                  AND sd.dispatch_date = im.movement_date)
    """
    unverified_outbound_count = db.execute(text(f"""
        SELECT count(*) FROM inventory_movements im
        WHERE im.entity_id = :eid AND im.movement_date >= :start_date
          AND im.movement_date < :end_date AND im.movement_type = 'outbound'
          AND im.source_type = 'sales_order' AND im.qty_delta < 0
          AND {active_outbound_sql}
          AND NOT {verified_dispatch_sql}
    """), {"eid": entity_id, "start_date": start_date, "end_date": end_date}).scalar_one()
    sku_outbound_rows = db.execute(
        text(
            f"""
            SELECT
                coalesce(nullif(btrim(i.sku_code), ''), '未编码SKU') AS sku_code,
                max(coalesce(nullif(i.name, ''), '未命名商品')) AS goods_name,
                count(distinct im.source_id) AS order_count,
                sum(-im.qty_delta) AS total_qty,
                sum(abs(im.total_cost)) AS total_amount,
                count(*) FILTER (WHERE im.is_negative_stock OR im.shortage_qty > 0) AS provisional_cost_count
            FROM inventory_movements im
            JOIN items i ON i.id = im.item_id AND i.entity_id = im.entity_id
            WHERE im.entity_id = :eid
              AND im.movement_date >= :start_date
              AND im.movement_date < :end_date
              AND im.movement_type = 'outbound'
              AND im.source_type = 'sales_order'
              AND im.source_id IS NOT NULL
              AND im.qty_delta < 0
              AND {active_outbound_sql}
              AND {verified_dispatch_sql}
            GROUP BY 1
            ORDER BY sum(-im.qty_delta) DESC, 1
            """
        ),
        {"eid": entity_id, "start_date": start_date, "end_date": end_date},
    ).mappings().all()

    outbound_qty_total = Decimal("0")
    outbound_amount_total = Decimal("0")
    outbound_skus: list[dict[str, Any]] = []
    provisional_cost_count = 0
    for r in sku_outbound_rows:
        qty = Decimal(r["total_qty"] or 0)
        amt = Decimal(r["total_amount"] or 0)
        outbound_qty_total += qty
        outbound_amount_total += amt
        provisional_cost_count += int(r["provisional_cost_count"] or 0)
        avg_price = (amt / qty) if qty > 0 else Decimal("0")
        outbound_skus.append(
            {
                "sku_code": str(r["sku_code"]),
                "goods_name": str(r["goods_name"]),
                "order_count": int(r["order_count"] or 0),
                "total_qty": _dec_str(qty, 2),
                "avg_unit_price": _dec_str(avg_price, 6),
                "total_amount": _dec_str(amt, 2),
                "cost_provisional": bool(r["provisional_cost_count"]),
            }
        )

    wh_outbound_rows = db.execute(
        text(
            f"""
            SELECT
                im.id,
                im.movement_no,
                im.movement_date,
                im.movement_type,
                im.qty_delta,
                im.unit_cost,
                im.total_cost,
                im.note,
                i.sku_code,
                i.name AS item_name,
                w.name AS warehouse_name
            FROM inventory_movements im
            LEFT JOIN items i ON i.id = im.item_id
            LEFT JOIN warehouses w ON w.id = im.warehouse_id
            WHERE im.entity_id = :eid
              AND im.movement_date >= :start_date
              AND im.movement_date < :end_date
              AND im.qty_delta < 0
              AND {active_outbound_sql}
              AND (im.source_type IS DISTINCT FROM 'sales_order' OR {verified_dispatch_sql})
            ORDER BY im.movement_date ASC, im.id ASC
            """
        ),
        {"eid": entity_id, "start_date": start_date, "end_date": end_date},
    ).mappings().all()

    warehouse_outbounds = [
        {
            "id": int(r["id"]),
            "movement_no": str(r["movement_no"]),
            "movement_date": str(r["movement_date"]),
            "warehouse_name": str(r["warehouse_name"] or "—"),
            "sku_code": str(r["sku_code"] or "—"),
            "item_name": str(r["item_name"] or "—"),
            "qty": _dec_str(abs(Decimal(r["qty_delta"] or 0)), 2),
            "unit_cost": _dec_str(r["unit_cost"], 6),
            "total_cost": _dec_str(abs(Decimal(r["total_cost"] or 0)), 2),
            "note": str(r["note"] or "—"),
        }
        for r in wh_outbound_rows
    ]

    # 4. 近 6 个月趋势（所选月及前 5 个月）
    trend_start_y, trend_start_m = _shift_month(year, month, -5)
    trend_start, _, _ = _month_bounds(trend_start_y, trend_start_m)

    bank_trend_map: dict[str, dict[str, Decimal]] = {}
    for r in db.execute(
        text(
            """
            SELECT
                to_char(tx_date, 'YYYY-MM') AS ym,
                direction,
                coalesce(sum(amount), 0) AS amt
            FROM bank_transactions
            WHERE entity_id = :eid
              AND tx_date >= :trend_start
              AND tx_date < :end_date
            GROUP BY 1, 2
            """
        ),
        {"eid": entity_id, "trend_start": trend_start, "end_date": end_date},
    ).mappings().all():
        bucket = bank_trend_map.setdefault(str(r["ym"]), {"in": Decimal("0"), "out": Decimal("0")})
        bucket["in" if r["direction"] == "in" else "out"] += Decimal(r["amt"] or 0)

    sales_trend_map: dict[str, Decimal] = {}
    for r in db.execute(
        text(
            """
            SELECT
                to_char(order_date, 'YYYY-MM') AS ym,
                coalesce(sum(total_sales_amount), 0) AS amt
            FROM sales_order_ledger
            WHERE entity_id = :eid
              AND dispatch_status <> 'skipped_cancelled'
              AND order_date >= :trend_start
              AND order_date < :end_date
            GROUP BY 1
            """
        ),
        {"eid": entity_id, "trend_start": trend_start, "end_date": end_date},
    ).mappings().all():
        sales_trend_map[str(r["ym"])] = Decimal(r["amt"] or 0)

    trend_6m: list[dict[str, Any]] = []
    for offset in range(-5, 1):
        ty, tm = _shift_month(year, month, offset)
        ym = f"{ty:04d}-{tm:02d}"
        b = bank_trend_map.get(ym, {"in": Decimal("0"), "out": Decimal("0")})
        trend_6m.append(
            {
                "period": ym,
                "bank_in": _excel_number(b["in"]),
                "bank_out": _excel_number(b["out"]),
                "sales_amount": _excel_number(sales_trend_map.get(ym, Decimal("0"))),
            }
        )

    warnings = []
    if not bank_items:
        warnings.append({"code": "BANK_DATA_UNCONFIRMED", "message": "本月未读到银行流水，请补原始文件或确认没有流水。"})
    if not sales_summary_row["order_count"]:
        warnings.append({"code": "SALES_DATA_UNCONFIRMED", "message": "本月未读到销售订单，请补销售资料或确认没有销售。"})
    if unverified_outbound_count:
        warnings.append({"code": "OUTBOUND_DOCUMENT_MISSING", "message": f"本月 {unverified_outbound_count} 条销售出库流水缺少一致的出库单，未计入财务汇总，请核对原始出库资料。"})
    if not outbound_skus:
        warnings.append({"code": "OUTBOUND_DATA_UNCONFIRMED", "message": "本月未读到实际销售出库，请补出库单或确认没有出库。"})
    if any(r["sku_code"] == "未编码SKU" for r in outbound_skus):
        warnings.append({"code": "SKU_MISSING", "message": "部分销售出库缺少 SKU，请补商品档案。"})
    if provisional_cost_count:
        warnings.append({"code": "PROVISIONAL_OUTBOUND_COST", "message": "部分销售出库存在负库存，所列成本包含暂估金额。"})
    tax_rows = db.execute(text("""
        SELECT tax_rate, status, taxable_sales_excl_tax, blue_output_excl_tax,
               red_output_excl_tax, net_invoiced_excl_tax, unbilled_adjustment, closing_unbilled_pool
        FROM tax_reconciliation_periods
        WHERE entity_id = :eid AND period_ym = :period
        ORDER BY tax_rate
    """), {"eid": entity_id, "period": period}).mappings().all()
    if not tax_rows or any(r["status"] != "confirmed" for r in tax_rows):
        warnings.append({"code": "TAX_RECON_UNCONFIRMED", "message": "本月报税核算还未全部确认，请到财务中心核对；没有记录不按零报送。"})
    tax_reconciliation = [
        {key: (str(value) if key == "status" else _dec_str(value, 6 if key == "tax_rate" else 2))
         for key, value in row.items()}
        for row in tax_rows
    ]

    return {
        "warnings": warnings,
        "tax_reconciliation": tax_reconciliation,
        "entity": {"id": entity.id, "code": entity.code, "name": entity.name},
        "year": year,
        "month": month,
        "period": period,
        "summary": {
            "bank_count": len(bank_items),
            "bank_in_count": bank_in_count,
            "bank_out_count": bank_out_count,
            "bank_in_amount": _dec_str(bank_in_amt, 2),
            "bank_out_amount": _dec_str(bank_out_amt, 2),
            "bank_net_amount": _dec_str(bank_in_amt - bank_out_amt, 2),
            "bank_claimed_count": bank_claimed_count,
            "sales_order_count": int(sales_summary_row["order_count"] or 0),
            "sales_amount": _dec_str(sales_summary_row["total_sales"], 2),
            "paid_amount": _dec_str(sales_summary_row["total_paid"], 2),
            "outbound_sku_count": len(outbound_skus),
            "outbound_qty_total": _dec_str(outbound_qty_total, 2),
            "outbound_amount_total": _dec_str(outbound_amount_total, 2),
            "warehouse_outbound_count": len(warehouse_outbounds),
        },
        "trend_6m": trend_6m,
        "bank_transactions": bank_items,
        "sales_by_platform": [
            {
                "platform": str(r["platform"]),
                "shop_name": str(r["shop_name"]),
                "order_count": int(r["order_count"] or 0),
                "sales_amount": _dec_str(r["sales_amount"], 2),
                "paid_amount": _dec_str(r["paid_amount"], 2),
            }
            for r in sales_by_platform
        ],
        "sales_daily": [
            {
                "date": str(r["order_date"]),
                "order_count": int(r["order_count"] or 0),
                "sales_amount": _dec_str(r["sales_amount"], 2),
                "paid_amount": _dec_str(r["paid_amount"], 2),
            }
            for r in sales_daily
        ],
        "outbound_skus": outbound_skus,
        "warehouse_outbounds": warehouse_outbounds,
        "mail_status": get_mail_status(),
        "delivery_logs": list_delivery_logs(limit=20),
    }


def _style_sheet_header(ws: Any, headers: list[str]) -> None:
    header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"


def _autofit_columns(ws: Any) -> None:
    for col_idx, col in enumerate(ws.columns, start=1):
        max_len = 10
        for cell in col:
            val = str(cell.value or "")
            weight = sum(2 if ord(ch) > 127 else 1 for ch in val)
            if weight + 3 > max_len:
                max_len = min(weight + 3, 46)
        ws.column_dimensions[get_column_letter(col_idx)].width = max_len


def _excel_number(value: Any) -> Any:
    """Keep decimal precision in exported cells.

    openpyxl writes Decimal as an exact numeric cell; converting through float
    first can introduce binary rounding artefacts in money columns.
    """
    if isinstance(value, (Decimal, int, float)):
        return value
    if value is None or value == "":
        return value
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return value


def build_monthly_workbook_bytes(overview: dict[str, Any]) -> tuple[bytes, str]:
    wb = Workbook()
    s = overview["summary"]
    ent = overview["entity"]
    period = overview["period"]

    # Sheet 1: 月度总览
    ws_sum = wb.active
    ws_sum.title = "01_月度总览"
    _style_sheet_header(ws_sum, ["指标分类", "指标项", "数值"])
    summary_rows = [
        ("基础信息", "经营主体", f"{ent['name']} ({ent['code']})"),
        ("基础信息", "报送月份", period),
        ("银行流水", "流水总笔数", s["bank_count"]),
        ("银行流水", "收入笔数 / 金额", f"{s['bank_in_count']} 笔 / {s['bank_in_amount']}"),
        ("银行流水", "支出笔数 / 金额", f"{s['bank_out_count']} 笔 / {s['bank_out_amount']}"),
        ("银行流水", "净现金流", s["bank_net_amount"]),
        ("银行流水", "已认领入账笔数", s["bank_claimed_count"]),
        ("咖啡销售", "销售订单数", s["sales_order_count"]),
        ("咖啡销售", "订单金额合计", s["sales_amount"]),

        ("出库明细", "出库 SKU 数", s["outbound_sku_count"]),
        ("出库明细", "出库商品总件数", s["outbound_qty_total"]),
        ("出库明细", "出库成本合计", s["outbound_amount_total"]),
    ]
    for row in summary_rows:
        ws_sum.append(list(row))
    for warning in overview.get("warnings", []):
        ws_sum.append(["待核对", warning["code"], warning["message"]])
    _autofit_columns(ws_sum)

    # Sheet 2: 银行流水明细
    ws_bank = wb.create_sheet("02_银行流水明细")
    _style_sheet_header(ws_bank, ["交易日期", "银行账户", "方向", "金额", "币种", "往来单位", "摘要", "认领状态"])
    for item in overview["bank_transactions"]:
        ws_bank.append(
            [
                item["tx_date"],
                item["account_label"],
                "收入" if item["direction"] == "in" else "支出",
                _excel_number(item["amount"]),
                item["currency"],
                item["counterparty"],
                item["summary"],
                item["claim_status"],
            ]
        )
    _autofit_columns(ws_bank)

    # Sheet 3: 销售金额汇总
    ws_sales = wb.create_sheet("03_销售金额汇总")
    _style_sheet_header(ws_sales, ["平台", "店铺", "订单数", "订单金额合计"])
    for item in overview["sales_by_platform"]:
        ws_sales.append(
            [
                item["platform"],
                item["shop_name"],
                item["order_count"],
                _excel_number(item["sales_amount"]),

            ]
        )
    _autofit_columns(ws_sales)

    # Sheet 4: 出库明细(SKU)
    ws_out = wb.create_sheet("04_出库明细(SKU)")
    _style_sheet_header(ws_out, ["SKU 编码", "商品名称", "涉及订单数", "实际出库数量", "平均单位成本", "成本合计", "成本状态"])
    for item in overview["outbound_skus"]:
        ws_out.append(
            [
                item["sku_code"],
                item["goods_name"],
                item["order_count"],
                _excel_number(item["total_qty"]),
                _excel_number(item["avg_unit_price"]),
                _excel_number(item["total_amount"]),
                "含暂估成本" if item.get("cost_provisional") else "已记录",
            ]
        )
    _autofit_columns(ws_out)

    # Sheet 5: 仓库出库流水（若有）
    if overview["warehouse_outbounds"]:
        ws_wh = wb.create_sheet("05_仓库出库流水")
        _style_sheet_header(ws_wh, ["出库日期", "单号", "仓库", "SKU", "商品名称", "出库数量", "单位成本", "成本合计", "备注"])
        for item in overview["warehouse_outbounds"]:
            ws_wh.append(
                [
                    item["movement_date"],
                    item["movement_no"],
                    item["warehouse_name"],
                    item["sku_code"],
                    item["item_name"],
                    _excel_number(item["qty"]),
                    _excel_number(item["unit_cost"]),
                    _excel_number(item["total_cost"]),
                    item["note"],
                ]
            )
        _autofit_columns(ws_wh)

    if overview.get("tax_reconciliation"):
        ws_tax = wb.create_sheet("06_报税核算")
        _style_sheet_header(ws_tax, ["税率", "状态", "应税销售（不含税）", "蓝票（不含税）", "红票（不含税）",
                                     "净开票（不含税）", "未开票调整", "期末已申报未开票余额"])
        for row in overview["tax_reconciliation"]:
            ws_tax.append([_excel_number(row["tax_rate"]), "已确认" if row["status"] == "confirmed" else "待确认",
                           *[_excel_number(row[k]) for k in ("taxable_sales_excl_tax", "blue_output_excl_tax", "red_output_excl_tax",
                                                     "net_invoiced_excl_tax", "unbilled_adjustment", "closing_unbilled_pool")]])
        _autofit_columns(ws_tax)

    for ws in wb.worksheets:
        for row_cells in ws.iter_rows(min_row=2):
            for cell in row_cells:
                if isinstance(cell.value, str) and cell.value.startswith(_FORMULA_PREFIXES):
                    cell.value = "'" + cell.value
                    cell.data_type = "s"

    buf = BytesIO()
    wb.save(buf)
    filename = f"会计月度需求包_{ent['code']}_{period}.xlsx"
    return buf.getvalue(), filename


def _read_local_mail_config() -> dict[str, Any]:
    if MAIL_CONFIG_PATH.exists():
        try:
            data = json.loads(MAIL_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as exc:
            logging.getLogger(__name__).warning("读取本地邮件配置失败: %s", exc)
    return {}


def _resolve_smtp_settings() -> dict[str, Any]:
    local = _read_local_mail_config()
    host = str(local.get("smtp_host") or os.environ.get("SMTP_HOST") or "").strip()
    port = int(local.get("smtp_port") or os.environ.get("SMTP_PORT") or 465)
    username = str(local.get("smtp_username") or os.environ.get("SMTP_USERNAME") or "").strip()
    password = str(local.get("smtp_password") or os.environ.get("SMTP_PASSWORD") or "").strip()
    sender = str(local.get("smtp_from") or os.environ.get("SMTP_FROM") or username).strip()
    default_to = str(local.get("default_to") or os.environ.get("ACCOUNTANT_EMAIL") or "").strip()
    default_cc = str(local.get("default_cc") or "").strip()
    configured = bool(host and port and username and password and sender)
    return {
        "configured": configured,
        "smtp_host": host,
        "smtp_port": port,
        "smtp_username": username,
        "smtp_password": password,
        "smtp_from": sender,
        "default_to": default_to,
        "default_cc": default_cc,
    }


def get_mail_status() -> dict[str, Any]:
    cfg = _resolve_smtp_settings()
    return {
        "configured": cfg["configured"],
        "smtp_host": cfg["smtp_host"],
        "smtp_port": cfg["smtp_port"],
        "smtp_username": cfg["smtp_username"],
        "smtp_from": cfg["smtp_from"],
        "default_to": cfg["default_to"],
        "default_cc": cfg["default_cc"],
        "has_password": bool(cfg["smtp_password"]),
    }


def save_mail_config(
    smtp_host: str,
    smtp_port: int,
    smtp_username: str,
    smtp_password: str | None,
    smtp_from: str | None,
    default_to: str | None,
    default_cc: str | None,
    *,
    db: Session | None = None,
    actor: Any = None,
) -> dict[str, Any]:
    validated_host = _validate_smtp_host(smtp_host)
    resolved_from = _validate_email_addr(smtp_from or smtp_username)
    if default_to and default_to.strip():
        for a in default_to.replace(";", ",").split(","):
            if a.strip():
                _validate_email_addr(a)
    if default_cc and default_cc.strip():
        for a in default_cc.replace(";", ",").split(","):
            if a.strip():
                _validate_email_addr(a)
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    prev = _read_local_mail_config()
    resolved_pwd = smtp_password.strip() if smtp_password and smtp_password.strip() else str(prev.get("smtp_password") or "")
    payload = {
        "smtp_host": validated_host,
        "smtp_port": int(smtp_port),
        "smtp_username": smtp_username.strip(),
        "smtp_password": resolved_pwd,
        "smtp_from": resolved_from,
        "default_to": (default_to or "").strip(),
        "default_cc": (default_cc or "").strip(),
    }
    MAIL_CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if db is not None and actor is not None:
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="accountant_pack.mail_config.update",
            resource_type="mail_config",
            resource_id="default",
            after_snapshot={
                "smtp_host": validated_host,
                "smtp_port": int(smtp_port),
                "smtp_username": smtp_username.strip(),
                "smtp_from": resolved_from,
                "has_password": bool(resolved_pwd),
            },
            ip_address=getattr(actor, "ip_address", None),
        )
        db.commit()
    return get_mail_status()


def list_delivery_logs(limit: int = 20) -> list[dict[str, Any]]:
    if not DELIVERY_LOG_PATH.exists():
        return []
    try:
        items = json.loads(DELIVERY_LOG_PATH.read_text(encoding="utf-8"))
        if isinstance(items, list):
            return list(reversed(items[-limit:]))
    except Exception as exc:
        logging.getLogger(__name__).warning("读取投递日志失败: %s", exc)
    return []


def _append_delivery_log(entry: dict[str, Any]) -> None:
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    if DELIVERY_LOG_PATH.exists():
        try:
            loaded = json.loads(DELIVERY_LOG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                items = loaded
        except Exception as exc:
            logging.getLogger(__name__).warning("解析历史投递日志失败，将重置列表: %s", exc)
            items = []
    items.append(entry)
    DELIVERY_LOG_PATH.write_text(json.dumps(items[-100:], ensure_ascii=False, indent=2), encoding="utf-8")


def send_monthly_email(
    db: Session,
    *,
    entity_id: int,
    year: int,
    month: int,
    to_addrs: list[str],
    cc_addrs: list[str],
    subject: str | None,
    note: str | None,
    actor_username: str,
) -> dict[str, Any]:
    cfg = _resolve_smtp_settings()
    if not cfg["configured"]:
        raise AppError(
            code="SMTP_NOT_CONFIGURED",
            message="尚未配置 SMTP 发件邮箱与授权码，请先点击「邮箱配置」完成设置",
            status_code=400,
        )
    _validate_smtp_host(cfg["smtp_host"])
    clean_to = [_validate_email_addr(a) for a in to_addrs if a.strip()]
    clean_cc = [_validate_email_addr(a) for a in cc_addrs if a.strip()]
    if not clean_to:
        raise AppError(code="RECIPIENT_REQUIRED", message="请填写至少一个会计收件人邮箱", status_code=422)

    overview = get_monthly_overview(db, entity_id, year, month)
    xlsx_bytes, filename = build_monthly_workbook_bytes(overview)
    s = overview["summary"]
    ent = overview["entity"]
    period = overview["period"]
    mail_subject = (subject or "").strip() or f"【{ent['name']}】{period} 会计月度需求包（银行流水+销售+出库明细）"

    body_lines = [
        f"您好，附件为 {ent['name']} {period} 的会计月度需求数据包（{filename}），数据摘要如下：",
        "",
        f"1. 银行流水：共 {s['bank_count']} 笔（收入 {s['bank_in_count']} 笔 {s['bank_in_amount']} 元；支出 {s['bank_out_count']} 笔 {s['bank_out_amount']} 元；净额 {s['bank_net_amount']} 元）",
        f"2. 销售金额：共 {s['sales_order_count']} 单，订单金额合计 {s['sales_amount']} 元",
        f"3. 出库明细：涉及 {s['outbound_sku_count']} 个 SKU，出库总数量 {s['outbound_qty_total']} 件，成本合计 {s['outbound_amount_total']} 元",
    ]
    if note and note.strip():
        body_lines.extend(["", f"补充说明：{note.strip()}"])
    body_lines.extend(["", f"发送人：{actor_username}（Work-OS 2.0）"])
    body_text = "\n".join(body_lines)

    app_name = get_settings().app_name
    msg = MIMEMultipart()
    msg["Subject"] = Header(mail_subject, "utf-8")
    msg["From"] = formataddr((str(Header(app_name, "utf-8")), cfg["smtp_from"]))
    msg["To"] = ",".join(clean_to)
    if clean_cc:
        msg["Cc"] = ",".join(clean_cc)
    msg.attach(MIMEText(body_text, "plain", "utf-8"))

    part = MIMEApplication(xlsx_bytes)
    part.add_header("Content-Disposition", "attachment", filename=Header(filename, "utf-8").encode())
    msg.attach(part)

    now_iso = datetime.now(timezone.utc).astimezone().isoformat()
    port = int(cfg["smtp_port"])
    try:
        if port == 465:
            client = smtplib.SMTP_SSL(cfg["smtp_host"], port, timeout=30)
        else:
            client = smtplib.SMTP(cfg["smtp_host"], port, timeout=30)
            client.starttls()
        try:
            client.login(cfg["smtp_username"], cfg["smtp_password"])
            client.sendmail(cfg["smtp_from"], clean_to + clean_cc, msg.as_string())
        finally:
            client.quit()
    except Exception as exc:
        logging.getLogger(__name__).warning("Accountant pack SMTP delivery failed: %s", type(exc).__name__)
        _append_delivery_log(
            {
                "sent_at": now_iso,
                "period": period,
                "entity_name": ent["name"],
                "to_addrs": clean_to,
                "cc_addrs": clean_cc,
                "subject": mail_subject,
                "filename": filename,
                "status": "failed",
                "error": type(exc).__name__,
                "actor": actor_username,
            }
        )
        raise AppError(code="SMTP_SEND_FAILED", message="邮件发送失败，请检查 SMTP 服务器、端口与授权码配置", status_code=502) from exc

    log_entry = {
        "sent_at": now_iso,
        "period": period,
        "entity_name": ent["name"],
        "to_addrs": clean_to,
        "cc_addrs": clean_cc,
        "subject": mail_subject,
        "filename": filename,
        "status": "sent",
        "error": "",
        "actor": actor_username,
    }
    _append_delivery_log(log_entry)
    return {"ok": True, "log": log_entry}
