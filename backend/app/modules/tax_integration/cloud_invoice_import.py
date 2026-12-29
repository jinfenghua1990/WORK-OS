"""Explicitly confirmed local import of a single cloud finance invoice."""
import calendar
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from sqlalchemy import func, or_, select

from app.core.cache import invalidate as invalidate_cache
from app.core.errors import AppError
from app.modules.evidence import service as evidence
from app.modules.evidence.models import EvidenceLink
from app.modules.foundation.models import Party
from app.modules.foundation.service import normalize_tax_id, write_audit_log
from app.modules.treasury import service as treasury
from app.modules.treasury.models import Invoice, InvoiceLine
from app.modules.treasury.schemas import InvoiceCreateRequest
from .lemon_read import read_invoice_snapshot, read_invoices_by_date_range, read_period_invoices


EXPLICIT_TAX_TREATMENTS = {"不征税": "non_taxable", "免税": "exempt", "零税率": "zero_rate"}
NORMAL_CLOUD_STATUSES = {"正常", "正常发票", "有效"}
RED_FLUSHED_BLUE_STATUSES = {"已红冲", "全额红冲", "部分红冲", "已红冲-全额", "已红冲-部分"}
CLOUD_VOID_STATUSES = {"作废", "已作废"}
METADATA_PLACEHOLDERS = {"", "-", "--", "—", "——", "/", "无", "none", "null", "n/a"}
TAX_ID_HEADER_KEYS = (
    "纳税人识别号",
    "taxpayerNumber",
    "对方纳税人识别号",
    "oppositeTaxpayerNumber",
    "销方识别号",
    "购方识别号",
)


def _clean_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _is_placeholder(value: object) -> bool:
    return _clean_text(value).lower() in METADATA_PLACEHOLDERS


def _optional_money(value: object) -> Decimal | None:
    text = _clean_text(value).replace(",", "")
    if not text or text.lower() in METADATA_PLACEHOLDERS:
        return None
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite():
        return None
    return dec.quantize(Decimal("0.01"))


def extract_counterparty_tax_id(header: dict) -> str | None:
    """Extract and normalize counterparty taxpayer ID; returns None for individuals/blank values."""
    if not isinstance(header, dict):
        return None
    for key in TAX_ID_HEADER_KEYS:
        raw = header.get(key)
        if _is_placeholder(raw):
            continue
        cleaned = normalize_tax_id(str(raw))
        if not cleaned or len(cleaned) < 6 or len(cleaned) > 64 or set(cleaned) == {"0"}:
            continue
        return cleaned
    return None


def parse_tax_cert_period(raw_period: object, raw_cert_date: object = None) -> tuple[str | None, str | None]:
    """Parse LemonCloud input tax certification period (YYYY-MM) and certification date (YYYY-MM-DD).

    Always prefers explicit 税款所属期 (taxPeriodText) over 认证日期 (issueDateText) because
    an invoice certified during the filing window may belong to the prior or current tax period.
    """
    cert_date_iso: str | None = None
    raw_date_str = _clean_text(raw_cert_date)
    if raw_date_str and raw_date_str.lower() not in METADATA_PLACEHOLDERS:
        token = raw_date_str.split("T", 1)[0].split(" ", 1)[0].replace("/", "-")
        m_date = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", token)
        if m_date:
            y, mo, d = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
            if 2000 <= y <= 2100:
                try:
                    cert_date_iso = date(y, mo, d).isoformat()
                except ValueError:
                    cert_date_iso = None

    period_ym: str | None = None
    raw_period_str = _clean_text(raw_period)
    if raw_period_str and raw_period_str.lower() not in METADATA_PLACEHOLDERS:
        token = raw_period_str.split("T", 1)[0].split(" ", 1)[0]
        if not token.startswith("0001"):
            m_ym = (
                re.fullmatch(r"(\d{4})[-/年](\d{1,2})月?(?:[-/日]\d{1,2}日?)?", token)
                or re.fullmatch(r"(\d{4})(\d{2})", token)
            )
            if m_ym:
                y, mo = int(m_ym.group(1)), int(m_ym.group(2))
                if 2000 <= y <= 2100 and 1 <= mo <= 12:
                    period_ym = f"{y:04d}-{mo:02d}"

    if period_ym is None and cert_date_iso is not None:
        period_ym = cert_date_iso[:7]
    return period_ym, cert_date_iso


def extract_input_tax_cert(header: dict, direction: str, *, tax_amount: Decimal | None = None) -> dict:
    """Derive input invoice VAT certification status and tax period from a LemonCloud header."""
    empty = {
        "tax_status": None,
        "tax_cert_period_ym": None,
        "tax_cert_date": None,
        "deduction_tax_amount": None,
        "tax_cert_note": "",
    }
    if direction != "input" or not isinstance(header, dict):
        return empty
    raw_status = _clean_text(header.get("发票状态"))
    if raw_status in CLOUD_VOID_STATUSES:
        return empty

    raw_period = (
        header.get("税款所属期")
        or header.get("taxPeriodText")
        or header.get("taxPeriod")
    )
    raw_cert_date = header.get("认证日期") or header.get("issueDateText")
    period_ym, cert_date_iso = parse_tax_cert_period(raw_period, raw_cert_date)

    deduction_tax = _optional_money(
        header.get("有效抵扣税额")
        if header.get("有效抵扣税额") not in (None, "")
        else (
            header.get("deductionTaxText")
            if header.get("deductionTaxText") not in (None, "")
            else header.get("deductionTax")
        )
    )
    inv_tax = tax_amount if tax_amount is not None else _optional_money(header.get("合计税额"))

    cert_status: str | None = None
    if period_ym is not None:
        if deduction_tax is not None:
            if deduction_tax != Decimal("0"):
                cert_status = "verified_deductible"
            elif inv_tax is not None and inv_tax != Decimal("0"):
                cert_status = "non_deductible"
        elif inv_tax is None or inv_tax != Decimal("0"):
            cert_status = "verified_deductible"

    note = ""
    if cert_status is not None or period_ym is not None:
        parts: list[str] = []
        if cert_date_iso:
            parts.append(f"认证日期 {cert_date_iso}")
        if period_ym:
            parts.append(f"税款所属期 {period_ym}")
        if deduction_tax is not None and inv_tax is not None and deduction_tax != inv_tax:
            parts.append(f"有效抵扣税额 {deduction_tax}")
        if parts:
            note = f"柠檬云同步认证（{'，'.join(parts)}）"

    return {
        "tax_status": cert_status,
        "tax_cert_period_ym": period_ym,
        "tax_cert_date": cert_date_iso,
        "deduction_tax_amount": str(deduction_tax) if deduction_tax is not None else None,
        "tax_cert_note": note,
    }


