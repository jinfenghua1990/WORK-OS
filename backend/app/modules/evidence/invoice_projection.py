"""Derived invoice list projection, not an authoritative original record."""
import hashlib

from sqlalchemy import select, tuple_
from app.core.cache import get as cache_get, set as cache_set
from app.core.config import get_settings
from app.modules.evidence.models import ImportRawRow, ImportStagedRow
from app.modules.evidence.raw_payloads import RawPayloadReader

DISPLAY_KEY = "invoice_display_v1"
_MISSING = object()


def project_invoice_rows(payloads):
    grouped={}
    for payload in payloads:
        fields=payload.get("fields",payload)
        if not isinstance(fields,dict):
            continue
        number=str(fields.get("数电发票号码") or "").strip()
        if number in {"","-","--","—","——","/"}:
            number=str(fields.get("发票号码") or "").strip()
        if not number:
            continue
        parts=grouped.setdefault(number,{"base":{},"detail":{}})
        kind="base" if payload.get("sheet")=="发票基础信息" else "detail"
        for name,value in fields.items():
            text="" if value is None else str(value).strip()
            if not text:
                continue
            if kind=="base":
                parts["base"][name]=text
            else:
                values=parts["detail"].setdefault(name,[])
                if text not in values:
                    values.append(text)
    result={}
    for number,parts in grouped.items():
        merged=dict(parts["base"])
        for name,values in parts["detail"].items():
            merged[f"明细{name}" if name in {"金额","税额","价税合计"} else name]=" / ".join(values)
        result[number]=merged
    return result


def invoice_display_fields(db, invoices, storage=None, *, prefetched=None):
    keys = {(inv.import_batch_id, inv.invoice_no) for inv in invoices if inv.import_batch_id is not None}
    if not keys:
        return {}
    result = {}
    if prefetched:
        for key in keys:
            display = prefetched.get(key)
            if isinstance(display, dict):
                result[key] = display
    missing = [key for key in keys if key not in result]
    if not missing:
        return result
    # Display payloads are derived from immutable import rows. Cache them per
    # invoice key so page/filter switches do not re-read the same staged JSON.
    settings = get_settings()
    raw_url = settings.raw_test_database_url if settings.app_env == "test" else settings.raw_database_url
    bind = db.get_bind()
    bind_url = getattr(bind, "url", None) or getattr(getattr(bind, "engine", None), "url", "")
    scope = hashlib.sha256(f"{bind_url}|{raw_url or ''}".encode("utf-8")).hexdigest()[:16]

    def display_key(batch_id, number):
        return f"evidence:invoice_display:{scope}:{batch_id}:{number}"

    def batch_key(batch_id):
        return f"evidence:invoice_display_batch:{scope}:{batch_id}"

    to_query = []
    for key in sorted(missing, key=lambda item: (item[0], str(item[1]))):
        cached = cache_get(display_key(*key))
        if cached is _MISSING:
            continue
        if isinstance(cached, dict):
            result[key] = cached
        else:
            to_query.append(key)
    if to_query:
        found = {}
        for batch_id, number, display in db.execute(select(
            ImportStagedRow.batch_id, ImportStagedRow.source_key, ImportStagedRow.normalized_data[DISPLAY_KEY]
        ).where(tuple_(ImportStagedRow.batch_id, ImportStagedRow.source_key).in_(to_query))):
            if isinstance(display, dict):
                found[(batch_id, number)] = display
        for key in to_query:
            if key in found:
                result[key] = found[key]
                cache_set(display_key(*key), found[key], 600.0)
            else:
                # Legacy rows without staged display data fall through to the
                # raw archive projection; avoid repeating this staged lookup.
                cache_set(display_key(*key), _MISSING, 120.0)
    missing = keys - result.keys()
    if not missing:
        return result
    # Compatibility for existing single-DB records not yet backfilled.
    # Raw archive chunks are immutable, so cache the projected display fields per
    # batch and fetch uncached chunks in groups of eight (iter_rows) instead of
    # paying one remote raw-database round trip for every invoice row.
    pending = {}
    for batch_id, number in missing:
        pending.setdefault(batch_id, set()).add(number)
    uncached = []
    for batch_id, numbers in pending.items():
        cached = cache_get(batch_key(batch_id))
        if isinstance(cached, dict):
            for number in numbers:
                if number in cached:
                    result[(batch_id, number)] = cached[number]
        else:
            uncached.append(batch_id)
    if uncached:
        raws = list(db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(uncached))
                               .order_by(ImportRawRow.batch_id, ImportRawRow.row_number)))
        reader = RawPayloadReader(storage)
        by_batch = {}
        for raw, payload in zip(raws, reader.iter_rows(raws)):
            by_batch.setdefault(raw.batch_id, []).append(payload)
        for batch_id, payloads in by_batch.items():
            displays = project_invoice_rows(payloads)
            cache_set(batch_key(batch_id), displays, 600.0)
            for number in pending.get(batch_id, ()):
                if number in displays:
                    result[(batch_id, number)] = displays[number]
    return result
