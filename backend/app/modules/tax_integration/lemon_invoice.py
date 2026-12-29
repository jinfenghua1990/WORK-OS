"""LemonCloud e-invoicing (invoice Skill) service and real DB dashboard summary.

Implements the official 5-step LemonClaw invoice Skill protocol:
1. company-detail        -> seller info (eiscid, companyId, uscic, taxpayerType)
2. tax-item-batch-resolve -> real itemTaxClassificationCode & short name
3. invoice-immediate-flow + invoice-preview -> flowId, batchId, H5 previewUrl
4. invoice-save-draft    -> push confirmed preview to LemonCloud draft list
5. idempotency-key-generate + invoice-issue -> formal submission + invoice-issue-result polling

Live provider calls are fail-closed unless LEMONCLAW_INVOICE_LIVE_ENABLED=true
and valid LemonClaw authentication is available. Never logs or embeds full API keys.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import get_or_set
from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.foundation.models import AuditLog, Entity
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import Invoice
from . import lemon_cloud_bootstrap, lemon_read

CENT = Decimal("0.01")
try:
    _SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    _SHANGHAI_TZ = timezone(timedelta(hours=8))


def _shanghai_today() -> date:
    return datetime.now(_SHANGHAI_TZ).date()

# Official LemonCloud taxRateType enum (invoice-issue/input.md).
# Type 12 is unknown/reserved and must never be used.
TAX_RATE_TYPE_TO_RATE: dict[int, Decimal] = {
    1: Decimal("0.13"),
    2: Decimal("0.09"),
    3: Decimal("0.06"),
    4: Decimal("0.05"),
    5: Decimal("0.03"),
    6: Decimal("0.02"),
    7: Decimal("0.015"),
    8: Decimal("0.01"),
    9: Decimal("0"),     # 0% / 零税率
    10: Decimal("0"),    # 免税
    11: Decimal("0"),    # 不征税
    13: Decimal("0.005"),
}

TAX_RATE_TYPE_LABELS: dict[int, str] = {
    1: "13%",
    2: "9%",
    3: "6%",
    4: "5%",
    5: "3%",
    6: "2%",
    7: "1.5%",
    8: "1%",
    9: "0%",
    10: "免税",
    11: "不征税",
    13: "0.5%",
}

ZERO_TAX_TYPES = frozenset({9, 10, 11})
LAST_FOUR_RE = re.compile(r"^[\x21-\x7e]{4}$")

HELP_LINKS: dict[str, str] = {
    "您没有该功能访问权限，请联系法定代表人或财务负责人添加权限": (
        "https://help.ningmengyun.com/#/yfp/commonPro?subMenuId=100113&systemType=yfp&answerId=53"
    ),
    "您当前认证等级无法访问该功能，请先进行认证": (
        "https://help.ningmengyun.com/#/yfp/commonPro?subMenuId=100113&systemType=yfp&answerId=52"
    ),
}

INVOICE_STATE_TEXT: dict[int, str] = {
    10: "开票中",
    20: "开票失败",
    30: "开票成功",
}


# ---------------------------------------------------------------------------
# 1. Real DB dashboard summary (matches 柠檬云 云发票 homepage)
# ---------------------------------------------------------------------------

def _date_range_for_scope(
    scope: str,
    date_from: str | None,
    date_to: str | None,
    today: date | None = None,
) -> tuple[date, date]:
    if date_from and date_to:
        return date.fromisoformat(date_from), date.fromisoformat(date_to)
    ref = today or _shanghai_today()
    if scope == "year":
        return date(ref.year, 1, 1), date(ref.year, 12, 31)
    if scope == "quarter":
        q_start_month = ((ref.month - 1) // 3) * 3 + 1
        q_end_month = q_start_month + 2
        last_day = calendar.monthrange(ref.year, q_end_month)[1]
        return date(ref.year, q_start_month, 1), date(ref.year, q_end_month, last_day)
    last_day = calendar.monthrange(ref.year, ref.month)[1]
    return date(ref.year, ref.month, 1), date(ref.year, ref.month, last_day)


def _bucket_init() -> dict[str, Any]:
    return {
        "count": 0,
        "net": Decimal("0"),
        "tax": Decimal("0"),
        "gross": Decimal("0"),
    }


def _bucket_out(b: dict[str, Any]) -> dict[str, Any]:
    return {
        "count": int(b["count"]),
        "net": f"{b['net'].quantize(CENT, ROUND_HALF_UP):.2f}",
        "tax": f"{b['tax'].quantize(CENT, ROUND_HALF_UP):.2f}",
        "gross": f"{b['gross'].quantize(CENT, ROUND_HALF_UP):.2f}",
    }


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def get_dashboard_summary(
    db: Session,
    entity_id: int,
    *,
    scope: str = "month",
    date_from: str | None = None,
    date_to: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or _shanghai_today()
    start, end = _date_range_for_scope(scope, date_from, date_to, ref)

    rows = db.execute(
        select(Invoice)
        .where(
            Invoice.entity_id == entity_id,
            Invoice.direction == "output",
            Invoice.tax_status != "void",
        )
        .order_by(Invoice.issue_date.asc(), Invoice.id.asc())
    ).scalars().all()

    total_net = Decimal("0")
    total_tax = Decimal("0")
    total_gross = Decimal("0")
    total_count = 0

    normal_blue = _bucket_init()
    normal_red = _bucket_init()
    special_blue = _bucket_init()
    special_red = _bucket_init()

    # Build 12-month trend buckets ending at `end` month
    trend_keys: list[str] = []
    trend_map: dict[str, dict[str, Any]] = {}
    for offset in range(-11, 1):
        y, m = _shift_month(end.year, end.month, offset)
        key = f"{y:04d}-{m:02d}"
        trend_keys.append(key)
        trend_map[key] = {"period_ym": key, "count": 0, "net": Decimal("0"), "tax": Decimal("0"), "gross": Decimal("0")}

    for inv in rows:
        net = Decimal(str(inv.amount_excl_tax or 0))
        tax = Decimal(str(inv.tax_amount or 0))
        gross = Decimal(str(inv.total_amount or 0))
        inv_type_text = str(inv.invoice_type or "")
        is_special = "专" in inv_type_text
        is_red = bool(inv.is_red) or gross < 0

        if start <= inv.issue_date <= end:
            total_net += net
            total_tax += tax
            total_gross += gross
            total_count += 1
            if is_special:
                bucket = special_red if is_red else special_blue
            else:
                bucket = normal_red if is_red else normal_blue
            bucket["count"] += 1
            bucket["net"] += abs(net)
            bucket["tax"] += abs(tax)
            bucket["gross"] += abs(gross)

        ym = str(inv.period_ym or inv.issue_date.strftime("%Y-%m"))
        if ym in trend_map:
            t = trend_map[ym]
            t["count"] += 1
            t["net"] += net
            t["tax"] += tax
            t["gross"] += gross

    sum_blue = {
        "count": normal_blue["count"] + special_blue["count"],
        "net": normal_blue["net"] + special_blue["net"],
        "tax": normal_blue["tax"] + special_blue["tax"],
        "gross": normal_blue["gross"] + special_blue["gross"],
    }
    sum_red = {
        "count": normal_red["count"] + special_red["count"],
        "net": normal_red["net"] + special_red["net"],
        "tax": normal_red["tax"] + special_red["tax"],
        "gross": normal_red["gross"] + special_red["gross"],
    }

    return {
        "entity_id": entity_id,
        "scope": scope,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "overview": {
            "invoice_count": total_count,
            "net_total": f"{total_net.quantize(CENT, ROUND_HALF_UP):.2f}",
            "tax_total": f"{total_tax.quantize(CENT, ROUND_HALF_UP):.2f}",
            "gross_total": f"{total_gross.quantize(CENT, ROUND_HALF_UP):.2f}",
        },
        "summary_rows": [
            {"invoice_type": "普票", "blue": _bucket_out(normal_blue), "red": _bucket_out(normal_red)},
            {"invoice_type": "专票", "blue": _bucket_out(special_blue), "red": _bucket_out(special_red)},
            {"invoice_type": "合计", "blue": _bucket_out(sum_blue), "red": _bucket_out(sum_red)},
        ],
        "trend": [
            {
                "period_ym": k,
                "count": int(trend_map[k]["count"]),
                "net": f"{trend_map[k]['net'].quantize(CENT, ROUND_HALF_UP):.2f}",
                "tax": f"{trend_map[k]['tax'].quantize(CENT, ROUND_HALF_UP):.2f}",
                "gross": f"{trend_map[k]['gross'].quantize(CENT, ROUND_HALF_UP):.2f}",
            }
            for k in trend_keys
        ],
    }


# ---------------------------------------------------------------------------
# 2. CLI runner & context management (reuses lemon_read._lock)
# ---------------------------------------------------------------------------

def _cli_python_executable() -> str:
    """Resolve console python.exe on Windows so subprocess stdout works under pythonw.exe."""
    if os.name == "nt":
        candidate = Path(sys.executable).with_name("python.exe")
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _run_cli(args: list[str], payload: dict[str, Any] | None = None, stdin_text: str | None = None, *, _bypass_cache: bool = False) -> dict[str, Any]:
    cfg = get_settings()
    if not cfg.lemonclaw_launcher_path or not Path(cfg.lemonclaw_launcher_path).is_file():
        raise AppError("LEMON_UNAVAILABLE", "本机 LemonClaw Skill 启动器不可用", status_code=503)
    if args == ["auth", "status"] and not _bypass_cache:
        # Status checks are read-only and spawn the launcher process; cache the
        # outcome so every open page does not pay the CLI/network round trip.
        fingerprint = json.dumps([
            cfg.lemonclaw_launcher_path,
            bool(getattr(cfg, "lemonclaw_api_key", None)),
            getattr(cfg, "lemonclaw_invoice_eiscid", None),
        ], sort_keys=True)
        key = "lemon:auth_status:" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]
        return dict(get_or_set(key, 30.0, lambda: _run_cli(args, payload, stdin_text, _bypass_cache=True)))
    input_data = stdin_text if stdin_text is not None else (json.dumps(payload, ensure_ascii=False) if payload is not None else None)
    try:
        result = subprocess.run(
            [_cli_python_executable(), cfg.lemonclaw_launcher_path, *args],
            input=input_data,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15 if args == ["auth", "status"] else 90,
            env={**os.environ, "PYTHONUTF8": "1"},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        raw_out = (result.stdout or "").strip()
        if not raw_out:
            raise ValueError("empty stdout")
        data = json.loads(raw_out)
        if not isinstance(data, dict):
            raise ValueError("non-dict response")
        return data
    except subprocess.TimeoutExpired as exc:
        raise AppError("LEMON_TIMEOUT", "柠檬云开票接口响应超时，请勿盲目重试，先核对草稿或开票记录", status_code=504) from exc
    except (OSError, ValueError) as exc:
        raise AppError("LEMON_UNAVAILABLE", "柠檬云开票调用失败，请检查本机 Skill 认证及网络", status_code=503) from exc


def _restore_acc_context_if_configured(cfg) -> None:
    """Restore acc account context so read-only cloud-finance queries continue to work."""
    if cfg.lemonclaw_expected_asid and cfg.lemonclaw_expected_serviceid:
        try:
            _run_cli([
                "account", "switch",
                "--product", "acc",
                "--asid", str(cfg.lemonclaw_expected_asid),
                "--serviceid", str(cfg.lemonclaw_expected_serviceid),
            ])
        except AppError:
            # Force re-bootstrap on next acc call if switching back failed.
            lemon_cloud_bootstrap._initialized = False


def get_invoice_status(entity) -> dict[str, Any]:
    cfg = get_settings()
    live_enabled = bool(getattr(cfg, "lemonclaw_invoice_live_enabled", False))
    launcher_available = bool(cfg.lemonclaw_launcher_path and Path(cfg.lemonclaw_launcher_path).is_file())
    has_api_key = bool(cfg.lemonclaw_api_key and cfg.lemonclaw_api_key.strip())
    bound_eiscid = (getattr(cfg, "lemonclaw_invoice_eiscid", None) or "").strip() or None

    authenticated = False
    if live_enabled and launcher_available:
        try:
            st = _run_cli(["auth", "status"])
            authenticated = st.get("status") == "authenticated"
        except AppError:
            authenticated = False

    if not live_enabled:
        reason = "正式开票开关未开启（需配置 LEMONCLAW_INVOICE_LIVE_ENABLED=true）"
    elif not launcher_available:
        reason = "本机未找到 LemonClaw Skill 启动器（LEMONCLAW_LAUNCHER_PATH）"
    elif not authenticated and not has_api_key:
        reason = "未配置 LEMONCLAW_API_KEY 且本机 Skill 未登录"
    else:
        reason = ""

    ready = live_enabled and launcher_available and (authenticated or has_api_key)
    return {
        "entity_id": int(entity.id),
        "entity_name": entity.name,
        "live_enabled": live_enabled,
        "launcher_available": launcher_available,
        "has_api_key": has_api_key,
        "authenticated": authenticated,
        "bound_eiscid": bound_eiscid,
        "ready": ready,
        "reason": reason,
    }


def _extract_candidates(listing: dict[str, Any]) -> list[dict[str, Any]]:
    result = listing.get("result") if isinstance(listing.get("result"), dict) else listing
    for key in ("candidates", "items", "accounts", "list", "data"):
        val = result.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def _extract_eiscid(obj: dict[str, Any] | None) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in ("eiscid", "eiscId", "eisCompanyId", "companyId", "company_id", "serviceid", "serviceId", "id"):
        val = obj.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    for nested_key in ("current", "account", "company", "data", "result"):
        nested = obj.get(nested_key)
        if isinstance(nested, dict):
            found = _extract_eiscid(nested)
            if found:
                return found
    return ""


def _ensure_invoice_context(cfg, entity) -> dict[str, Any]:
    if not bool(getattr(cfg, "lemonclaw_invoice_live_enabled", False)):
        raise AppError(
            "LEMON_INVOICE_DISABLED",
            "正式开票开关未开启，请在环境变量配置 LEMONCLAW_INVOICE_LIVE_ENABLED=true",
            status_code=403,
        )
    if not cfg.lemonclaw_launcher_path or not Path(cfg.lemonclaw_launcher_path).is_file():
        raise AppError("LEMON_UNAVAILABLE", "本机 LemonClaw Skill 启动器不可用", status_code=503)

    status = _run_cli(["auth", "status"])
    if status.get("status") != "authenticated":
        if not cfg.lemonclaw_api_key or not cfg.lemonclaw_api_key.strip():
            raise AppError(
                "LEMON_INVOICE_NOT_AUTHENTICATED",
                "柠檬云开票未认证，请先配置 LEMONCLAW_API_KEY 或在本机登录 Skill",
                status_code=503,
            )
        saved = _run_cli(["auth", "save-key", "--stdin"], stdin_text=cfg.lemonclaw_api_key.strip() + "\n")
        if saved.get("status") != "authenticated":
            raise AppError("LEMON_INVOICE_NOT_AUTHENTICATED", "柠檬云 API Key 认证未通过", status_code=503)

    configured_eiscid = (getattr(cfg, "lemonclaw_invoice_eiscid", None) or "").strip()
    listing = _run_cli(["account", "list", "--product", "invoice"])
    candidates = _extract_candidates(listing)

    chosen: dict[str, Any] | None = None
    if configured_eiscid:
        for c in candidates:
            if _extract_eiscid(c) == configured_eiscid:
                chosen = c
                break
        if chosen is None:
            if candidates:
                raise AppError(
                    "LEMON_INVOICE_EISCID_NOT_FOUND",
                    "配置的 LEMONCLAW_INVOICE_EISCID 未出现在可用销方企业列表中，已拒绝继续开票",
                    status_code=409,
                )
            chosen = {"eiscid": configured_eiscid, "name": entity.name}
    else:
        exact = [
            c for c in candidates
            if str(c.get("companyName") or c.get("name") or c.get("accountSetName") or "").strip() == entity.name
        ]
        if len(exact) == 1:
            chosen = exact[0]
        elif len(exact) > 1:
            raise AppError(
                "LEMON_INVOICE_COMPANY_AMBIGUOUS",
                "柠檬云云发票存在多个同名可选企业，请在环境变量配置 LEMONCLAW_INVOICE_EISCID 指定目标企业",
                status_code=409,
            )
        elif candidates:
            raise AppError(
                "LEMON_INVOICE_COMPANY_MISMATCH",
                f"柠檬云云发票候选企业名称与当前主体「{entity.name}」不匹配，请核对主体名称或配置 LEMONCLAW_INVOICE_EISCID",
                status_code=409,
            )
        else:
            raise AppError("LEMON_INVOICE_COMPANY_NOT_FOUND", "柠檬云云发票未返回可用销方企业", status_code=404)

    eiscid = configured_eiscid or _extract_eiscid(chosen)

    sel_index = chosen.get("index") or chosen.get("selectionId")
    sel_resp: dict[str, Any] | None = None
    if sel_index is not None:
        sel_resp = _run_cli(["account", "select", "--index", str(sel_index)])

    if not eiscid and sel_resp is not None:
        eiscid = _extract_eiscid(sel_resp)

    if not eiscid:
        cur_resp = _run_cli(["account", "current"])
        eiscid = _extract_eiscid(cur_resp)

    # Per official LemonClaw SKILL.md, `account list --product invoice` omits `eiscid`;
    # Runtime injects the selected company's `eiscid` automatically on `action run invoice ...`.
    detail_body: dict[str, Any] = {"eiscid": eiscid} if eiscid else {}
    detail_resp = _run_cli(
        ["action", "run", "invoice", "company-detail", "--json-stdin"],
        payload={"body": detail_body},
    )
    if detail_resp.get("state") != 1000:
        msg = _extract_msg(detail_resp, "查询销方企业详情失败")
        raise AppError("LEMON_INVOICE_COMPANY_FAILED", msg, status_code=502)

    data = detail_resp.get("data") or {}
    taxpayer_type = data.get("taxpayerType")
    if taxpayer_type not in (1, 2):
        raise AppError("LEMON_INVOICE_TAXPAYER_UNKNOWN", "销方纳税人类型缺失或未知，无法组装正式开票校验上下文", status_code=422)

    resolved_eiscid = _extract_eiscid(data) or eiscid
    company_id = str(data.get("companyId") or data.get("id") or data.get("eiscid") or resolved_eiscid).strip()
    seller_name = str(data.get("companyName") or data.get("name") or "").strip()
    seller_uscic = str(data.get("uscic") or data.get("taxNo") or "").strip()
    if not seller_uscic:
        raise AppError("LEMON_INVOICE_SELLER_TAXID_MISSING", "销方税号缺失，无法发起正式开票", status_code=422)
    expected_name = str(getattr(entity, "name", "") or "").strip()
    if expected_name and seller_name and seller_name != expected_name:
        raise AppError(
            "LEMON_INVOICE_SELLER_NAME_MISMATCH",
            f"柠檬云销方名称「{seller_name}」与当前主体「{expected_name}」不一致，已拒绝开票",
            status_code=409,
        )
    expected_tax_id = str(getattr(entity, "tax_id", "") or "").strip()
    if not expected_tax_id:
        raise AppError(
            "ENTITY_TAX_ID_REQUIRED",
            "当前经营主体主数据尚未配置统一社会信用代码/纳税人识别号，已拒绝云端开票操作",
            status_code=422,
        )
    if seller_uscic.upper() != expected_tax_id.upper():
        raise AppError(
            "LEMON_INVOICE_SELLER_TAXID_MISMATCH",
            f"柠檬云销方税号「{seller_uscic}」与主体主数据税号不一致，已拒绝开票",
            status_code=409,
        )
    if not seller_name:
        seller_name = expected_name

    return {
        "eiscid": resolved_eiscid,
        "companyId": company_id,
        "name": seller_name,
        "uscic": seller_uscic,
        "taxpayerType": int(taxpayer_type),
        "taxationRoleType": data.get("taxationRoleType"),
        "taxBureauLoginType": data.get("taxBureauLoginType"),
        "addressDetail": data.get("addressDetail"),
        "phoneNumber": data.get("phoneNumber"),
        "openingBank": data.get("openingBank"),
        "bankAccount": data.get("bankAccount"),
    }


def _extract_msg(resp: dict[str, Any], default: str) -> str:
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    vfm = data.get("validationFailureMessage")
    if isinstance(vfm, str) and vfm.strip() and not vfm.strip().startswith("LemonInvoiceSuite:"):
        return vfm.strip()
    msg = resp.get("msg")
    if isinstance(msg, list) and msg:
        first = msg[0]
        if isinstance(first, dict) and first.get("message"):
            return str(first["message"]).strip()
        return str(first).strip()
    if isinstance(msg, str) and msg.strip():
        return msg.strip()
    if isinstance(resp.get("message"), str) and resp["message"].strip():
        return resp["message"].strip()
    return default


def _to_dec(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or value is None or str(value).strip() == "":
        raise AppError("INVOICE_AMOUNT_INVALID", f"{field}不能为空或布尔值", status_code=422)
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AppError("INVOICE_AMOUNT_INVALID", f"{field}格式无效", status_code=422) from exc
    if not dec.is_finite():
        raise AppError("INVOICE_AMOUNT_INVALID", f"{field}必须为有限数值", status_code=422)
    return dec.quantize(CENT, rounding=ROUND_HALF_UP)


def _tax_rate_type_from_text(rate_text: str) -> tuple[int, Decimal]:
    text = (rate_text or "").strip()
    if text == "免税":
        return 10, Decimal("0")
    if text == "不征税":
        return 11, Decimal("0")
    cleaned = text.rstrip("%").strip()
    try:
        num = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return 12, Decimal("0")
    if "%" in text or num >= 1:
        ratio = (num / Decimal("100")).normalize()
    else:
        ratio = num.normalize()
    for code, expected in TAX_RATE_TYPE_TO_RATE.items():
        if code in (10, 11):
            continue
        if expected.normalize() == ratio:
            return code, expected
    return 12, ratio


def _resolve_api_key_last_four(cfg, provided: str | None) -> str:
    cfg_last = cfg.lemonclaw_api_key.strip()[-4:] if cfg.lemonclaw_api_key and len(cfg.lemonclaw_api_key.strip()) >= 4 else ""
    req_last = (provided or "").strip()
    if req_last and not LAST_FOUR_RE.match(req_last):
        raise AppError("API_KEY_LAST_FOUR_INVALID", "apiKeyLastFour 必须恰好为 4 个非空白可打印字符", status_code=422)
    if cfg_last and req_last and cfg_last != req_last:
        raise AppError("API_KEY_LAST_FOUR_MISMATCH", "提供的密钥后四位与服务端配置不一致", status_code=422)
    final = cfg_last or req_last
    if not LAST_FOUR_RE.match(final):
        raise AppError(
            "API_KEY_LAST_FOUR_MISSING",
            "缺少有效的 apiKeyLastFour，请配置 LEMONCLAW_API_KEY 或提供密钥后四位",
            status_code=422,
        )
    return final


def _normalize_help_sentence(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("温馨提示：") or s.startswith("温馨提示:"):
        s = s[5:].strip()
    s = s.replace("，", ",").replace("：", ":")
    s = s.rstrip(",.，。 ")
    return s.strip()


# ---------------------------------------------------------------------------
# 3. Payload builder & strict official validation
# ---------------------------------------------------------------------------

def build_lemon_invoice_payload(
    seller: dict[str, Any],
    req: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    invoice_type = int(req.get("invoice_type", 0))
    if invoice_type not in (0, 1):
        raise AppError("INVOICE_TYPE_INVALID", "仅支持数电普票(0)或数电专票(1)", status_code=422)

    buyer_name = str(req.get("buyer_name") or "").strip()
    if not buyer_name:
        raise AppError("BUYER_NAME_REQUIRED", "购买方名称不能为空", status_code=422)
    buyer_type = int(req.get("buyer_type") or 2)
    if buyer_type not in (1, 2):
        raise AppError("BUYER_TYPE_INVALID", "购买方类型仅支持 1(自然人) 或 2(企业)", status_code=422)
    buyer_uscic = str(req.get("buyer_tax_id") or "").strip()
    if invoice_type == 1:
        if buyer_type != 2 or not buyer_uscic:
            raise AppError("SPECIAL_INVOICE_BUYER_INVALID", "数电专票购方必须为企业且填写纳税人识别号", status_code=422)

    raw_lines = req.get("lines") or []
    if not raw_lines:
        raise AppError("INVOICE_LINES_EMPTY", "至少需要一条商品或服务明细", status_code=422)

    seller_taxpayer_type = int(seller["taxpayerType"])
    reason_raw = req.get("giving_up_reason")
    reason: int | None = int(reason_raw) if reason_raw is not None else None

    entries: list[dict[str, Any]] = []
    seen_types: set[int] = set()
    total_net = Decimal("0")
    total_tax = Decimal("0")
    total_gross = Decimal("0")

    for idx, line in enumerate(raw_lines):
        item_name = str(line.get("item_name") or "").strip()
        # Tax-classification prefixes are UI decoration; the API itemName is
        # the pure product name. Preserve any stars inside the actual name.
        while item_name.startswith("*"):
            prefix_end = item_name.find("*", 1)
            if prefix_end < 0:
                break
            item_name = item_name[prefix_end + 1 :].lstrip()
        tax_code = str(line.get("item_tax_classification_code") or "").strip()
        tax_short = str(line.get("item_tax_classification_short_name") or "").strip()
        if not item_name or not tax_code or not tax_short:
            raise AppError(
                "LINE_TAX_CODE_REQUIRED",
                f"第 {idx + 1} 行缺少项目名称、税收分类编码或简称，请先完成赋码",
                status_code=422,
            )

        rate_type = int(line.get("tax_rate_type"))
        if rate_type == 12 or rate_type not in TAX_RATE_TYPE_TO_RATE:
            raise AppError(
                "TAX_RATE_TYPE_INVALID",
                f"第 {idx + 1} 行税率枚举无效（禁止使用 12 或未知税率）",
                status_code=422,
            )
        seen_types.add(rate_type)

        if invoice_type == 1 and rate_type in ZERO_TAX_TYPES:
            raise AppError(
                "SPECIAL_ZERO_TAX_FORBIDDEN",
                f"数电专票不支持零税率/免税/不征税（第 {idx + 1} 行）",
                status_code=422,
            )

        rate = TAX_RATE_TYPE_TO_RATE[rate_type]
        amount = _to_dec(line.get("amount"), f"第 {idx + 1} 行不含税金额")
        tax = _to_dec(line.get("tax"), f"第 {idx + 1} 行税额")
        gross = _to_dec(line.get("amount_include_tax"), f"第 {idx + 1} 行含税金额")
        if rate_type in ZERO_TAX_TYPES and tax != Decimal("0.00"):
            raise AppError("ZERO_TAX_MUST_BE_ZERO", f"第 {idx + 1} 行零税额类型税额必须为 0.00", status_code=422)
        if amount + tax != gross:
            raise AppError(
                "LINE_SUM_MISMATCH",
                f"第 {idx + 1} 行不含税金额({amount}) + 税额({tax}) ≠ 含税金额({gross})",
                status_code=422,
            )
        expected_tax = (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        if abs(tax - expected_tax) > CENT:
            raise AppError(
                "LINE_TAX_CALC_MISMATCH",
                f"第 {idx + 1} 行税额({tax})与不含税金额({amount})×税率({rate})计算值({expected_tax})偏差超过 0.01",
                status_code=422,
            )

        total_net += amount
        total_tax += tax
        total_gross += gross

        qty_val = line.get("quantity")
        unit_price_val = line.get("unit_price")
        entries.append({
            "itemName": item_name,
            "itemTaxClassificationCode": tax_code,
            "itemTaxClassificationShortName": tax_short,
            "spec": str(line.get("spec") or ""),
            "unit": str(line.get("unit") or ""),
            "quantity": qty_val if qty_val not in ("", None) else None,
            "unitPrice": unit_price_val if unit_price_val not in ("", None) else None,
            "amount": f"{amount:.2f}",
            "taxRateType": rate_type,
            "taxRate": float(rate),
            "tax": f"{tax:.2f}",
            "totalAmount": 0,
            "discountAmount": 0,
            "discountRate": 0,
            "isDiscountLine": False,
            "coalType": None,
            "rowIndex": idx,
            "lineNumber": idx + 1,
            "unfold": False,
            "isErrorRate": False,
            "isSimplifiedTaxPolicy": False,
            "simplifiedTaxPolicyType": None,
            "specialServiceTypeCode": None,
            "unitPriceIncludeTax": "",
            "amountIncludeTax": f"{gross:.2f}",
        })

    if 11 in seen_types and len(seen_types) > 1:
        raise AppError("NON_TAXABLE_MIX_FORBIDDEN", "「不征税」明细不能与其他税率同票混开，请拆分发票", status_code=422)

    if seller_taxpayer_type == 1 and 5 in seen_types:
        allowed_reasons = (1,) if invoice_type == 0 else (1, 2)
        if reason not in allowed_reasons:
            raise AppError(
                "SMALL_SCALE_3PCT_REASON_REQUIRED",
                "小规模纳税人开具 3% 征收率发票必须先确认放弃减按 1% 优惠原因",
                status_code=422,
            )
    else:
        reason = None

    invoice_obj: dict[str, Any] = {
        "invoiceType": invoice_type,
        "invoiceState": "Draft",
        "specialServiceType": None,
        "buyer": {
            "name": buyer_name,
            "uscic": buyer_uscic,
            "addressDetail": None,
            "phoneNumber": None,
            "openingBank": None,
            "bankAccount": None,
            "showBankAccountInRemark": False,
            "showAddressAndPhoneInRemark": False,
            "type": buyer_type,
            "identityType": None,
            "identityNumber": "",
            "countryRegion": "",
        },
        "seller": {
            "name": seller["name"],
            "uscic": seller["uscic"],
            "addressDetail": seller.get("addressDetail"),
            "phoneNumber": seller.get("phoneNumber"),
            "openingBank": seller.get("openingBank"),
            "bankAccount": seller.get("bankAccount"),
            "showBankAccountInRemark": False,
            "showAddressAndPhoneInRemark": False,
        },
        "remark": {
            "info": (
                str(req.get("remark") or "").strip()
                or (f"业务单号：{str(req.get('contract_no') or '').strip()}" if str(req.get("contract_no") or "").strip() else "")
            ),
            "receiver": str(req.get("payee") or "").strip(),
            "auditor": str(req.get("reviewer") or "").strip(),
        },
        "operator": {
            "name": str(req.get("issuer") or ""),
            "countryOrRegion": "",
            "identityType": None,
            "identityNumber": "",
            "uscic": "",
        },
        "recipient": {
            "name": str(req.get("receiver_name") or "").strip() or None,
            "email": str(req.get("delivery_email") or "").strip() or None,
            "phoneNumber": str(req.get("delivery_phone") or "").strip() or None,
        },
        "totalAmount": float(total_net.quantize(CENT, ROUND_HALF_UP)),
        "totalTaxAmount": float(total_tax.quantize(CENT, ROUND_HALF_UP)),
        "totalAmountWithTax": float(total_gross.quantize(CENT, ROUND_HALF_UP)),
        "saveTime": "",
        "additionalContentDtos": [],
        "standardEntryDtos": entries,
        "additionInfoTemplate": "",
        "givingUpOnePercentTaxRateDiscountReasonType": reason,
        "customerId": str(req.get("customer_id") or ""),
    }
    if seller.get("companyId"):
        invoice_obj["companyId"] = seller["companyId"]
    return invoice_obj, {"sellerTaxpayerType": seller_taxpayer_type}


# ---------------------------------------------------------------------------
# 4. Official 5-step LemonCloud invoicing actions
# ---------------------------------------------------------------------------

def fetch_seller_company(entity) -> dict[str, Any]:
    cfg = get_settings()
    with lemon_read._lock:
        try:
            return _ensure_invoice_context(cfg, entity)
        finally:
            _restore_acc_context_if_configured(cfg)


def search_buyers(entity, keyword: str) -> dict[str, Any]:
    cfg = get_settings()
    clean = (keyword or "").strip()
    if not clean:
        raise AppError("KEYWORD_REQUIRED", "请输入购方名称关键字", status_code=422)
    with lemon_read._lock:
        try:
            seller = _ensure_invoice_context(cfg, entity)
            search_body: dict[str, Any] = {"filterWord": clean}
            if seller["eiscid"]:
                search_body["eiscid"] = seller["eiscid"]
            resp = _run_cli(
                ["action", "run", "invoice", "customer-search", "--json-stdin"],
                payload={"body": search_body},
            )
            if resp.get("state") != 1000:
                raise AppError("LEMON_CUSTOMER_SEARCH_FAILED", _extract_msg(resp, "查询购方客户失败"), status_code=502)
            raw_items = resp.get("data")
            items = raw_items if isinstance(raw_items, list) else []
            return {"eiscid": seller["eiscid"], "items": items}
        finally:
            _restore_acc_context_if_configured(cfg)


def resolve_tax_items(entity, rows: list[dict[str, Any]]) -> dict[str, Any]:
    cfg = get_settings()
    if not rows:
        raise AppError("INVOICE_LINES_EMPTY", "请至少提供一行商品或服务明细", status_code=422)
    payload_rows = []
    for idx, r in enumerate(rows):
        name = str(r.get("item_name") or "").strip()
        if not name:
            raise AppError("ITEM_NAME_REQUIRED", f"第 {idx + 1} 行项目名称不能为空", status_code=422)
        entry: dict[str, Any] = {"rowIndex": idx, "itemName": name}
        if r.get("spec"):
            entry["specification"] = str(r["spec"]).strip()
        if r.get("unit"):
            entry["unit"] = str(r["unit"]).strip()
        if r.get("tax_rate_text"):
            entry["taxRate"] = str(r["tax_rate_text"]).strip()
        if r.get("tax_classification_code"):
            entry["taxClassificationCode"] = str(r["tax_classification_code"]).strip()
        payload_rows.append(entry)

    with lemon_read._lock:
        try:
            seller = _ensure_invoice_context(cfg, entity)
            resolve_body: dict[str, Any] = {"rows": payload_rows}
            if seller["eiscid"]:
                resolve_body["eiscid"] = seller["eiscid"]
            resp = _run_cli(
                ["action", "run", "invoice", "tax-item-batch-resolve", "--json-stdin"],
                payload={"body": resolve_body},
            )
            if resp.get("state") != 1000:
                raise AppError("LEMON_TAX_RESOLVE_FAILED", _extract_msg(resp, "商品批量赋码失败"), status_code=502)

            raw_list = resp.get("data") if isinstance(resp.get("data"), list) else []
            by_index: dict[int, dict[str, Any]] = {}
            for item in raw_list:
                if isinstance(item, dict) and isinstance(item.get("index"), int):
                    by_index[item["index"]] = item

            mapped = []
            for idx, r in enumerate(rows):
                item = by_index.get(idx)
                if not item:
                    mapped.append({
                        "index": idx,
                        "item_name": r.get("item_name"),
                        "tax_classification_code": "",
                        "tax_classification_short_name": "",
                        "tax_rate_text": "",
                        "tax_rate_type": None,
                        "tax_rate": None,
                        "simplified_tax_policy_type": None,
                        "messages": ["赋码接口未返回本行对应结果"],
                        "ok": False,
                    })
                    continue
                code = str(item.get("taxClassificationCode") or "").strip()
                short = str(item.get("taxClassificationShortName") or "").strip()
                rate_text = str(item.get("taxRate") or "").strip()
                msgs_raw = item.get("msg")
                msgs = [str(m) for m in msgs_raw] if isinstance(msgs_raw, list) else ([str(msgs_raw)] if msgs_raw else [])
                rate_type, rate_dec = _tax_rate_type_from_text(rate_text) if rate_text else (12, Decimal("0"))
                ok = bool(code and short and rate_text and rate_type != 12 and not msgs)
                mapped.append({
                    "index": idx,
                    "item_name": r.get("item_name"),
                    "tax_classification_code": code,
                    "tax_classification_short_name": short,
                    "tax_rate_text": rate_text,
                    "tax_rate_type": rate_type if rate_type != 12 else None,
                    "tax_rate": float(rate_dec) if rate_type != 12 else None,
                    "simplified_tax_policy_type": item.get("simplifiedTaxPolicyType"),
                    "messages": msgs,
                    "ok": ok,
                })
            return {"eiscid": seller["eiscid"], "items": mapped}
        finally:
            _restore_acc_context_if_configured(cfg)


def _canonical_invoice_hash(entity_id: int, seller_uscic: str, invoice_obj: dict[str, Any]) -> str:
    canonical = {
        "entity_id": int(entity_id),
        "seller_uscic": (seller_uscic or "").strip().upper(),
        "invoiceType": invoice_obj.get("invoiceType"),
        "buyer": invoice_obj.get("buyer"),
        "standardEntryDtos": invoice_obj.get("standardEntryDtos"),
        "totalAmount": invoice_obj.get("totalAmount"),
        "totalTaxAmount": invoice_obj.get("totalTaxAmount"),
        "totalAmountWithTax": invoice_obj.get("totalAmountWithTax"),
        "remark": invoice_obj.get("remark") or "",
        "operator": invoice_obj.get("operator") or {},
        "recipient": invoice_obj.get("recipient") or {},
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_remote_preview(
    entity,
    req: dict[str, Any],
    user=None,
    db: Session | None = None,
) -> dict[str, Any]:
    cfg = get_settings()
    with lemon_read._lock:
        try:
            seller = _ensure_invoice_context(cfg, entity)
            invoice_obj, validation_ctx = build_lemon_invoice_payload(seller, req)
            payload_hash = _canonical_invoice_hash(int(entity.id), seller["uscic"], invoice_obj)

            flow_id = str(req.get("flow_id") or "").strip()
            if not flow_id:
                flow_resp = _run_cli(
                    ["action", "run", "invoice", "invoice-immediate-flow", "--json-stdin"],
                    payload={"body": {}},
                )
                flow_data = flow_resp.get("data") if isinstance(flow_resp.get("data"), dict) else {}
                flow_id = str(flow_data.get("flowId") or "").strip()
                if not flow_id:
                    raise AppError("LEMON_FLOW_FAILED", "未能获取柠檬云开票流程号 flowId", status_code=502)

            preview_body: dict[str, Any] = {
                "mode": "immediate",
                "flowId": flow_id,
                "invoice": invoice_obj,
                "validationContext": validation_ctx,
            }
            if seller["eiscid"]:
                preview_body["eiscid"] = seller["eiscid"]
            prev_resp = _run_cli(
                ["action", "run", "invoice", "invoice-preview", "--json-stdin"],
                payload={"body": preview_body},
            )
            if not prev_resp.get("ok"):
                err_msg = _extract_msg(prev_resp, "生成柠檬云发票预览失败")
                raise AppError("LEMON_PREVIEW_FAILED", err_msg, status_code=422)
            pdata = prev_resp.get("data") or {}
            batch_id = str(pdata.get("batchId") or "").strip()
            if db is not None and batch_id:
                write_audit_log(
                    db,
                    actor_user_id=getattr(user, "id", None),
                    actor_username=getattr(user, "username", "system"),
                    action="lemon_invoice_preview",
                    resource_type="lemon_invoice_preview",
                    resource_id=batch_id,
                    after_snapshot={
                        "entity_id": int(entity.id),
                        "batch_id": batch_id,
                        "sales_order_ids": req.get("sales_order_ids", []),
                        "seller_uscic": seller["uscic"],
                        "payload_hash": payload_hash,
                        "buyer": invoice_obj["buyer"]["name"],
                        "total_gross": invoice_obj["totalAmountWithTax"],
                    },
                    ip_address=getattr(user, "ip_address", None),
                )
                db.commit()
            return {
                "eiscid": seller["eiscid"],
                "seller": seller,
                "flowId": flow_id,
                "batchId": batch_id or pdata.get("batchId"),
                "payloadHash": payload_hash,
                "previewUrl": pdata.get("previewUrl"),
                "markdown": pdata.get("markdown"),
                "invoice": invoice_obj,
                "validationContext": validation_ctx,
            }
        finally:
            _restore_acc_context_if_configured(cfg)


PREVIEW_TTL = timedelta(hours=2)
VALID_ISSUE_CONFIRMATIONS = ("确认开票", "已完成认证，重新开票")


def _verify_preview_snapshot(
    db: Session,
    entity,
    seller: dict[str, Any],
    batch_id: str,
    payload_hash: str,
    user,
) -> dict[str, Any]:
    preview_log = db.execute(
        select(AuditLog)
        .where(
            AuditLog.action == "lemon_invoice_preview",
            AuditLog.resource_type == "lemon_invoice_preview",
            AuditLog.resource_id == batch_id,
        )
        .order_by(AuditLog.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    preview_snap = (preview_log.after_snapshot or {}) if preview_log else {}
    if (
        not preview_log
        or int(preview_snap.get("entity_id") or 0) != int(entity.id)
        or str(preview_snap.get("seller_uscic") or "").strip().upper() != seller["uscic"].strip().upper()
        or str(preview_snap.get("payload_hash") or "") != payload_hash
    ):
        raise AppError(
            "PREVIEW_SNAPSHOT_MISMATCH",
            "开票内容与最新预览快照不一致或预览已失效，请重新生成预览并确认后再提交",
            status_code=409,
        )
    preview_actor_id = getattr(preview_log, "actor_user_id", None)
    user_id = getattr(user, "id", None)
    if preview_actor_id is not None and user_id is not None and int(preview_actor_id) != int(user_id):
        raise AppError(
            "PREVIEW_ACTOR_MISMATCH",
            "当前操作人与生成预览的操作人不一致，请由本人重新生成预览后再提交",
            status_code=409,
        )
    created_at = getattr(preview_log, "created_at", None)
    if isinstance(created_at, datetime):
        ts = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - ts > PREVIEW_TTL:
            raise AppError(
                "PREVIEW_EXPIRED",
                "发票预览已超过 2 小时有效期，请重新点击「发票预览」核对后再提交",
                status_code=409,
            )
    return preview_snap


def save_remote_draft(entity, req: dict[str, Any], user, db: Session) -> dict[str, Any]:
    cfg = get_settings()
    batch_id = str(req.get("batch_id") or "").strip()
    if not batch_id:
        raise AppError("BATCH_ID_REQUIRED", "缺少最新预览返回的 batchId，请先生成预览", status_code=422)
    with lemon_read._lock:
        try:
            seller = _ensure_invoice_context(cfg, entity)
            invoice_obj, validation_ctx = build_lemon_invoice_payload(seller, req)
            payload_hash = _canonical_invoice_hash(int(entity.id), seller["uscic"], invoice_obj)
            _verify_preview_snapshot(db, entity, seller, batch_id, payload_hash, user)
            body: dict[str, Any] = {
                "batchId": batch_id,
                "invoice": invoice_obj,
                "validationContext": validation_ctx,
                "confirmationText": "保存草稿",
                "skillContext": {"aiTool": "work-os", "model": "work-os-ui"},
            }
            if seller["eiscid"]:
                body["eiscid"] = seller["eiscid"]
            if req.get("retry"):
                body["retry"] = True
            resp = _run_cli(
                ["action", "run", "invoice", "invoice-save-draft", "--json-stdin"],
                payload={"body": body},
            )
            ok = bool(resp.get("ok") or resp.get("state") == 1000)
            write_audit_log(
                db,
                actor_user_id=user.id,
                actor_username=user.username,
                action="lemon_invoice_save_draft",
                resource_type="lemon_invoice",
                resource_id=batch_id,
                after_snapshot={
                    "entity_id": int(entity.id),
                    "payload_hash": payload_hash,
                    "buyer": invoice_obj["buyer"]["name"],
                    "remark": str((invoice_obj.get("remark") or {}).get("info") or ""),
                    "total_gross": invoice_obj["totalAmountWithTax"],
                    "ok": ok,
                },
                ip_address=user.ip_address,
            )
            db.commit()
            if not ok:
                raise AppError("LEMON_SAVE_DRAFT_FAILED", _extract_msg(resp, "推送柠檬云草稿失败"), status_code=502)
            return {"ok": True, "batchId": batch_id, "eiscid": seller["eiscid"], "data": resp.get("data")}
        finally:
            _restore_acc_context_if_configured(cfg)


def issue_formal_invoice(entity, req: dict[str, Any], user, db: Session) -> dict[str, Any]:
    cfg = get_settings()
    batch_id = str(req.get("batch_id") or "").strip()
    confirmation_text = str(req.get("confirmation_text") or "").strip()
    if not batch_id:
        raise AppError("BATCH_ID_REQUIRED", "缺少最新预览返回的 batchId，请先生成预览", status_code=422)
    if not confirmation_text or not any(tok in confirmation_text for tok in VALID_ISSUE_CONFIRMATIONS):
        raise AppError("CONFIRMATION_REQUIRED", "必须输入「确认开票」确认指令后才可提交正式开票", status_code=422)

    api_key_last_four = _resolve_api_key_last_four(cfg, req.get("api_key_last_four"))
    provided_idem = str(req.get("idempotency_key") or "").strip()

    with lemon_read._lock:
        try:
            seller = _ensure_invoice_context(cfg, entity)
            invoice_obj, validation_ctx = build_lemon_invoice_payload(seller, req)
            payload_hash = _canonical_invoice_hash(int(entity.id), seller["uscic"], invoice_obj)

            # H-3: Require server-persisted preview snapshot matching this exact batchId, payload hash, actor & TTL
            preview_snap = _verify_preview_snapshot(db, entity, seller, batch_id, payload_hash, user)

            # H-2: Acquire cross-instance DB row lock on Entity (when real ORM Session) BEFORE checking/writing attempt
            if isinstance(db, Session):
                db.execute(select(Entity.id).where(Entity.id == int(entity.id)).with_for_update()).scalar_one_or_none()

            from app.modules.coffee import billing
            ids = req.get("sales_order_ids", [])
            if ids != preview_snap.get("sales_order_ids", []):
                billing.reject("销售单与预览不一致，请重新预览")
            attempt_resource_id = f"{int(entity.id)}:{batch_id}:{payload_hash[:16]}"
            existing_attempt = db.execute(
                select(AuditLog)
                .where(
                    AuditLog.action == "lemon_invoice_issue_attempt",
                    AuditLog.resource_type == "lemon_invoice_attempt",
                    AuditLog.resource_id == attempt_resource_id,
                )
                .order_by(AuditLog.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            persisted_idem = str(((existing_attempt.after_snapshot or {}) if existing_attempt else {}).get("idempotency_key") or "").strip()

            if persisted_idem:
                if provided_idem and provided_idem != persisted_idem:
                    raise AppError(
                        "IDEMPOTENCY_KEY_CONFLICT",
                        "该预览批次已记录提交尝试，请复用原幂等键重试或重新生成预览",
                        status_code=409,
                    )
                if isinstance(db, Session):
                    prior_issue = db.execute(
                        select(AuditLog)
                        .where(
                            AuditLog.action == "lemon_invoice_issue",
                            AuditLog.resource_type == "lemon_invoice",
                        )
                        .order_by(AuditLog.id.desc())
                        .limit(20)
                    ).scalars().all()
                    for plog in prior_issue:
                        psnap = plog.after_snapshot or {}
                        if psnap.get("sales_attempt") == attempt_resource_id and psnap.get("outcome") == "submitted" and psnap.get("invoice_id"):
                            return {
                                "outcome": "submitted",
                                "eiscid": seller["eiscid"],
                                "invoiceId": str(psnap["invoice_id"]),
                                "idempotencyKey": persisted_idem,
                                "authLink": None,
                                "validationFailureType": None,
                                "message": "该批次开票请求已受理，已复用既有开票记录查询结果",
                            }
                idem_key = persisted_idem
            else:
                if provided_idem:
                    idem_key = provided_idem
                else:
                    key_resp = _run_cli(
                        ["action", "run", "invoice", "idempotency-key-generate", "--json-stdin"],
                        payload={"body": {}},
                    )
                    idem_key = str((key_resp.get("data") or {}).get("idempotencyKey") or "").strip()
                    if not idem_key:
                        raise AppError("LEMON_IDEM_KEY_FAILED", "未能生成单票幂等 ID", status_code=502)
                billing.reserve(db, entity.id, user, req, invoice_obj, attempt_resource_id)
                write_audit_log(
                    db,
                    actor_user_id=user.id,
                    actor_username=user.username,
                    action="lemon_invoice_issue_attempt",
                    resource_type="lemon_invoice_attempt",
                    resource_id=attempt_resource_id,
                    after_snapshot={
                        "entity_id": int(entity.id),
                        "batch_id": batch_id,
                        "payload_hash": payload_hash,
                        "idempotency_key": idem_key,
                        "buyer": invoice_obj["buyer"]["name"],
                        "total_gross": invoice_obj["totalAmountWithTax"],
                    },
                    ip_address=user.ip_address,
                )
                db.commit()

            if ids and persisted_idem:
                billing.reserve(db, entity.id, user, req, invoice_obj, attempt_resource_id)
                db.commit()
            issue_body: dict[str, Any] = {
                "invoice": invoice_obj,
                "validationContext": validation_ctx,
                "idempotencyKey": idem_key,
                "mode": "immediate",
                "batchId": batch_id,
                "confirmationText": confirmation_text,
                "aiTool": "work-os",
                "model": "work-os-ui",
                "apiKeyLastFour": api_key_last_four,
            }
            if seller["eiscid"]:
                issue_body["eiscid"] = seller["eiscid"]
            resp = _run_cli(
                ["action", "run", "invoice", "invoice-issue", "--json-stdin"],
                payload={"body": issue_body},
            )

            state = resp.get("state")
            data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
            invoice_id = str(data.get("id") or "").strip() or None
            failure_type = str(data.get("validationFailureType") or "").strip()

            if state == 1000 and invoice_id:
                outcome = "submitted"
                message = "开票请求已受理，正在查询开具结果"
                auth_link = None
            elif failure_type in ("TAX_BUREAU_LOGIN", "DIGITAL_INVOICE_AUTH"):
                outcome = "auth_required"
                message = _extract_msg(resp, "税局登录或数电授权校验未通过，请先完成认证")
                auth_link = f"https://fph5.ningmengyun.com/DigitalAuth?companyId={seller['companyId']}"
            elif failure_type == "INVOICE_QUOTA":
                outcome = "quota_exceeded"
                message = _extract_msg(resp, "开票额度校验未通过，请先处理额度问题")
                auth_link = None
            else:
                outcome = "failed"
                message = _extract_msg(resp, "开票请求提交失败")
                auth_link = None

            quick_order_id = req.get("quick_sales_order_id")
            if ids:
                billing.update(db, user, entity.id, ids, attempt_resource_id,
                               "pending" if outcome == "submitted" else "failed", invoice_id or "")
            elif quick_order_id:
                billing.record_quick(db, user, entity.id, quick_order_id, invoice_obj, attempt_resource_id,
                                     "pending" if outcome == "submitted" else "failed", invoice_id or "")
            write_audit_log(
                db,
                actor_user_id=user.id,
                actor_username=user.username,
                action="lemon_invoice_issue",
                resource_type="lemon_invoice",
                resource_id=invoice_id or batch_id,
                after_snapshot={
                    "entity_id": int(entity.id),
                    "batch_id": batch_id,
                    "invoice_id": invoice_id,
                    "sales_order_ids": ids,
                    "quick_sales_order_id": quick_order_id,
                    "sales_attempt": attempt_resource_id,
                    "outcome": outcome,
                    "failure_type": failure_type or None,
                    "buyer": invoice_obj["buyer"]["name"],
                    "remark": str((invoice_obj.get("remark") or {}).get("info") or ""),
                    "total_gross": invoice_obj["totalAmountWithTax"],
                },
                ip_address=user.ip_address,
            )
            db.commit()

            return {
                "outcome": outcome,
                "eiscid": seller["eiscid"],
                "invoiceId": invoice_id,
                "idempotencyKey": idem_key,
                "authLink": auth_link,
                "validationFailureType": failure_type or None,
                "message": message,
            }
        finally:
            _restore_acc_context_if_configured(cfg)


def poll_issue_result(entity, eiscid: str, invoice_id: str) -> dict[str, Any]:
    cfg = get_settings()
    clean_inv_id = (invoice_id or "").strip()
    if not clean_inv_id:
        raise AppError("INVOICE_ID_REQUIRED", "缺少 invoiceId", status_code=422)

    with lemon_read._lock:
        try:
            seller = _ensure_invoice_context(cfg, entity)
            target_eiscid = (eiscid or "").strip() or seller["eiscid"]
            poll_body: dict[str, Any] = {"invoiceId": clean_inv_id}
            if target_eiscid:
                poll_body["eiscid"] = target_eiscid
            resp = _run_cli(
                ["action", "run", "invoice", "invoice-issue-result", "--json-stdin"],
                payload={"body": poll_body},
            )
            if resp.get("state") != 1000:
                return {
                    "ok": False,
                    "invoiceId": clean_inv_id,
                    "shouldContinuePolling": False,
                    "invoiceState": None,
                    "invoiceStateText": "查询失败",
                    "message": _extract_msg(resp, "开票结果查询失败"),
                    "helpLink": None,
                }
            data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
            should_poll = data.get("shouldContinuePolling") is True
            state_code = data.get("invoiceState")
            failure_reason = str(data.get("issueFailureReason") or "").strip()
            help_link = None
            if not should_poll and state_code == 20 and failure_reason:
                norm = _normalize_help_sentence(failure_reason)
                for core, url in HELP_LINKS.items():
                    if norm == _normalize_help_sentence(core):
                        help_link = url
                        break
            return {
                "ok": True,
                "invoiceId": clean_inv_id,
                "shouldContinuePolling": should_poll,
                "invoiceState": state_code,
                "invoiceStateText": INVOICE_STATE_TEXT.get(state_code, f"状态({state_code})"),
                "digitalInvoiceCode": data.get("digitalInvoiceCode") or data.get("invoiceNo") or "",
                "xmlDownloadUrl": data.get("xmlDownloadUrl") or data.get("xmlUrl") or "",
                "pdfDownloadUrl": data.get("pdfDownloadUrl") or data.get("pdfUrl") or "",
                "ofdDownloadUrl": data.get("ofdDownloadUrl") or data.get("ofdUrl") or "",
                "issueFailureReason": failure_reason,
                "helpLink": help_link,
                "message": (
                    "发票开具完成" if (not should_poll and state_code == 30)
                    else failure_reason if (not should_poll and state_code == 20)
                    else "正在开具中..." if should_poll
                    else "开票结果暂未完成"
                ),
            }
        finally:
            _restore_acc_context_if_configured(cfg)