def _party_code_for_tax_id(db, entity_id: int, norm_tax_id: str) -> str:
    base = f"LM-{entity_id}-{norm_tax_id}"[:40]
    existing = db.scalar(select(Party.id).where(Party.code == base))
    if not existing:
        return base
    digest = hashlib.sha256(f"{entity_id}:{norm_tax_id}".encode("utf-8")).hexdigest()[:16].upper()
    return f"LM-{entity_id}-{digest}"[:40]


def _ensure_party_role(party: Party, role: str, *, dry_run: bool) -> bool:
    roles = list(party.party_roles or [])
    if role in roles:
        return False
    if not dry_run:
        party.party_roles = list(dict.fromkeys([*roles, role]))
    return True


def resolve_or_create_party_for_tax_id(
    db,
    *,
    entity_id: int,
    direction: str,
    counterparty_name: str,
    tax_id: str | None,
    actor,
    dry_run: bool = False,
    party_cache: dict | None = None,
) -> tuple[Party | SimpleNamespace | None, str]:
    """Resolve or safely create a Party record for a normalized counterparty tax ID.

    Natural-person/individual invoices without a tax ID return (None, 'no_tax_id') and
    never create junk Party records.
    """
    norm_tax_id = normalize_tax_id(tax_id)
    if not norm_tax_id:
        return None, "no_tax_id"
    role = "supplier" if direction == "input" else "customer"
    cache = party_cache if party_cache is not None else {}
    cache_key = ("tax", entity_id, norm_tax_id)
    if cache_key in cache:
        cached = cache[cache_key]
        if isinstance(cached, Party):
            _ensure_party_role(cached, role, dry_run=dry_run)
        return cached, "matched_tax_id"

    tax_matches = list(
        db.scalars(
            select(Party)
            .where(
                Party.normalized_tax_id == norm_tax_id,
                or_(Party.entity_id == entity_id, Party.entity_id.is_(None)),
            )
            .order_by(Party.entity_id.is_(None), Party.id.asc())
        )
    )
    if tax_matches:
        party = tax_matches[0]
        _ensure_party_role(party, role, dry_run=dry_run)
        cache[cache_key] = party
        return party, "matched_tax_id"

    clean_name = (counterparty_name or "").strip()
    if clean_name:
        name_matches = list(
            db.scalars(
                select(Party)
                .where(
                    or_(Party.entity_id == entity_id, Party.entity_id.is_(None)),
                    func.lower(func.btrim(Party.name)) == clean_name.lower(),
                )
                .order_by(Party.entity_id.is_(None), Party.id.asc())
            )
        )
        if len(name_matches) == 1 and not name_matches[0].normalized_tax_id:
            party = name_matches[0]
            if not dry_run:
                party.tax_id = norm_tax_id
                party.normalized_tax_id = norm_tax_id
                _ensure_party_role(party, role, dry_run=False)
                write_audit_log(
                    db,
                    actor_user_id=getattr(actor, "id", None),
                    actor_username=getattr(actor, "username", "system"),
                    action="party.cloud_tax_id_backfill",
                    resource_type="party",
                    resource_id=party.id,
                    before_snapshot={"tax_id": None, "normalized_tax_id": None},
                    after_snapshot={"tax_id": norm_tax_id, "normalized_tax_id": norm_tax_id, "name": party.name},
                    ip_address=getattr(actor, "ip_address", None),
                    flush=False,
                )
            cache[cache_key] = party
            return party, "backfilled_party_tax_id"

    party_name = (clean_name or norm_tax_id)[:128]
    if dry_run:
        virtual = SimpleNamespace(
            id=None,
            entity_id=entity_id,
            name=party_name,
            tax_id=norm_tax_id,
            normalized_tax_id=norm_tax_id,
            party_roles=[role],
        )
        cache[cache_key] = virtual
        return virtual, "created_party"

    code = _party_code_for_tax_id(db, entity_id, norm_tax_id)
    party = Party(
        entity_id=entity_id,
        code=code,
        name=party_name,
        party_roles=[role],
        tax_id=norm_tax_id,
        normalized_tax_id=norm_tax_id,
        default_currency="CNY",
        is_active=True,
        created_by=getattr(actor, "id", None),
    )
    db.add(party)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=getattr(actor, "id", None),
        actor_username=getattr(actor, "username", "system"),
        action="party.cloud_sync_create",
        resource_type="party",
        resource_id=party.id,
        after_snapshot={"code": party.code, "name": party.name, "roles": party.party_roles, "tax_id": norm_tax_id},
        ip_address=getattr(actor, "ip_address", None),
        flush=False,
    )
    cache[cache_key] = party
    return party, "created_party"


