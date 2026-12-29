"""Local, explicitly enabled, read-only LemonClaw bridge."""
import calendar
import json
import os
import subprocess
import sys
import logging
from pathlib import Path
from threading import Lock

from app.core.config import get_settings
from app.core.errors import AppError

_lock = Lock()
_actions = frozenset({"setting-period-list", "account-book-trial-balance-query", "setting-subject-list"})
_reports = {
    "vouchers": "voucher-paging-list",
    "bank": "cashier-journal-bank-paging-list",
    "purchase": "invoice-purchase-paging-list",
    "sales": "invoice-sales-paging-list",
    "general": "account-book-general-ledger-query",
    "detail": "account-book-subsidiary-ledger-query",
}
_report_fields = {
    "vouchers": ("期间ID", "凭证ID", "日期", "凭证字", "凭证号数字", "附件数", "制单人", "审核人", "审核状态", "凭证状态", "备注"),
    "bank": ("cd_date", "fc_name", "description", "ie_type_name", "opposite_party", "income", "expenditure", "amount", "ac_name", "v_num", "line_sn_name", "tran_no"),
    "purchase": ("发票种类", "开票日期", "发票代码", "发票号码", "供应商名称", "纳税人识别号", "发票状态", "认证日期", "税款所属期", "商品名称", "合计金额", "税率", "合计税额", "有效抵扣税额", "价税合计", "关联凭证"),
    "sales": ("发票种类", "开票日期", "发票代码", "发票号码", "客户名称", "纳税人识别号", "发票状态", "商品名称", "合计金额", "税率", "合计税额", "价税合计", "关联凭证"),
    "general": ("科目编码", "科目名称", "期间", "摘要", "借方金额", "贷方金额", "方向", "余额"),
    "detail": ("科目编码", "科目名称", "期间", "日期", "凭证号", "摘要", "借方金额", "贷方金额", "方向", "余额"),
}
_columns = ("科目编码", "科目名称", "期初余额-借方", "期初余额-贷方",
            "本期发生-借方", "本期发生-贷方", "期末余额-借方", "期末余额-贷方")


