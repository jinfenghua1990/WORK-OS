"""Read-only cloud/local invoice coverage audit. Reports remain local."""
import argparse
import json
import sys
from collections import defaultdict, Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.treasury.models import Invoice
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.ledger.historical_classification import link_cloud_invoice_vouchers
from app.modules.tax_integration import lemon_read


def money(value):
    return Decimal(str(value or 0))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--entity-id', type=int, required=True)
    p.add_argument('--start', required=True)
    p.add_argument('--end', required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--source-snapshot', type=Path, help='可选，将云端发票表头与明细保存到本地文件')
    args = p.parse_args()
    report = {}
    snapshot = {'entity_id':args.entity_id,'start':args.start,'end':args.end,'directions':{}}
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity = db.get(Entity, args.entity_id)
        if not entity:
            raise ValueError('主体不存在')
        local = db.scalars(select(Invoice).where(Invoice.entity_id == entity.id,
            Invoice.issue_date >= date.fromisoformat(args.start), Invoice.issue_date <= date.fromisoformat(args.end))).all()
        vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity.id)).all()
        all_headers = []
        with lemon_read._lock:
            lemon_read._account(entity)
            for direction, action in [('input', 'invoice-purchase-paging-list'),
                                      ('output', 'invoice-sales-paging-list')]:
                cloud, page = [], 1
                while True:
                    data = lemon_read._query(action, {'pageIndex':page, 'pageSize':1000},
                        {'startDate':args.start, 'endDate':args.end})
                    part = data.get('数据列表') or []
                    total = int(data.get('总数') or len(part))
                    cloud.extend(part)
                    if len(cloud) >= total:
                        break
                    if not part or page >= 10000:
                        raise ValueError('云端分页不完整')
                    page += 1
                if len(cloud) != total:
                    raise ValueError('云端数量异常')
                if args.source_snapshot:
                    entry_action = ('invoice-purchase-entry-list' if direction == 'input' else 'invoice-sales-entry-list')
                    entries, page = [], 1
                    while True:
                        data = lemon_read._query(entry_action, {'pageIndex':page,'pageSize':1000},
                            {'startDate':args.start,'endDate':args.end})
                        part = data.get('数据列表') or []
                        expected = int(data.get('总数') or len(part))
                        entries.extend(part)
                        if len(entries) >= expected:
                            break
                        if not part or page >= 10000:
                            raise ValueError('云端发票明细分页不完整')
                        page += 1
                    if len(entries) != expected:
                        raise ValueError('云端发票明细数量异常')
                    snapshot['directions'][direction] = {'headers':cloud,'entries':entries}
                remote = {}
                for r in cloud:
                    key = str(r.get('发票号码') or '')
                    if not key or key in remote:
                        raise ValueError('云端发票号码为空或重复')
                    remote[key] = r
                ours = {i.invoice_no:i for i in local if i.direction == direction}
                changed = []
                for key in remote.keys() & ours.keys():
                    r, i = remote[key], ours[key]
                    fields = []
                    for label, a, b in [('日期',str(r.get('开票日期'))[:10],str(i.issue_date)),
                        ('金额',money(r.get('合计金额')),i.amount_excl_tax),
                        ('税额',money(r.get('合计税额')),i.tax_amount),
                        ('价税合计',money(r.get('价税合计')),i.total_amount)]:
                        if a != b:
                            fields.append(label)
                    if fields:
                        changed.append({'number':key,'fields':fields,
                            'cloud':{k:str(r.get(k) or '') for k in ('开票日期','发票种类','合计金额','合计税额','价税合计')},
                            'local':{'日期':str(i.issue_date),'票种':i.invoice_type,'金额':str(i.amount_excl_tax),
                                     '税额':str(i.tax_amount),'价税合计':str(i.total_amount)}})
                links = []
                for number, r in remote.items():
                    all_headers.append({**r, '_direction':direction})
                report[direction] = {'cloud':len(remote),'local':len(ours),
                    'matching':len(remote.keys() & ours.keys())-len(changed),
                    'cloud_only':sorted(remote.keys()-ours.keys()),
                    'local_only':sorted(ours.keys()-remote.keys()),'changed':changed,
                    'cloud_voucher_id_present':sum(bool(r.get('vid')) for r in cloud),
                    'link_status':{}, 'links':links,
                    'cloud_only_details':[{k:remote[n].get(k) for k in ('发票代码','发票号码','开票日期','价税合计','发票状态','vid')}
                                          for n in sorted(remote.keys()-ours.keys())],
                    'local_only_details':[{'number':n,'code':ours[n].invoice_code,'date':str(ours[n].issue_date),'total':str(ours[n].total_amount),
                                           'source':ours[n].source_system} for n in sorted(ours.keys()-remote.keys())]}
            lemon_read._account(entity)
        for header, linked in zip(all_headers, link_cloud_invoice_vouchers(all_headers, vouchers)):
            attribution = linked['attribution']
            subjects = sorted({l.get('subject_code') for l in attribution['attributed_lines'] if l.get('subject_code')})
            report[header['_direction']]['links'].append({'number':linked['number'],
                'cloud_voucher_id':linked['cloud_voucher_id'], 'status':attribution['status'] if
                linked['vouchers'] else linked['status'], 'subjects':subjects})
        for result in report.values():
            result['link_status'] = dict(Counter(link['status'] for link in result['links']))
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    if args.source_snapshot:
        import hashlib
        snapshot['account'] = entity.name
        encoded = json.dumps(snapshot,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8')
        args.source_snapshot.write_bytes(encoded)
        args.source_snapshot.with_suffix(args.source_snapshot.suffix+'.sha256').write_text(
            hashlib.sha256(encoded).hexdigest(),encoding='ascii')
    print({d:{k:len(v) if isinstance(v,list) else v for k,v in r.items() if k != 'link_status'} |
           {'link_status':r['link_status']} for d,r in report.items()})


if __name__ == '__main__':
    main()
