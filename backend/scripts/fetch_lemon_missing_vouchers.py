"""Read missing cloud-linked voucher details into local evidence only."""
import argparse
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.tax_integration import lemon_read


def normalize_detail(detail, pid, vid, period):
    if str(detail.get('期间ID')) != pid or str(detail.get('凭证ID')) != vid:
        raise ValueError('凭证来源不匹配')
    lines = [{'subject_code':str(l.get('科目编码') or ''),'subject_name':str(l.get('科目名称') or ''),
              'memo':str(l.get('摘要') or ''),'debit':str(l.get('借方金额') or 0),
              'credit':str(l.get('贷方金额') or 0)} for l in detail.get('凭证分录') or []]
    amounts = [Decimal(l[k].replace(',', '')) for l in lines for k in ('debit','credit')]
    if len(lines) < 2 or not all(n.is_finite() for n in amounts) or sum(amounts[::2]) != sum(amounts[1::2]):
        raise ValueError('凭证分录不完整或不平衡')
    return {'period':period,'voucher_no':str(detail.get('凭证字') or '')+'-'+str(detail.get('凭证号数字') or ''),
            'source_header':{'期间ID':pid,'凭证ID':vid},'lines':lines}


def fetch(source, output):
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != source.with_suffix(source.suffix+'.sha256').read_text().strip():
        raise ValueError('来源校验失败')
    snapshot = json.loads(raw)
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity = db.get(Entity, snapshot['entity_id'])
        if not entity or entity.name != snapshot['account']:
            raise ValueError('主体不匹配')
        existing = {(str((v.source_header or {}).get('期间ID')),str((v.source_header or {}).get('凭证ID')))
                    for v in db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity.id))}
        requested = {(str(h.get('pid')),str(h.get('vid'))) for d in snapshot['directions'].values()
                     for h in d['headers'] if h.get('pid') and h.get('vid')} - existing
        records = []
        if requested:
            with lemon_read._lock:
                lemon_read._account(entity)
                periods = lemon_read._query('setting-period-list').get('数据列表') or []
                names = {str(p['内部期间ID']):f"{p['会计年度']}-{int(p['会计月份']):02d}" for p in periods}
                for pid, vid in sorted(requested):
                    if pid not in names:
                        raise ValueError('凭证期间不存在')
                    detail = lemon_read._query('voucher-detail', {'pId':int(pid),'vId':int(vid)}).get('数据') or {}
                    records.append(normalize_detail(detail, pid, vid, names[pid]))
                lemon_read._account(entity)
    encoded = json.dumps({'entity_id':snapshot['entity_id'],'vouchers':records},ensure_ascii=False).encode('utf8')
    output.write_bytes(encoded)
    output.with_suffix(output.suffix+'.sha256').write_text(hashlib.sha256(encoded).hexdigest(),encoding='ascii')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    fetch(args.source, args.output)
