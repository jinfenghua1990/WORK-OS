"""AR/AP subledger aging analysis (zero migration, reuses SubledgerItem + Party)."""
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.foundation.models import Party
from .models import SubledgerItem

BUCKET_KEYS = ("0_30", "31_60", "61_90", "90_plus")
BUCKET_LABELS = {
    "0_30": "0-30天",
    "31_60": "31-60天",
    "61_90": "61-90天",
    "90_plus": "90天以上",
}
VALID_TYPES = ("all", "ar", "ap", "employee_ap", "advance_in", "advance_out")


def _money(val: Decimal | None) -> str:
    return f"{(val or Decimal('0')).quantize(Decimal('0.01'))}"


def _bucket(days: int) -> str:
    if days <= 30:
        return "0_30"
    if days <= 60:
        return "31_60"
    if days <= 90:
        return "61_90"
    return "90_plus"


def get_ar_ap_aging(
    db: Session,
    entity_id: int | None = None,
    item_type: str = "ar",
    as_of: date | None = None,
) -> dict:
    if item_type not in VALID_TYPES:
        raise AppError("ITEM_TYPE_INVALID", "不支持的往来类型", status_code=422)

    ref_date = as_of or date.today()
    stmt = select(SubledgerItem).where(SubledgerItem.status.in_(("open", "partial")))
    if entity_id is not None:
        stmt = stmt.where(SubledgerItem.entity_id == entity_id)
    if item_type != "all":
        stmt = stmt.where(SubledgerItem.item_type == item_type)

    rows = list(db.scalars(stmt.order_by(SubledgerItem.doc_date, SubledgerItem.id)))
    party_ids = {r.party_id for r in rows}
    parties = (
        {p.id: p.name for p in db.scalars(select(Party).where(Party.id.in_(party_ids)))}
        if party_ids
        else {}
    )

    bucket_totals = {k: Decimal("0") for k in BUCKET_KEYS}
    overdue_total = Decimal("0")
    total_open = Decimal("0")
    by_party_map: dict[int, dict] = {}
    items: list[dict] = []

    for r in rows:
        open_base = (r.base_amount or Decimal("0")) - (r.settled_base_amount or Decimal("0"))
        if open_base <= 0:
            continue

        age_days = max(0, (ref_date - r.doc_date).days)
        bkey = _bucket(age_days)
        is_overdue = bool(r.due_date and ref_date > r.due_date)
        overdue_days = (ref_date - r.due_date).days if is_overdue and r.due_date else 0

        bucket_totals[bkey] += open_base
        total_open += open_base
        if is_overdue:
            overdue_total += open_base

        pname = parties.get(r.party_id, f"往来#{r.party_id}")
        pentry = by_party_map.get(r.party_id)
        if not pentry:
            pentry = {
                "party_id": r.party_id,
                "party_name": pname,
                "item_count": 0,
                "total_open": Decimal("0"),
                "overdue_total": Decimal("0"),
                **{k: Decimal("0") for k in BUCKET_KEYS},
            }
            by_party_map[r.party_id] = pentry
        pentry["item_count"] += 1
        pentry["total_open"] += open_base
        pentry[bkey] += open_base
        if is_overdue:
            pentry["overdue_total"] += open_base

        items.append(
            {
                "id": r.id,
                "item_no": r.item_no,
                "item_type": r.item_type,
                "entity_id": r.entity_id,
                "party_id": r.party_id,
                "party_name": pname,
                "doc_date": r.doc_date.isoformat(),
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "status": r.status,
                "base_amount": _money(r.base_amount),
                "settled_base_amount": _money(r.settled_base_amount),
                "open_base_amount": _money(open_base),
                "age_days": age_days,
                "bucket": bkey,
                "bucket_label": BUCKET_LABELS[bkey],
                "is_overdue": is_overdue,
                "overdue_days": overdue_days,
                "memo": r.memo,
            }
        )

    by_party = [
        {
            "party_id": p["party_id"],
            "party_name": p["party_name"],
            "item_count": p["item_count"],
            "total_open": _money(p["total_open"]),
            "overdue_total": _money(p["overdue_total"]),
            **{k: _money(p[k]) for k in BUCKET_KEYS},
        }
        for p in sorted(by_party_map.values(), key=lambda x: x["total_open"], reverse=True)
    ]

    return {
        "entity_id": entity_id,
        "item_type": item_type,
        "as_of": ref_date.isoformat(),
        "summary": {
            "item_count": len(items),
            "party_count": len(by_party),
            "total_open": _money(total_open),
            "overdue_total": _money(overdue_total),
            **{k: _money(bucket_totals[k]) for k in BUCKET_KEYS},
        },
        "by_party": by_party,
        "items": items,
    }
