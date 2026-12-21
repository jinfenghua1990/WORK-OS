"""Source-backed auxiliary accounting references for historical vouchers."""
from datetime import date, datetime
from decimal import Decimal
from collections import defaultdict
import hashlib
import json

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String, UniqueConstraint, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.database import Base
from app.core.errors import AppError
from .historical import HistoricalVoucher


class HistoricalAuxiliary(Base):
    __tablename__ = "historical_auxiliary_snapshots"
    __table_args__ = (UniqueConstraint("entity_id", name="uq_historical_auxiliary_entity"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), nullable=False)
    subjects: Mapped[dict] = mapped_column(JSONB, nullable=False)
    masters: Mapped[dict] = mapped_column(JSONB, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def parse_auxiliary(data: bytes, account: str):
    try:
        doc = json.loads(data)
        if doc["account"] != account or doc["source"] != "lemon_acc_auxiliary":
            raise ValueError()
        subjects, masters = doc["subjects"], doc["masters"]
        if not isinstance(subjects, dict) or not isinstance(masters, dict) or not subjects or not masters:
            raise ValueError()
        for code, kind in subjects.items():
            if not code.isdigit() or kind not in masters:
                raise ValueError()
        for items in masters.values():
            if not isinstance(items, dict) or any(not key.isdigit() or not isinstance(v, dict)
                or not isinstance(v.get("code"), str) or not isinstance(v.get("name"), str)
                for key, v in items.items()):
                raise ValueError()
        return subjects, masters, hashlib.sha256(data).hexdigest()
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AppError("AUXILIARY_INVALID", "辅助核算快照格式或主体无效", status_code=422) from exc


def resolve_auxiliary(line, subjects, masters):
    raw_id = str((line.get("source") or {}).get("辅助核算ID串") or "")
    code = str(line.get("subject_code") or "")
    matches = [prefix for prefix in subjects if code.startswith(prefix)]
    kind = subjects[max(matches, key=len)] if matches else ""
    return raw_id, code, kind, masters.get(kind, {}).get(raw_id)


def party_candidates(master, parties):
    """Prefer exact tax IDs when provided; otherwise require exact names."""
    if not master:
        return []
    tax_id = str(master.get("tax_id") or "").strip().upper()
    name = str(master.get("name") or "").strip()
    return [p.id for p in parties if (str(p.normalized_tax_id or "").strip().upper() == tax_id
            if tax_id else bool(name) and p.name.strip() == name)]


def historical_party_proposals(rows, parties, entity_id):
    """Prepare only source-backed customer/supplier masters, without changing existing parties."""
    grouped = {}
    roles = {"10001": "customer", "10002": "supplier"}
    for row in rows:
        kind, source_id = row["type_code"], row["source_id"]
        if kind not in roles or not row["resolved"]:
            continue
        key = (kind, source_id)
        if key not in grouped:
            grouped[key] = {"key": f"{kind}:{source_id}", "source_id": source_id, "type_code": kind,
                "code": f"LH-{entity_id}-{kind}-{source_id}", "name": row["name"],
                "tax_id": row["tax_id"], "role": roles[kind], "lines": 0}
        grouped[key]["lines"] += 1
    proposals = list(grouped.values())
    for p in proposals:
        tax = p["tax_id"].strip().upper()
        name = p["name"].strip()
        matches = [x for x in parties if x.entity_id in (None, entity_id) and
            ((tax and (x.normalized_tax_id or "").upper() == tax) or
             (name and x.name.strip() == name))]
        code_used = any(x.code == p["code"] for x in parties)
        duplicate_source = any(q is not p and ((tax and q["tax_id"].strip().upper() == tax) or
            (name and q["name"].strip() == name)) for q in proposals)
        if matches:
            p["status"] = "已有档案待核角色" if len(matches) == 1 else "多个档案待核"
            p["existing_ids"] = [x.id for x in matches]
        elif code_used or duplicate_source or not name or len(name) > 128:
            p["status"], p["existing_ids"] = "资料冲突待核", []
        else:
            p["status"], p["existing_ids"] = "可创建", []
    return sorted(proposals, key=lambda p: (p["type_code"], p["source_id"]))


def subledger_candidates(party_ids, code, period, debit, credit, items):
    amount = abs(Decimal(str(debit or 0)) - Decimal(str(credit or 0)))
    return [item.id for item, account_code in items if item.party_id in party_ids and
            account_code == code and item.doc_date.strftime("%Y-%m") == period and
            item.currency_code == "CNY" and item.base_amount == amount and item.status != "cancelled"]


def auxiliary_rows(db: Session, entity_id: int, subjects=None, masters=None):
    if subjects is None or masters is None:
        exists = db.scalar(text("SELECT to_regclass('public.historical_auxiliary_snapshots')"))
        snapshot = db.scalar(select(HistoricalAuxiliary).where(HistoricalAuxiliary.entity_id == entity_id)) if exists else None
        subjects = snapshot.subjects if snapshot else {}
        masters = snapshot.masters if snapshot else {}
    from app.modules.foundation.models import Party
    from .models import Account, SubledgerItem
    parties = db.scalars(select(Party).where(Party.is_active.is_(True),
        (Party.entity_id == entity_id) | Party.entity_id.is_(None))).all()
    items = db.execute(select(SubledgerItem, Account.code).join(Account, Account.id == SubledgerItem.account_id)
        .where(SubledgerItem.entity_id == entity_id, SubledgerItem.doc_date < date(2026, 6, 1))).all()
    rows = []
    vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity_id,
        HistoricalVoucher.period_ym < "2026-06"))
    for voucher in vouchers:
        for index, line in enumerate(voucher.lines, 1):
            raw_id, code, kind, master = resolve_auxiliary(line, subjects, masters)
            if raw_id in ("", "0"):
                continue
            party_ids = party_candidates(master, parties)
            item_ids = subledger_candidates(party_ids, code, voucher.period_ym,
                line.get("debit"), line.get("credit"), items)
            party_status = ("来源未解析" if not master else "待建往来单位" if not party_ids else
                            "往来单位候选待确认" if len(party_ids) == 1 else "多个往来单位候选")
            rows.append({"voucher_id": voucher.id, "period": voucher.period_ym, "voucher_no": voucher.voucher_no,
                "line_no": index, "subject": code, "source_id": raw_id, "type_code": kind,
                "name": master["name"] if master else "", "code": master["code"] if master else "",
                "party_candidates": party_ids, "subledger_candidates": item_ids,
                "party_status": party_status, "tax_id": (master or {}).get("tax_id", ""),
                "resolved": bool(master)})
    return rows