def apply_cloud_invoice_metadata(
    db,
    inv: Invoice,
    *,
    entity_id: int,
    direction: str,
    counterparty_name: str,
    counterparty_tax_id: str | None,
    tax_cert: dict | None,
    actor,
    dry_run: bool = False,
    write_audit: bool = True,
    party_cache: dict | None = None,
) -> dict:
    """Safely enrich an invoice with counterparty tax ID (via Party) and input certification metadata.

    Never overwrites void invoices or conflicting existing tax_id / tax_status / tax_cert_period_ym.
    """
    cert = tax_cert or {}
    conflicts: list[str] = []
    before: dict[str, object] = {
        "party_id": inv.party_id,
        "tax_status": inv.tax_status,
        "tax_cert_period_ym": inv.tax_cert_period_ym,
        "tax_cert_note": inv.tax_cert_note,
    }
    after: dict[str, object] = dict(before)

    party_action = "unchanged"
    party_mutated = False
    norm_tax_id = normalize_tax_id(counterparty_tax_id)
    role = "supplier" if direction == "input" else "customer"

    if not norm_tax_id:
        party_action = "no_tax_id"
    elif inv.party_id is not None:
        current_party = db.get(Party, inv.party_id)
        if current_party is None:
            conflicts.append(f"发票已关联不存在的往来单位 ID={inv.party_id}")
        elif current_party.normalized_tax_id == norm_tax_id:
            if _ensure_party_role(current_party, role, dry_run=dry_run):
                party_mutated = True
            party_action = "unchanged"
        elif not current_party.normalized_tax_id:
            other_owner = db.scalar(
                select(Party.id).where(
                    Party.normalized_tax_id == norm_tax_id,
                    or_(Party.entity_id == entity_id, Party.entity_id.is_(None)),
                    Party.id != current_party.id,
                )
            )
            if other_owner is not None:
                conflicts.append(
                    f"税号 {norm_tax_id} 已归属其他往来单位 ID={other_owner}，与当前发票关联单位 ID={current_party.id} 冲突"
                )
            else:
                if not dry_run:
                    current_party.tax_id = norm_tax_id
                    current_party.normalized_tax_id = norm_tax_id
                    _ensure_party_role(current_party, role, dry_run=False)
                    write_audit_log(
                        db,
                        actor_user_id=getattr(actor, "id", None),
                        actor_username=getattr(actor, "username", "system"),
                        action="party.cloud_tax_id_backfill",
                        resource_type="party",
                        resource_id=current_party.id,
                        before_snapshot={"tax_id": None, "normalized_tax_id": None},
                        after_snapshot={"tax_id": norm_tax_id, "normalized_tax_id": norm_tax_id, "name": current_party.name},
                        ip_address=getattr(actor, "ip_address", None),
                        flush=False,
                    )
                party_action = "backfilled_party_tax_id"
                party_mutated = True
        else:
            conflicts.append(
                f"往来单位税号冲突（本地 {current_party.normalized_tax_id} / 云端 {norm_tax_id}），禁止静默覆盖"
            )
    else:
        resolved_party, resolve_action = resolve_or_create_party_for_tax_id(
            db,
            entity_id=entity_id,
            direction=direction,
            counterparty_name=counterparty_name or inv.counterparty_name,
            tax_id=norm_tax_id,
            actor=actor,
            dry_run=dry_run,
            party_cache=party_cache,
        )
        if resolved_party is not None:
            party_action = resolve_action
            if resolve_action in ("created_party", "backfilled_party_tax_id"):
                party_mutated = True
            after["party_id"] = resolved_party.id
            after["counterparty_tax_id"] = norm_tax_id
            if not dry_run and resolved_party.id is not None:
                inv.party_id = resolved_party.id

    cert_action = "unchanged"
    cross_period = False
    if direction == "input" and inv.tax_status != "void":
        cloud_status = cert.get("tax_status")
        cloud_period = cert.get("tax_cert_period_ym")
        cloud_note = str(cert.get("tax_cert_note") or "")
        if cloud_status is not None or cloud_period is not None:
            if inv.tax_status == "pending":
                changed_cert = False
                if cloud_status is not None and inv.tax_status != cloud_status:
                    after["tax_status"] = cloud_status
                    if not dry_run:
                        inv.tax_status = cloud_status
                    changed_cert = True
                if cloud_period is not None and inv.tax_cert_period_ym != cloud_period:
                    after["tax_cert_period_ym"] = cloud_period
                    if not dry_run:
                        inv.tax_cert_period_ym = cloud_period
                    changed_cert = True
                if cloud_note and not (inv.tax_cert_note or "").strip():
                    after["tax_cert_note"] = cloud_note
                    if not dry_run:
                        inv.tax_cert_note = cloud_note
                    changed_cert = True
                if changed_cert:
                    cert_action = "updated"
            elif cloud_status in (None, inv.tax_status):
                if cloud_period is not None:
                    if not inv.tax_cert_period_ym:
                        after["tax_cert_period_ym"] = cloud_period
                        if not dry_run:
                            inv.tax_cert_period_ym = cloud_period
                        if cloud_note and not (inv.tax_cert_note or "").strip():
                            after["tax_cert_note"] = cloud_note
                            if not dry_run:
                                inv.tax_cert_note = cloud_note
                        cert_action = "updated_period"
                    elif inv.tax_cert_period_ym != cloud_period:
                        conflicts.append(
                            f"进项认证所属期冲突（本地 {inv.tax_cert_period_ym} / 云端 {cloud_period}），禁止静默覆盖"
                        )
            else:
                conflicts.append(
                    f"进项认证状态冲突（本地 {inv.tax_status} / 云端 {cloud_status}），禁止静默覆盖"
                )
            eff_period = after.get("tax_cert_period_ym")
            if eff_period and inv.period_ym and str(eff_period) != str(inv.period_ym):
                cross_period = True

    inv_changed = (
        party_action in ("matched_tax_id", "backfilled_party_tax_id", "created_party")
        and before["party_id"] is None
    ) or cert_action in ("updated", "updated_period") or (
        party_action == "backfilled_party_tax_id" and before["party_id"] is not None
    )

    if inv_changed and write_audit and not dry_run:
        write_audit_log(
            db,
            actor_user_id=getattr(actor, "id", None),
            actor_username=getattr(actor, "username", "system"),
            action="invoice.cloud_metadata_backfill",
            resource_type="invoice",
            resource_id=inv.id,
            before_snapshot=before,
            after_snapshot=after,
            ip_address=getattr(actor, "ip_address", None),
            flush=False,
        )

    return {
        "changed": inv_changed,
        "party_action": party_action,
        "party_mutated": party_mutated,
        "cert_action": cert_action,
        "cross_period": cross_period,
        "conflicts": conflicts,
        "before": before,
        "after": after,
    }


def invalid(message):
    raise AppError("CLOUD_INVOICE_REVIEW", message, status_code=409)


def money(value):
    try:
        n = Decimal(str(value).replace(",", "").strip())
        if not n.is_finite() or n != n.quantize(Decimal("0.01")):
            raise ValueError()
        return n
    except (InvalidOperation, ValueError):
        invalid("云端金额格式异常，请人工核对")


LINE_DIMENSION_SPEC_KEYS = ("model", "规格型号", "spec", "specification")
LINE_DIMENSION_UNIT_KEYS = ("unit", "单位")
LINE_DIMENSION_QTY_KEYS = ("quality", "quantity", "数量", "qty")
LINE_DIMENSION_PRICE_KEYS = ("price", "unitPrice", "unit_price", "单价")
DATE_LIKE_MIN = Decimal("19000101")
DATE_LIKE_MAX = Decimal("21001231")


