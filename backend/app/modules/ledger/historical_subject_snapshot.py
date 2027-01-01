"""Read the latest matching Lemon subject register from DB or local refresh."""
from datetime import datetime
import hashlib
import json
import time
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from sqlalchemy import text

REGISTER = Path(__file__).resolve().parents[4] / '.local' / 'lemon-subject-register.json'

_DB_CACHE: dict[tuple[int, str], tuple[float, dict | None]] = {}
_DB_CACHE_TTL = 300.0
_SNAPSHOT_TABLE_CACHE: set[str] = set()


@lru_cache(maxsize=2)
def _read(path: str, modified: int, checksum: str):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError('历史科目台账校验失败')
    return json.loads(raw)


def _has_snapshot_table(db) -> bool:
    bind = db.get_bind()
    cache_key = ""
    if bind is not None:
        url = getattr(bind, "url", None) or getattr(getattr(bind, "engine", None), "url", None)
        if url is not None:
            cache_key = f"{url.drivername}://{url.host}:{url.port}/{url.database}"
            if cache_key in _SNAPSHOT_TABLE_CACHE:
                return True
    from sqlalchemy import inspect as _sa_inspect
    exists = bool(_sa_inspect(bind).has_table("historical_subject_snapshots"))
    if exists and cache_key:
        _SNAPSHOT_TABLE_CACHE.add(cache_key)
    return exists


def _read_from_db(db, entity_id: int, account_name: str):
    key = (int(entity_id), str(account_name))
    now = time.monotonic()
    cached = _DB_CACHE.get(key)
    if cached is not None and (now - cached[0]) < _DB_CACHE_TTL:
        return cached[1]
    if not _has_snapshot_table(db):
        return None
    row = db.execute(
        text(
            "SELECT payload FROM historical_subject_snapshots "
            "WHERE entity_id = :eid AND account_name = :acc LIMIT 1"
        ),
        {"eid": entity_id, "acc": account_name},
    ).mappings().first()
    data = row["payload"] if row and isinstance(row["payload"], dict) else None
    if data is not None and (data.get("entity_id") != entity_id or data.get("account") != account_name):
        data = None
    _DB_CACHE[key] = (now, data)
    return data


def invalidate_db_cache() -> None:
    _DB_CACHE.clear()
    _SNAPSHOT_TABLE_CACHE.clear()


def read_subject_snapshot(entity_id: int, account_name: str, db=None):
    db_data = _read_from_db(db, entity_id, account_name) if db is not None else None
    sha = REGISTER.with_suffix(REGISTER.suffix + '.sha256')
    if not REGISTER.is_file() or not sha.is_file():
        return db_data
    try:
        checksum = sha.read_text(encoding='ascii').strip()
        data = _read(str(REGISTER), REGISTER.stat().st_mtime_ns, checksum)
    except (OSError, ValueError):
        # The worker replaces the register and checksum in separate operations.
        if db_data is not None:
            return db_data
        raise
    if data.get('entity_id') != entity_id or data.get('account') != account_name:
        return db_data
    if db_data is not None:
        try:
            if datetime.fromisoformat(data['generated_at']) <= datetime.fromisoformat(db_data['generated_at']):
                return db_data
        except (KeyError, TypeError, ValueError):
            return db_data
    return data


def matching_invoice_rows(snapshot, invoices):
    """Reject stale references when the local invoice identity or amount changed."""
    by_id = {inv.id: inv for inv in invoices}
    matches = {}
    for row in snapshot.get('invoices', []):
        inv = by_id.get(row.get('local_id'))
        if not inv or (inv.invoice_no, inv.direction) != (row['number'], row['direction']):
            continue
        try:
            same = str(inv.issue_date) == str(row['date'])[:10] and inv.total_amount == Decimal(str(row['total']).replace(',', ''))
        except (InvalidOperation, ValueError):
            same = False
        if same:
            matches[inv.id] = row
    return matches

def guard_posted_invoice_refs(db, invoices):
    """Check the same Lemon backfill references used by the invoice register."""
    import re
    from sqlalchemy import select
    from app.core.errors import AppError
    from app.modules.foundation.models import Entity
    from app.modules.ledger.models import JournalEntry
    for eid in {i.entity_id for i in invoices}:
        group = [i for i in invoices if i.entity_id == eid]
        owner = db.get(Entity, eid)
        if not owner:
            raise AppError("OWNER_MISSING", "无法核实发票主体", status_code=409)
        cache = db.info.setdefault("invoice_refs", {})
        key = (db.get_transaction(), eid)
        if key not in cache:
            snapshot = read_subject_snapshot(eid, owner.name, db=db)
            cache[key] = {r["local_id"]: r for r in (snapshot or {}).get("invoices", []) if r.get("local_id")}
        index = cache[key]
        matched = matching_invoice_rows({"invoices":[index[i.id] for i in group if i.id in index]}, group)
        refs = set()
        for inv in group:
            row = matched.get(inv.id, {})
            refs.update((str(v["period"]), str(v["number"])) for v in row.get("voucher_context") or []
                        if v.get("period") and v.get("number"))
            number = (row.get("group_match") or {}).get("voucher_no")
            if number:
                refs.add((inv.period_ym, str(number)))
        if not refs:
            continue
        query = select(JournalEntry.period_ym, JournalEntry.description).where(
            JournalEntry.entity_id == eid, JournalEntry.status == "posted",
            JournalEntry.source_type.like("lemon_backfill:%"),
            JournalEntry.period_ym.in_({period for period, _ in refs}))
        for period, desc in db.execute(query):
            match = re.search(r"\]\s*([^\s]+)", desc or "")
            if match and (period, match.group(1)) in refs:
                raise AppError("POSTED", "发票已过账，禁止调整业务归属或会计科目", status_code=409)
