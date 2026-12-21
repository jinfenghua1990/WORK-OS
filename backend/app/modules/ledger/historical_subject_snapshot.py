"""Read the optional local, checksummed Lemon subject register."""
import hashlib
import json
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

REGISTER = Path(__file__).resolve().parents[4] / '.local' / 'lemon-subject-register.json'


@lru_cache(maxsize=2)
def _read(path: str, modified: int, checksum: str):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError('历史科目台账校验失败')
    return json.loads(raw)


def read_subject_snapshot(entity_id: int, account_name: str):
    if not REGISTER.is_file() or not REGISTER.with_suffix(REGISTER.suffix+'.sha256').is_file():
        return None
    checksum = REGISTER.with_suffix(REGISTER.suffix+'.sha256').read_text(encoding='ascii').strip()
    data = _read(str(REGISTER), REGISTER.stat().st_mtime_ns, checksum)
    if data.get('entity_id') != entity_id or data.get('account') != account_name:
        return None
    return data


def matching_invoice_rows(snapshot, invoices):
    """Reject stale references when the local invoice identity or amount changed."""
    by_id = {inv.id:inv for inv in invoices}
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