def _first_dimension_value(row: dict, keys: tuple[str, ...]) -> object:
    if not isinstance(row, dict):
        return None
    for key in keys:
        if key in row and not _is_placeholder(row.get(key)):
            return row.get(key)
    return None


def _dimension_text(row: dict, keys: tuple[str, ...], max_length: int) -> str | None:
    raw = _first_dimension_value(row, keys)
    if raw is None:
        return None
    text = _clean_text(raw)
    if not text or text.lower() in METADATA_PLACEHOLDERS:
        return None
    return text[:max_length]


def _dimension_decimal(raw: object) -> tuple[Decimal | None, str | None]:
    if raw is None:
        return None, None
    if isinstance(raw, bool):
        return None, "non_numeric"
    text = str(raw).strip() if isinstance(raw, (int, float, Decimal)) else _clean_text(raw).replace(",", "")
    if not text or text.lower() in METADATA_PLACEHOLDERS:
        return None, None
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError):
        return None, "non_numeric"
    if not dec.is_finite():
        return None, "non_finite"
    # Some ACC input entries (e.g. toll invoices) carry dates in quality/price.
    if dec == dec.to_integral_value() and DATE_LIKE_MIN <= abs(dec) <= DATE_LIKE_MAX:
        return None, "date_like_value"
    return dec, None


def _decimal_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def extract_line_dimensions(row: dict, *, amount_excl_tax: Decimal, tax_amount: Decimal) -> tuple[dict, list[str]]:
    """Extract and validate spec/unit/quantity/unit_price from one ACC entry row.

    Returns (dimensions, reasons). Invalid or inconsistent values become None so a
    wrong number is never written; reasons are stable tokens for statistics.
    """
    reasons: list[str] = []
    spec = _dimension_text(row, LINE_DIMENSION_SPEC_KEYS, 120)
    unit = _dimension_text(row, LINE_DIMENSION_UNIT_KEYS, 30)
    quantity, qty_reason = _dimension_decimal(_first_dimension_value(row, LINE_DIMENSION_QTY_KEYS))
    if qty_reason:
        reasons.append(f"quantity_{qty_reason}")
    unit_price, price_reason = _dimension_decimal(_first_dimension_value(row, LINE_DIMENSION_PRICE_KEYS))
    if price_reason:
        reasons.append(f"unit_price_{price_reason}")
    if quantity is not None and unit_price is not None:
        product = quantity * unit_price
        net = Decimal(str(amount_excl_tax))
        gross = net + Decimal(str(tax_amount))
        tolerance = max(Decimal("0.05"), abs(net) * Decimal("0.001"))
        if not any(abs(abs(product) - abs(target)) <= tolerance for target in (net, gross)):
            reasons.append("qty_price_amount_mismatch")
            quantity = None
            unit_price = None
    dims = {
        "spec": spec,
        "unit": unit,
        "quantity": _decimal_text(quantity) if quantity is not None else None,
        "unit_price": _decimal_text(unit_price) if unit_price is not None else None,
    }
    return dims, reasons


def normalize(entity_id, direction, period_id, number, header, entries):
    raw_status = str(header.get("发票状态") or "").strip()
    if raw_status not in NORMAL_CLOUD_STATUSES and raw_status not in RED_FLUSHED_BLUE_STATUSES:
        invalid("仅支持正常或已红冲的蓝字发票及正常红字发票，作废或异常状态需人工处理")
    try:
        issued = date.fromisoformat(str(header["开票日期"])[:10]).isoformat()
    except (KeyError, ValueError):
        invalid("开票日期缺失或格式异常")
    partner = header.get("供应商名称" if direction == "input" else "客户名称")
    if not partner or not header.get("发票种类") or not entries:
        invalid("发票抬头、票种或商品明细缺失")
    lines = []
    for row in entries:
        if str(row.get("发票号码")) != number or str(row.get("开票日期"))[:10] != issued:
            invalid("发票明细与主表不一致")
        name = str(row.get("ename") or "").strip()
        rate = str(row.get("taxRateText") or "").strip()
        if not name:
            invalid("明细名称或税率不明确，需人工处理")
        if re.fullmatch(r"\d+(?:\.\d+)?%", rate):
            tax_rate = Decimal(rate[:-1]) / 100
            treatment = None
        elif rate in EXPLICIT_TAX_TREATMENTS:
            tax_rate = Decimal("0")
            treatment = EXPLICIT_TAX_TREATMENTS[rate]
        else:
            invalid("明细名称或税率不明确，需人工处理")
        net, tax = money(row.get("金额")), money(row.get("税额"))
        if net == 0 or not 0 <= tax_rate <= 1:
            invalid("红字或异常金额需人工处理")
        if treatment is not None:
            if tax != 0:
                invalid("不征税/免税/零税率明细税额必须为 0，请人工核对")
        elif (net > 0 and tax < 0) or (net < 0 and tax > 0):
            invalid("红字或异常金额需人工处理")
        dims, _dimension_reasons = extract_line_dimensions(row, amount_excl_tax=net, tax_amount=tax)
        line = {"item_name": name, "tax_rate": str(tax_rate), "tax_treatment": treatment,
                "amount_excl_tax": str(net), "tax_amount": str(tax)}
        line.update({key: value for key, value in dims.items() if value is not None})
        lines.append(line)
    net = sum((Decimal(x["amount_excl_tax"]) for x in lines), Decimal(0))
    tax = sum((Decimal(x["tax_amount"]) for x in lines), Decimal(0))
    if net != money(header.get("合计金额")) or tax != money(header.get("合计税额")) or net + tax != money(header.get("价税合计")):
        invalid("明细合计与云端发票主表不一致")
    is_red = (net + tax) < Decimal("0")
    if is_red:
        if raw_status in RED_FLUSHED_BLUE_STATUSES:
            invalid("仅支持状态正常的红字发票，异常状态需人工处理")
        if any(Decimal(x["amount_excl_tax"]) > 0 or Decimal(x["tax_amount"]) > 0 for x in lines):
            invalid("红字发票明细金额与税额需同为负数，请人工核对")
    else:
        if net <= Decimal("0") or tax < Decimal("0"):
            invalid("蓝字发票合计金额异常，请人工核对")
        has_negative_line = any(
            Decimal(x["amount_excl_tax"]) < 0 or Decimal(x["tax_amount"]) < 0 for x in lines
        )
        if has_negative_line:
            # Commercial discount lines on a normal blue VAT invoice are negative lines
            # paired with positive goods/service lines of the same tax rate & treatment.
            bucket_net: dict[tuple[str, str | None], Decimal] = defaultdict(Decimal)
            bucket_tax: dict[tuple[str, str | None], Decimal] = defaultdict(Decimal)
            bucket_has_pos: dict[tuple[str, str | None], bool] = defaultdict(bool)
            bucket_has_neg: dict[tuple[str, str | None], bool] = defaultdict(bool)
            for x in lines:
                key = (x["tax_rate"], x["tax_treatment"])
                ln_net = Decimal(x["amount_excl_tax"])
                ln_tax = Decimal(x["tax_amount"])
                bucket_net[key] += ln_net
                bucket_tax[key] += ln_tax
                if ln_net > 0:
                    bucket_has_pos[key] = True
                elif ln_net < 0:
                    bucket_has_neg[key] = True
            for key, has_neg in bucket_has_neg.items():
                if has_neg and (not bucket_has_pos[key] or bucket_net[key] < 0 or bucket_tax[key] < 0):
                    invalid("蓝字发票负数折扣行无法与同税率正数明细对应，请人工核对")
    snapshot = {"source": "ningmengyun_acc_snapshot", "entity_id": entity_id, "direction": direction,
            "period_id": period_id, "invoice_no": number, "invoice_code": str(header.get("发票代码") or ""),
            "invoice_type": str(header["发票种类"]), "issue_date": issued,
            "counterparty_name": str(partner), "is_red": is_red, "lines": lines, "total": str(net + tax)}
    counterparty_tax_id = extract_counterparty_tax_id(header)
    if counterparty_tax_id:
        snapshot["counterparty_tax_id"] = counterparty_tax_id
    tax_cert = extract_input_tax_cert(header, direction, tax_amount=tax)
    if tax_cert["tax_status"]:
        snapshot["tax_status"] = tax_cert["tax_status"]
    if tax_cert["tax_cert_period_ym"]:
        snapshot["tax_cert_period_ym"] = tax_cert["tax_cert_period_ym"]
    if tax_cert["tax_cert_date"]:
        snapshot["tax_cert_date"] = tax_cert["tax_cert_date"]
    if tax_cert["deduction_tax_amount"] is not None:
        snapshot["deduction_tax_amount"] = tax_cert["deduction_tax_amount"]
    if tax_cert["tax_cert_note"]:
        snapshot["tax_cert_note"] = tax_cert["tax_cert_note"]
    # Keep the provider's unmodified note as source evidence, including any
    # explicitly stated blue-invoice reference. Never infer a link from amount.
    if header.get("备注"):
        snapshot["source_remark"] = str(header["备注"])
    return snapshot


