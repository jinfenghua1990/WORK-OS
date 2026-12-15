"""Versioned bank identity. Incomplete legacy rows cannot establish a full match."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

PREFIX = "bank:v2:"
ACCOUNT_KEYS = ("本方账户", "本方账号", "本方银行账号", "交易账号", "账户", "银行账户")
TIME_KEYS = ("交易时间", "交易日期时间", "记账时间", "交易日期")


def _pick(data, keys):
    for key in keys:
        value = str(data.get(key) or "").strip()
        if value:
            return value
    return ""


def bank_identity(norm, raw=None):
    raw = raw or {}
    serial = str(norm.get("source_key") or _pick(raw, ("流水号", "银行流水号", "交易流水号"))).strip()
    account = str(norm.get("account") or _pick(raw, ACCOUNT_KEYS)).strip()
    currency = str(norm.get("currency") or raw.get("币种") or "CNY").strip().upper()
    direction = str(norm.get("direction") or raw.get("收支方向") or "").strip().lower()
    if direction in {"收入", "转入", "收", "in", "credit", "贷", "贷方"}:
        direction = "in"
    elif direction in {"支出", "转出", "支", "out", "debit", "借", "借方"}:
        direction = "out"
    else:
        return None
    if not serial or not account or not currency:
        return None
    day = str(norm.get("biz_date") or raw.get("交易日期") or "").strip()
    time_candidates = [str(norm.get("tx_time") or ""), *[str(raw.get(k) or "") for k in TIME_KEYS], day]
    timestamp = None
    for candidate in time_candidates:
        candidate = candidate.strip().replace("/", "-")
        compact_dt = re.match(r"^(\d{4})(\d{2})(\d{2})([ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?)$", candidate)
        if compact_dt:
            candidate = f"{compact_dt.group(1)}-{compact_dt.group(2)}-{compact_dt.group(3)}{compact_dt.group(4)}"
        if re.fullmatch(r"\d{2}:\d{2}:\d{2}(?:\.\d+)?", candidate):
            norm_day = re.sub(r"^(\d{4})(\d{2})(\d{2})$", r"\1-\2-\3", day[:10].replace("/", "-"))
            candidate = norm_day + " " + candidate
        if not re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}", candidate):
            continue
        try:
            dt = datetime.fromisoformat(candidate)
            # Imported domestic bank timestamps are local wall-clock values.
            if dt.tzinfo is not None:
                continue
            timestamp = dt.isoformat(timespec="microseconds")
            break
        except ValueError:
            continue
    if timestamp is None:
        return None
    try:
        amount = abs(Decimal(str(norm.get("amount") or raw.get("金额") or "").replace(",", "")))
        if not amount.is_finite() or amount == 0:
            return None
        amount = format(amount.normalize(), "f")
    except (InvalidOperation, ValueError):
        return None
    return PREFIX + sha256(json.dumps([timestamp, amount, serial, account, direction, currency],
                                     ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def projected_identity(norm, summary):
    """Read old display projections without contacting the raw database."""
    headers = (summary or {}).get("bank_display_headers_v1")
    cells = (norm or {}).get("bank_display_v1")
    raw = dict(zip(headers, cells)) if isinstance(headers, list) and isinstance(cells, list) else {}
    return bank_identity(norm or {}, raw)
