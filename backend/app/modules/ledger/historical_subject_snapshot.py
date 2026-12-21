"""Read the checksummed Lemon subject register from DB (with local file fallback)."""
import hashlib
import json
import time
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from sqlalchemy import text

REGISTER = Path(__file__).resolve().parents[4] / '.local' / 'lemon-subject-register.json'

_DB_CACHE: dict[tuple[int, str], tuple[float, dict | None]] = {}
_DB_CACHE_TTL = 30.0


@lru_cache(maxsize=2)
def _read(path: str, modified: int, checksum: str):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError('历史科目台账校验失败')
    return json.loads(raw)


def _read_from_db(db, entity_id: int, account_name: str):
    key = (int(entity_id), str(account_name))
    now = time.monotonic()
    cached = _DB_CACHE.get(key)
    if cached is not None and (now - cached[0]) < _DB_CACHE_TTL:
        return cached[1]
    exists = db.execute(text("SELECT to_regclass('public.historical_subject_snapshots')")).scalar()
    if not exists:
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


def read_subject_snapshot(entity_id: int, account_name: str, db=None):
    if db is not None:
        db_data = _read_from_db(db, entity_id, account_name)
        if db_data is not None:
            return db_data
    if not REGISTER.is_file() or not REGISTER.with_suffix(REGISTER.suffix + '.sha256').is_file():
        return None
    checksum = REGISTER.with_suffix(REGISTER.suffix + '.sha256').read_text(encoding='ascii').strip()
    data = _read(str(REGISTER), REGISTER.stat().st_mtime_ns, checksum)
    if data.get('entity_id') != entity_id or data.get('account') != account_name:
        return None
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