def encoded(snapshot):
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def invoice_remark(snapshot, fallback):
    """Use the full note only if the invoice field accepts it; the snapshot keeps the full source."""
    note = snapshot.get("source_remark") or ""
    return note if len(note) <= 1000 else fallback


def restore_cloud_offsets(db, entity_id, direction, actor):
    """Link red invoices by explicit remark number first, then unique 6-month same-party same-amount match."""
    from datetime import timedelta
    from app.modules.treasury.invoice_anomalies import extract_original_ref
    from app.modules.foundation.service import write_audit_log
    from sqlalchemy import func
    db.flush()
    reds = db.scalars(select(Invoice).where(
        Invoice.entity_id == entity_id, Invoice.direction == direction, Invoice.is_red.is_(True),
        Invoice.source_system == "ningmengyun_acc", Invoice.original_invoice_id.is_(None),
        Invoice.tax_status != "void").order_by(Invoice.id).with_for_update()).all()
    count = 0
    # Resolve explicit references before any same-amount heuristic, regardless of import order.
    refs = [(red, *extract_original_ref(red.remark)) for red in reds]
    refs.sort(key=lambda row: not (row[2] or row[0].original_invoice_no))
    for red, code, parsed_number in refs:
        number = parsed_number or red.original_invoice_no
        party = (red.counterparty_name or "").strip()
        if not party:
            continue
        blue = None
        reason = ""
        if number:
            if red.original_invoice_no and red.original_invoice_no != number:
                continue
            cand = db.scalar(select(Invoice).where(
                Invoice.entity_id == entity_id, Invoice.direction == direction, Invoice.invoice_no == number,
                Invoice.is_red.is_(False), Invoice.tax_status != "void").with_for_update())
            if cand and (not code or code == cand.invoice_code) and cand.issue_date <= red.issue_date:
                if (cand.counterparty_name or "").strip() == party and red.currency_code == cand.currency_code:
                    blue = cand
                    reason = "柠檬云原备注明确指定原蓝票" if parsed_number else "按已记录的原蓝票号码关联"
        else:
            earliest = red.issue_date - timedelta(days=183)
            candidates = db.scalars(
                select(Invoice)
                .where(
                    Invoice.entity_id == entity_id,
                    Invoice.direction == direction,
                    Invoice.is_red.is_(False),
                    Invoice.tax_status != "void",
                    Invoice.currency_code == red.currency_code,
                    func.trim(Invoice.counterparty_name) == party,
                    Invoice.issue_date >= earliest,
                    Invoice.issue_date <= red.issue_date,
                    Invoice.total_amount == -red.total_amount,
                    Invoice.tax_amount == -red.tax_amount,
                    Invoice.amount_excl_tax == -red.amount_excl_tax,
                )
                .order_by(Invoice.id)
                .with_for_update()
            ).all()
            unclaimed_blues = [
                cand for cand in candidates
                if not db.scalar(
                    select(Invoice.id).where(
                        Invoice.original_invoice_id == cand.id,
                        Invoice.is_red.is_(True),
                        Invoice.tax_status != "void",
                    ).limit(1)
                )
            ]
            if len(unclaimed_blues) == 1:
                blue = unclaimed_blues[0]
                number = blue.invoice_no
                reason = "同抬头同额6个月内唯一蓝票自动关联"
        if not blue:
            continue
        used = db.scalar(select(func.sum(Invoice.total_amount)).where(
            Invoice.original_invoice_id == blue.id, Invoice.is_red.is_(True), Invoice.tax_status != "void")) or 0
        if blue.total_amount + used + red.total_amount < 0:
            continue
        old = red.original_invoice_no
        red.original_invoice_no, red.original_invoice_id = number, blue.id
        db.flush()
        write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
            action="invoice.link_original", resource_type="invoice", resource_id=red.id,
            before_snapshot={"original_invoice_no":old,"original_invoice_id":None},
            after_snapshot={"original_invoice_no":number,"original_invoice_id":blue.id,
                            "reason":reason}, ip_address=actor.ip_address, flush=False)
        count += 1
    return count