def _run(args, payload=None):
    cfg = get_settings()
    if not cfg.lemonclaw_launcher_path or not Path(cfg.lemonclaw_launcher_path).is_file():
        raise AppError("LEMON_UNAVAILABLE", "本机 Skill 启动器不可用", status_code=503)
    try:
        result = subprocess.run(
            [str(Path(sys.executable).with_name("python.exe")) if os.name == "nt" else sys.executable, cfg.lemonclaw_launcher_path, *args],
            input=json.dumps(payload) if payload is not None else None,
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env={**os.environ, "PYTHONUTF8": "1"},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        data = json.loads(result.stdout)
        if data.get("status") == 403:
            raise AppError("LEMON_FORBIDDEN", "柠檬云当前账号没有此查询权限，请联系管理员开通", status_code=403)
        valid = data.get("status") == "authenticated" if args == ["auth", "status"] else data.get("ok")
        if result.returncode or not valid:
            raise ValueError("provider failure")
        return data
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        logging.getLogger(__name__).warning("LemonClaw read failed: stage=%s error=%s", args[:2], type(exc).__name__)
        raise AppError("LEMON_UNAVAILABLE", "柠檬云只读查询失败，请检查本机 Skill 认证及网络", status_code=503) from exc


def _account(entity):
    cfg = get_settings()
    if not ((cfg.app_env == "development" or getattr(cfg, "lemonclaw_allow_production_read", False)) and cfg.lemonclaw_read_enabled
            and cfg.lemonclaw_expected_asid and cfg.lemonclaw_expected_serviceid
            and entity.id == cfg.lemonclaw_entity_id):
        raise AppError("LEMON_DISABLED", "该主体未启用本机云财务只读连接", status_code=403)
    if getattr(cfg, "lemonclaw_cloud_bootstrap", False):
        from .lemon_cloud_bootstrap import ensure_context
        ensure_context(cfg, entity)
    _run(["auth", "status"])
    current = _run(["account", "current"]).get("result", {})
    account = current.get("current") or {}
    if (current.get("activeProduct") != "acc"
        or str(account.get("asid")) != cfg.lemonclaw_expected_asid
        or str(account.get("serviceid")) != cfg.lemonclaw_expected_serviceid
        or account.get("accountSetName") != entity.name):
        raise AppError("LEMON_ACCOUNT_MISMATCH", "当前柠檬云账套与本地主体不匹配", status_code=409)


def _query(action, query=None, body=None):
    if action not in _actions and action not in _reports.values() and action not in (
        "cashier-cd-account-list",
        "voucher-detail",
        "invoice-purchase-entry-list",
        "invoice-sales-entry-list",
        "invoice-purchase-uncredited-paging-list",
    ):
        raise ValueError("Unsupported read action")
    payload = {"_outputMode": "full"}
    if query is not None:
        payload["query"] = query
    if body is not None:
        payload["body"] = body
    return _run(["action", "run", "acc", action, "--json-stdin"], payload).get("data") or {}


def read_finance(entity, period_id=None):
    # Do not switch accounts. Check the active context before and after each query.
    with _lock:
        _account(entity)
        periods = _query("setting-period-list").get("数据列表") or []
        if period_id is None:
            result = [{"id": int(p["内部期间ID"]), "year": p["会计年度"],
                       "month": p["会计月份"]} for p in periods]
        else:
            if not any(int(p["内部期间ID"]) == period_id for p in periods):
                raise AppError("LEMON_PERIOD_INVALID", "账套中不存在该会计期间", status_code=422)
            rows = _query("account-book-trial-balance-query",
                          {"period_s": period_id, "period_e": period_id}).get("数据列表") or []
            result = [{key: "" if row.get(key) is None else str(row[key]) for key in _columns} for row in rows]
        _account(entity)
        return result


def read_report(entity, kind, period_id, page=1, bank_id=None):
    if kind not in _reports:
        raise AppError("LEMON_REPORT_INVALID", "不支持的查询类型", status_code=422)
    with _lock:
        _account(entity)
        periods = _query("setting-period-list").get("数据列表") or []
        period = next((p for p in periods if int(p["内部期间ID"]) == period_id), None)
        if not period:
            raise AppError("LEMON_PERIOD_INVALID", "账套中不存在该会计期间", status_code=422)
        start, end = str(period["开始日期"])[:10], str(period["结束日期"])[:10]
        # Skill full mode may aggregate pages regardless of pageIndex.
        query, body = {"pageIndex": 1, "pageSize": 1000}, None
        if kind == "vouchers":
            query.update(selectorType=0, startPId=period_id, endPId=period_id)
        elif kind in ("purchase", "sales"):
            body = {"startDate": start, "endDate": end}
        elif kind in ("general", "detail"):
            query = {"period_s": period_id, "period_e": period_id, "page": 1, "rows": 1000}
        elif kind == "bank":
            accounts = _query("cashier-cd-account-list", {"acType": "1020"}).get("数据列表") or []
            if bank_id is None:
                result = [{"id": str(a["账户ID"]), "name": str(a.get("账户名称") or a["账户ID"])}
                          for a in accounts if a.get("账户ID") is not None]
                _account(entity)
                return {"accounts": result, "rows": [], "total": 0}
            if not any(str(a.get("账户ID")) == bank_id for a in accounts):
                raise AppError("LEMON_BANK_INVALID", "银行账户不属于当前账套", status_code=422)
            body = {"date_s": start, "date_e": end, "cd_account": bank_id}
        data = _query(_reports[kind], query, body)
        raw_rows = data.get("数据列表") or []
        total = int(data.get("总数") or len(raw_rows))
        available = len(raw_rows)
        offset = (page - 1) * 20
        raw_rows = raw_rows[offset:offset + 20]
        # Expose only the report's business display fields.
        rows = [{k: str(row[k]) if row[k] is not None else "" for k in _report_fields[kind]
                 if k in row and isinstance(row[k], (str, int, float, type(None)))}
                for row in raw_rows if isinstance(row, dict)]
        _account(entity)
        return {"rows": rows, "total": min(total, available), "accounts": [],
                "truncated": total > available}


def read_voucher_detail(entity, period_id, voucher_id, page):
    # Resolve the ID from the selected period's current list before fetching detail.
    listing = read_report(entity, "vouchers", period_id, page)
    if not any(str(r.get("凭证ID")) == str(voucher_id)
               and str(r.get("期间ID")) == str(period_id) for r in listing["rows"]):
        raise AppError("LEMON_VOUCHER_INVALID", "凭证不在当前期间列表中", status_code=404)
    with _lock:
        _account(entity)
        data = _query("voucher-detail", {"pId": period_id, "vId": voucher_id})
        detail = data.get("数据") or {}
        lines = detail.get("凭证分录") or []
        mapping = {"description": "摘要", "asubCode": "科目编码", "asubName": "科目名称",
                   "debit": "借方金额", "credit": "贷方金额"}
        result = [{k: str(line[v]) if line.get(v) is not None else "" for k, v in mapping.items()}
                  for line in lines if isinstance(line, dict)]
        _account(entity)
        return result


def read_invoice_snapshot(entity, direction, period_id, number):
    if direction not in ("input", "output") or not number.strip():
        raise AppError("LEMON_INVOICE_INVALID", "发票方向或号码无效", status_code=422)
    kind = "purchase" if direction == "input" else "sales"
    entry = "invoice-purchase-entry-list" if direction == "input" else "invoice-sales-entry-list"
    with _lock:
        _account(entity)
        periods = _query("setting-period-list").get("数据列表") or []
        period = next((p for p in periods if int(p["内部期间ID"]) == period_id), None)
        if not period:
            raise AppError("LEMON_PERIOD_INVALID", "账套中不存在该会计期间", status_code=422)
        body = {"startDate": str(period["开始日期"])[:10], "endDate": str(period["结束日期"])[:10],
                "number": number.strip()}
        query = {"pageIndex": 1, "pageSize": 1000}
        headers = _query(_reports[kind], query, body)
        matches = [r for r in headers.get("数据列表") or [] if str(r.get("发票号码")) == number.strip()]
        if len(matches) != 1 or int(headers.get("总数") or 0) > 1000:
            raise AppError("LEMON_INVOICE_AMBIGUOUS", "未找到唯一发票，请核对期间及号码", status_code=409)
        lines = _query(entry, query, body)
        if int(lines.get("总数") or 0) > 1000:
            raise AppError("LEMON_INVOICE_TOO_LARGE", "发票明细超出单次读取上限", status_code=409)
        entries = [r for r in lines.get("数据列表") or [] if str(r.get("发票号码")) == number.strip()]
        _account(entity)
        return matches[0], entries


def _query_all_pages(action, body, *, page_size: int = 1000, max_pages: int | None = None, page_delay: float = 0.35):
    """Fetch all pages of a read-only paginated LemonClaw action with gentle pacing.

    ``max_pages`` defaults to ``lemonclaw_max_pages`` so a busy month is read in
    full instead of being cut off at an arbitrary 20-page ceiling and retried
    forever. A provider that ignores ``pageIndex`` and keeps returning the same
    page is detected and reported as truncated rather than being paged to the
    ceiling.
    """
    import time

    ceiling = max_pages if max_pages is not None else get_settings().lemonclaw_max_pages
    rows: list[dict] = []
    total = 0
    seen: set[tuple[int, str]] = set()
    for page in range(1, ceiling + 1):
        if page > 1 and page_delay > 0:
            time.sleep(page_delay)
        data = _query(action, {"pageIndex": page, "pageSize": page_size}, body)
        batch = data.get("数据列表") or []
        if page == 1:
            total = int(data.get("总数") or len(batch))
        if not batch:
            break
        signature = (len(batch), repr(batch[0]))
        if signature in seen:
            # The provider is not advancing; stop instead of looping to the cap.
            total = max(total, len(rows) + len(batch) + 1)
            break
        seen.add(signature)
        rows.extend(batch)
        if len(rows) >= total:
            break
    truncated = total > len(rows)
    return rows, truncated


def read_invoices_by_date_range(entity, direction, start_date: str, end_date: str):
    """Fetch all invoice headers and detail lines across [start_date, end_date] in paginated read-only calls."""
    if direction not in ("input", "output"):
        raise AppError("LEMON_INVOICE_INVALID", "发票方向无效", status_code=422)
    kind = "purchase" if direction == "input" else "sales"
    entry = "invoice-purchase-entry-list" if direction == "input" else "invoice-sales-entry-list"
    with _lock:
        _account(entity)
        body = {"startDate": str(start_date)[:10], "endDate": str(end_date)[:10]}
        header_rows, h_trunc = _query_all_pages(_reports[kind], body)
        if header_rows or h_trunc:
            line_rows, l_trunc = _query_all_pages(entry, body)
        else:
            line_rows, l_trunc = [], False
        truncated = h_trunc or l_trunc
        _account(entity)
        return header_rows, line_rows, truncated


def read_invoice_headers_by_date_range(entity, direction, start_date: str, end_date: str):
    """Fetch invoice headers only across [start_date, end_date] in paginated read-only calls."""
    if direction not in ("input", "output"):
        raise AppError("LEMON_INVOICE_INVALID", "发票方向无效", status_code=422)
    kind = "purchase" if direction == "input" else "sales"
    with _lock:
        _account(entity)
        body = {"startDate": str(start_date)[:10], "endDate": str(end_date)[:10]}
        header_rows, truncated = _query_all_pages(_reports[kind], body)
        _account(entity)
        return header_rows, truncated


def read_purchase_headers_by_tax_period(entity, tax_start_ym: str, tax_end_ym: str):
    """Fetch input invoice headers certified for tax periods in [tax_start_ym, tax_end_ym].

    Uses LemonCloud's taxStartDate/taxEndDate filter so cross-period certifications
    (e.g. issued in an older month, certified in a later tax period) are discovered
    without re-scanning all historical issue dates.
    """
    start_ym = str(tax_start_ym or "").strip()[:7]
    end_ym = str(tax_end_ym or "").strip()[:7]
    if len(start_ym) != 7 or len(end_ym) != 7 or start_ym[4] != "-" or end_ym[4] != "-":
        raise AppError("LEMON_PERIOD_INVALID", "税款所属期格式须为 YYYY-MM", status_code=422)
    with _lock:
        _account(entity)
        body = {"taxStartDate": start_ym, "taxEndDate": end_ym}
        header_rows, truncated = _query_all_pages(_reports["purchase"], body)
        _account(entity)
        return header_rows, truncated


def read_recently_entered_invoice_headers(
    entity,
    direction,
    entry_start_date: str,
    entry_end_date: str,
    *,
    issue_start_date: str = "2020-01-01",
    issue_end_date: str | None = None,
):
    """Fetch invoice headers entered into LemonCloud ACC during [entry_start_date, entry_end_date].

    Used by incremental sync to discover late-collected invoices whose issue date
    belongs to an older, already-completed accounting month.
    """
    if direction not in ("input", "output"):
        raise AppError("LEMON_INVOICE_INVALID", "发票方向无效", status_code=422)
    kind = "purchase" if direction == "input" else "sales"
    with _lock:
        _account(entity)
        body = {
            "startDate": str(issue_start_date)[:10],
            "endDate": str(issue_end_date or entry_end_date)[:10],
            "startEntryDate": str(entry_start_date)[:10],
            "endEntryDate": str(entry_end_date)[:10],
        }
        header_rows, truncated = _query_all_pages(_reports[kind], body)
        _account(entity)
        return header_rows, truncated


def count_uncredited_purchase_invoices(entity, start_date: str, end_date: str) -> int:
    """Count purchase invoices parked in LemonCloud ACC's uncredited (暂不入账) pool."""
    with _lock:
        _account(entity)
        data = _query(
            "invoice-purchase-uncredited-paging-list",
            {"pageIndex": 1, "pageSize": 20},
            {"startDate": str(start_date)[:10], "endDate": str(end_date)[:10]},
        )
        rows = data.get("数据列表") or []
        total = int(data.get("总数") or len(rows))
        _account(entity)
        return total


def read_period_invoices(entity, direction, period_id):
    """Fetch all invoice headers and detail lines for one period in paginated read-only calls."""
    if direction not in ("input", "output"):
        raise AppError("LEMON_INVOICE_INVALID", "发票方向无效", status_code=422)
    pid = int(period_id)
    if pid >= 100000:
        year, month = divmod(pid, 100)
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            raise AppError("LEMON_PERIOD_INVALID", "虚拟会计期间无效", status_code=422)
        last_day = calendar.monthrange(year, month)[1]
        return read_invoices_by_date_range(
            entity,
            direction,
            f"{year:04d}-{month:02d}-01",
            f"{year:04d}-{month:02d}-{last_day:02d}",
        )
    kind = "purchase" if direction == "input" else "sales"
    entry = "invoice-purchase-entry-list" if direction == "input" else "invoice-sales-entry-list"
    with _lock:
        _account(entity)
        periods = _query("setting-period-list").get("数据列表") or []
        period = next((p for p in periods if int(p["内部期间ID"]) == pid), None)
        if not period:
            raise AppError("LEMON_PERIOD_INVALID", "账套中不存在该会计期间", status_code=422)
        body = {"startDate": str(period["开始日期"])[:10], "endDate": str(period["结束日期"])[:10]}
        header_rows, h_trunc = _query_all_pages(_reports[kind], body)
        if header_rows or h_trunc:
            line_rows, l_trunc = _query_all_pages(entry, body)
        else:
            line_rows, l_trunc = [], False
        truncated = h_trunc or l_trunc
        _account(entity)
        return header_rows, line_rows, truncated


def read_bank_accounts(entity):
    with _lock:
        _account(entity)
        rows = _query("cashier-cd-account-list", {"acType": "1020"}).get("数据列表") or []
        result = [{"id": str(a["账户ID"]), "name": str(a.get("账户名称") or a["账户ID"])}
                  for a in rows if a.get("账户ID") is not None]
        _account(entity)
        return result


def book_fingerprint():
    import hashlib
    cfg = get_settings()
    return hashlib.sha256((str(cfg.lemonclaw_expected_asid) + ":" +
                           str(cfg.lemonclaw_expected_serviceid)).encode()).hexdigest()


def read_subjects(entity):
    """Fetch only display metadata for the bound accounting book."""
    with _lock:
        _account(entity)
        data = _query("setting-subject-list", {"showDisabled": True})
        rows = data.get("数据列表")
        if not isinstance(rows, list):
            raise AppError("LEMON_SUBJECT_INVALID", "云端科目数据格式异常", status_code=502)
        result = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise AppError("LEMON_SUBJECT_INVALID", "云端科目数据格式异常", status_code=502)
            code = str(row.get("科目编码") or "").strip()
            name = str(row.get("完整科目名称") or row.get("科目名称") or "").strip()
            if not code or not name or code in seen:
                raise AppError("LEMON_SUBJECT_INVALID", "云端科目编码缺失或重复，请核对账套", status_code=409)
            seen.add(code)
            result.append({"code": code, "name": name,
                           "category": str(row.get("科目类别") or ""),
                           "side": str(row.get("余额方向") or ""),
                           "status": str(row.get("状态")) if row.get("状态") is not None else "",
                           "auxiliary": str(row.get("辅助核算类别") or ""),
                           "leaf": str(row.get("是否末级")) if row.get("是否末级") is not None else ""})
        _account(entity)
        return result