def same_invoice_lines(snapshot_lines, local_lines):
    """Compare all lines with multiplicity and exact decimal values."""
    source = Counter((str(l['item_name']).strip(), Decimal(str(l['amount_excl_tax'])),
                      Decimal(str(l['tax_amount'])), Decimal(str(l['tax_rate']))) for l in snapshot_lines)
    local = Counter((l.item_name.strip(), l.amount_excl_tax, l.tax_amount, l.tax_rate) for l in local_lines)
    return bool(source) and source == local


def preview(db, entity, direction, period_id, number):
    header, entries = read_invoice_snapshot(entity, direction, period_id, number)
    snapshot = normalize(entity.id, direction, period_id, number, header, entries)
    digest = hashlib.sha256(encoded(snapshot)).hexdigest()
    existing = db.scalar(select(Invoice.id).where(Invoice.entity_id == entity.id,
                         Invoice.direction == direction, Invoice.invoice_no == number))
    return snapshot, digest, existing


def confirm(db, storage, entity, direction, period_id, number, digest, actor):
    # Re-read the provider before taking the local write lock.
    snapshot, actual, _ = preview(db, entity, direction, period_id, number)
    if actual != digest:
        invalid("云端数据已变化，请重新预览")
    from app.modules.foundation.models import Entity
    db.execute(select(Entity.id).where(Entity.id == entity.id).with_for_update()).one()
    existing = db.scalar(select(Invoice.id).where(Invoice.entity_id == entity.id,
                         Invoice.direction == direction, Invoice.invoice_no == number))
    if existing:
        invalid("本地已存在该发票，请在发票台账核对")
    content = encoded(snapshot)
    ef, _ = evidence.archive_evidence_file(
        db, storage, data=content, filename=f"cloud-finance-{direction}-{number}.json",
        content_type="application/json", file_category="cloud_invoice_snapshot",
        entity_id=entity.id, actor=actor, commit=False)
    payload = InvoiceCreateRequest(entity_id=entity.id, invoice_no=number,
        invoice_code=snapshot["invoice_code"], invoice_type=snapshot["invoice_type"],
        is_red=snapshot["is_red"],
        issue_date=snapshot["issue_date"], counterparty_name=snapshot["counterparty_name"],
        currency_code="CNY", exchange_rate="1", lines=snapshot["lines"],
        remark=invoice_remark(snapshot, ""))
    invoice = treasury.create_invoice(db, direction=direction, payload=payload, actor=actor, commit=False)
    invoice.source_system = "ningmengyun_acc"
    party_mutated = False
    if snapshot.get("counterparty_tax_id") or snapshot.get("tax_status") or snapshot.get("tax_cert_period_ym"):
        meta_res = apply_cloud_invoice_metadata(
            db,
            invoice,
            entity_id=entity.id,
            direction=direction,
            counterparty_name=snapshot["counterparty_name"],
            counterparty_tax_id=snapshot.get("counterparty_tax_id"),
            tax_cert={
                "tax_status": snapshot.get("tax_status"),
                "tax_cert_period_ym": snapshot.get("tax_cert_period_ym"),
                "tax_cert_note": snapshot.get("tax_cert_note") or "",
            },
            actor=actor,
            dry_run=False,
            write_audit=False,
        )
        party_mutated = bool(meta_res["party_mutated"])
    db.add(EvidenceLink(evidence_file_id=ef.id, target_type="invoice", target_id=str(invoice.id),
                        relation_role="cloud_snapshot", created_by=actor.id))
    restore_cloud_offsets(db, entity.id, direction, actor)
    db.commit()
    if party_mutated:
        invalidate_cache("foundation:parties")
    return {"invoice_id": invoice.id, "snapshot_id": ef.id, "original_pending": True}


def classify_raw_invoices(db, entity, direction, period_id, headers, all_entries, truncated: bool = False):
    """Classify raw LemonCloud invoice headers & entry lines into new/duplicate/mismatch/review."""
    entries_by_no: dict[str, list[dict]] = {}
    for row in all_entries:
        if not isinstance(row, dict):
            continue
        no = str(row.get("发票号码") or "").strip()
        if no:
            entries_by_no.setdefault(no, []).append(row)

    numbers = sorted({str(h.get("发票号码") or "").strip() for h in headers if isinstance(h, dict) and str(h.get("发票号码") or "").strip()})
    local_map = {
        inv.invoice_no: inv
        for inv in db.scalars(
            select(Invoice).where(
                Invoice.entity_id == entity.id,
                Invoice.direction == direction,
                Invoice.invoice_no.in_(numbers),
            )
        )
    } if numbers else {}
    local_lines = defaultdict(list)
    if local_map:
        for line in db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id.in_([i.id for i in local_map.values()]))):
            local_lines[line.invoice_id].append(line)

    counts = {"total": 0, "new": 0, "duplicate": 0, "mismatch": 0, "review": 0}
    items = []
    latest_issue_date: str | None = None
    latest_entry_date: str | None = None
    for h in headers:
        if not isinstance(h, dict):
            continue
        no = str(h.get("发票号码") or "").strip()
        if not no:
            continue
        counts["total"] += 1
        raw_total = str(h.get("价税合计") or "")
        raw_date = str(h.get("开票日期") or "")[:10]
        raw_entry_date = str(h.get("录入日期") or h.get("entryDate") or "")[:10]
        if len(raw_date) == 10 and (latest_issue_date is None or raw_date > latest_issue_date):
            latest_issue_date = raw_date
        if len(raw_entry_date) == 10 and (latest_entry_date is None or raw_entry_date > latest_entry_date):
            latest_entry_date = raw_entry_date
        raw_partner = str(h.get("供应商名称" if direction == "input" else "客户名称") or "")
        raw_status = str(h.get("发票状态") or "")
        existing = local_map.get(no)

        try:
            snapshot = normalize(entity.id, direction, period_id, no, h, entries_by_no.get(no, []))
            digest = hashlib.sha256(encoded(snapshot)).hexdigest()
        except AppError as exc:
            if existing is not None:
                is_cloud_void = raw_status.strip() in ("作废", "已作废")
                if is_cloud_void and existing.tax_status == "void":
                    counts["duplicate"] += 1
                    items.append({
                        "invoice_no": no,
                        "issue_date": raw_date,
                        "counterparty_name": raw_partner,
                        "cloud_total": raw_total,
                        "local_total": str(existing.total_amount),
                        "cloud_status": raw_status,
                        "classification": "duplicate",
                        "reason": "本地与云端均已标记作废，自动跳过",
                        "existing_id": existing.id,
                        "digest": None,
                    })
                    continue
                if is_cloud_void and existing.tax_status != "void":
                    counts["mismatch"] += 1
                    items.append({
                        "invoice_no": no,
                        "issue_date": raw_date,
                        "counterparty_name": raw_partner,
                        "cloud_total": raw_total,
                        "local_total": str(existing.total_amount),
                        "cloud_status": raw_status,
                        "classification": "mismatch",
                        "reason": f"云端发票已作废，本地台账状态为 {existing.tax_status}，禁止静默覆盖，请人工核对后在台账确认作废",
                        "existing_id": existing.id,
                        "digest": None,
                    })
                    continue
                counts["mismatch"] += 1
                items.append({
                    "invoice_no": no,
                    "issue_date": raw_date,
                    "counterparty_name": raw_partner,
                    "cloud_total": raw_total,
                    "local_total": str(existing.total_amount),
                    "cloud_status": raw_status,
                    "classification": "mismatch",
                    "reason": f"本地已存在，云端状态/明细需核对：{exc.message}",
                    "existing_id": existing.id,
                    "digest": None,
                })
            else:
                counts["review"] += 1
                items.append({
                    "invoice_no": no,
                    "issue_date": raw_date,
                    "counterparty_name": raw_partner,
                    "cloud_total": raw_total,
                    "local_total": None,
                    "cloud_status": raw_status,
                    "classification": "review",
                    "reason": exc.message,
                    "existing_id": None,
                    "digest": None,
                })
            continue

        cloud_total_dec = Decimal(snapshot["total"])
        if existing is not None:
            same_total = Decimal(str(existing.total_amount)) == cloud_total_dec
            same_date = existing.issue_date.isoformat() == snapshot["issue_date"]
            same_lines = same_invoice_lines(snapshot['lines'], local_lines[existing.id])
            same_partner = (existing.counterparty_name or '').strip() == snapshot['counterparty_name'].strip()
            same_red = bool(existing.is_red) == bool(snapshot["is_red"])
            if same_total and same_date and same_lines and same_partner and same_red:
                counts["duplicate"] += 1
                dup_item = {
                    "invoice_no": no,
                    "issue_date": snapshot["issue_date"],
                    "counterparty_name": snapshot["counterparty_name"],
                    "counterparty_tax_id": snapshot.get("counterparty_tax_id"),
                    "tax_status": snapshot.get("tax_status"),
                    "tax_cert_period_ym": snapshot.get("tax_cert_period_ym"),
                    "cloud_total": snapshot["total"],
                    "local_total": str(existing.total_amount),
                    "cloud_status": raw_status,
                    "classification": "duplicate",
                    "reason": "本地已存在且金额、日期、对方及明细一致，自动跳过",
                    "existing_id": existing.id,
                    "digest": digest,
                }
                if snapshot.get("counterparty_tax_id") or snapshot.get("tax_status") or snapshot.get("tax_cert_period_ym"):
                    dup_item["_metadata_patch"] = {
                        "existing_id": existing.id,
                        "counterparty_name": snapshot["counterparty_name"],
                        "counterparty_tax_id": snapshot.get("counterparty_tax_id"),
                        "tax_cert": {
                            "tax_status": snapshot.get("tax_status"),
                            "tax_cert_period_ym": snapshot.get("tax_cert_period_ym"),
                            "tax_cert_note": snapshot.get("tax_cert_note") or "",
                        },
                    }
                items.append(dup_item)
            else:
                diffs = []
                if not same_total:
                    diffs.append(f"金额不一致（云端 {snapshot['total']} / 本地 {existing.total_amount}）")
                if not same_date:
                    diffs.append(f"日期不一致（云端 {snapshot['issue_date']} / 本地 {existing.issue_date.isoformat()}）")
                if not same_lines:
                    diffs.append("品名、税率或明细金额不一致")
                if not same_partner:
                    diffs.append("交易对方名称不一致")
                if not same_red:
                    diffs.append("红蓝字标识不一致")
                counts["mismatch"] += 1
                items.append({
                    "invoice_no": no,
                    "issue_date": snapshot["issue_date"],
                    "counterparty_name": snapshot["counterparty_name"],
                    "cloud_total": snapshot["total"],
                    "local_total": str(existing.total_amount),
                    "cloud_status": raw_status,
                    "classification": "mismatch",
                    "reason": "；".join(diffs),
                    "existing_id": existing.id,
                    "digest": digest,
                })
        else:
            counts["new"] += 1
            items.append({
                "invoice_no": no,
                "issue_date": snapshot["issue_date"],
                "counterparty_name": snapshot["counterparty_name"],
                "cloud_total": snapshot["total"],
                "local_total": None,
                "cloud_status": raw_status,
                "classification": "new",
                "reason": "可入统一发票池（PDF 原件待补充）",
                "existing_id": None,
                "digest": digest,
                "_snapshot": snapshot,
            })

    return {
        "summary": counts,
        "items": items,
        "truncated": truncated,
        "latest_issue_date": latest_issue_date,
        "latest_entry_date": latest_entry_date,
    }


def preview_period(db, entity, direction, period_id):
    """Classify every invoice in a LemonCloud period into new/duplicate/mismatch/review."""
    headers, all_entries, truncated = read_period_invoices(entity, direction, period_id)
    return classify_raw_invoices(db, entity, direction, period_id, headers, all_entries, truncated)


def preview_periods_bulk(db, entity, direction, periods_slice: list[dict]) -> dict[str, dict] | None:
    """Read a contiguous span of calendar months in one paginated LemonCloud query and classify per month.

    Returns `None` if the combined span hits provider pagination truncation so the caller
    can safely fall back to per-period queries.
    """
    if not periods_slice:
        return {}
    first_y, first_m = int(periods_slice[0]["year"]), int(periods_slice[0]["month"])
    last_y, last_m = int(periods_slice[-1]["year"]), int(periods_slice[-1]["month"])
    start_d = f"{first_y:04d}-{first_m:02d}-01"
    end_d = f"{last_y:04d}-{last_m:02d}-{calendar.monthrange(last_y, last_m)[1]:02d}"

    headers, all_entries, truncated = read_invoices_by_date_range(entity, direction, start_d, end_d)
    if truncated:
        return None

    target_yms = [f"{int(p['year']):04d}-{int(p['month']):02d}" for p in periods_slice]
    fallback_ym = target_yms[-1]
    target_ym_set = set(target_yms)

    headers_by_ym: dict[str, list[dict]] = {ym: [] for ym in target_yms}
    entries_by_no: dict[str, list[dict]] = {}
    for row in all_entries:
        if not isinstance(row, dict):
            continue
        no = str(row.get("发票号码") or "").strip()
        if no:
            entries_by_no.setdefault(no, []).append(row)

    for h in headers:
        if not isinstance(h, dict):
            continue
        ym = str(h.get("开票日期") or "")[:7]
        bucket_ym = ym if ym in target_ym_set else fallback_ym
        headers_by_ym[bucket_ym].append(h)

    out: dict[str, dict] = {}
    for p in periods_slice:
        ym = f"{int(p['year']):04d}-{int(p['month']):02d}"
        pid = int(p["id"])
        ym_headers = headers_by_ym.get(ym, [])
        ym_nos = {
            str(h.get("发票号码") or "").strip()
            for h in ym_headers
            if str(h.get("发票号码") or "").strip()
        }
        ym_entries = [row for no in ym_nos for row in entries_by_no.get(no, [])]
        out[ym] = classify_raw_invoices(db, entity, direction, pid, ym_headers, ym_entries, False)
    return out


def confirm_batch(
    db,
    storage,
    entity,
    direction,
    period_id,
    requested_items,
    actor,
    *,
    preloaded_preview: dict | None = None,
):
    """Import explicitly confirmed 'new' invoices from one period into the unified pool."""
    # Re-read the period once before taking the write lock unless caller just previewed it in-process.
    data = preloaded_preview if preloaded_preview is not None else preview_period(db, entity, direction, period_id)
    by_no = {item["invoice_no"]: item for item in data["items"]}

    from app.modules.foundation.models import Entity
    db.execute(select(Entity.id).where(Entity.id == entity.id).with_for_update()).one()

    imported: list[dict] = []
    skipped_duplicate: list[str] = []
    failed: list[dict] = []
    party_cache: dict = {}
    any_party_mutated = False

    for req in requested_items:
        no = req["number"]
        expected_digest = req["digest"]
        item = by_no.get(no)
        if not item:
            failed.append({"invoice_no": no, "reason": "云端本期列表中未找到该发票"})
            continue
        if item["classification"] == "duplicate":
            skipped_duplicate.append(no)
            continue
        if item["classification"] != "new" or not item.get("_snapshot"):
            failed.append({"invoice_no": no, "reason": item["reason"]})
            continue
        if item["digest"] != expected_digest:
            failed.append({"invoice_no": no, "reason": "云端发票数据已变化，请重新预检"})
            continue
        existing = db.scalar(
            select(Invoice.id).where(
                Invoice.entity_id == entity.id,
                Invoice.direction == direction,
                Invoice.invoice_no == no,
            )
        )
        if existing:
            skipped_duplicate.append(no)
            continue

        snapshot = item["_snapshot"]
        content = encoded(snapshot)
        ef, _ = evidence.archive_evidence_file(
            db, storage, data=content, filename=f"cloud-finance-{direction}-{no}.json",
            content_type="application/json", file_category="cloud_invoice_snapshot",
            entity_id=entity.id, actor=actor, commit=False,
        )
        payload = InvoiceCreateRequest(
            entity_id=entity.id, invoice_no=no,
            invoice_code=snapshot["invoice_code"], invoice_type=snapshot["invoice_type"],
            is_red=snapshot["is_red"],
            issue_date=snapshot["issue_date"], counterparty_name=snapshot["counterparty_name"],
            currency_code="CNY", exchange_rate="1", lines=snapshot["lines"],
            remark=invoice_remark(snapshot, ""),
        )
        import_ctx = (entity, 2, {"CNY": 2})
        inv = treasury.create_invoice(db, direction=direction, payload=payload, actor=actor, commit=False, import_context=import_ctx)
        inv.source_system = "ningmengyun_acc"
        if snapshot.get("counterparty_tax_id") or snapshot.get("tax_status") or snapshot.get("tax_cert_period_ym"):
            meta_res = apply_cloud_invoice_metadata(
                db,
                inv,
                entity_id=entity.id,
                direction=direction,
                counterparty_name=snapshot["counterparty_name"],
                counterparty_tax_id=snapshot.get("counterparty_tax_id"),
                tax_cert={
                    "tax_status": snapshot.get("tax_status"),
                    "tax_cert_period_ym": snapshot.get("tax_cert_period_ym"),
                    "tax_cert_note": snapshot.get("tax_cert_note") or "",
                },
                actor=actor,
                dry_run=False,
                write_audit=False,
                party_cache=party_cache,
            )
            any_party_mutated = any_party_mutated or bool(meta_res["party_mutated"])
        db.add(EvidenceLink(
            evidence_file_id=ef.id, target_type="invoice", target_id=str(inv.id),
            relation_role="cloud_snapshot", created_by=actor.id,
        ))
        imported.append({"invoice_no": no, "invoice_id": inv.id, "snapshot_id": ef.id})

    if imported:
        restore_cloud_offsets(db, entity.id, direction, actor)
    db.commit()
    if any_party_mutated:
        invalidate_cache("foundation:parties")
    return {
        "imported_count": len(imported),
        "skipped_duplicate_count": len(skipped_duplicate),
        "failed_count": len(failed),
        "imported": imported,
        "skipped_duplicate": skipped_duplicate,
        "failed": failed,
        "original_pending": True,
    }
