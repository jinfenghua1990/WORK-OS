"""Prepare local reconciliation evidence from a verified read-only source snapshot."""
import argparse
import hashlib
import json
import sys
from collections import defaultdict, Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.core.errors import AppError
from app.modules.foundation.models import Entity
from app.modules.treasury.models import Invoice, InvoiceLine
from app.modules.tax_integration.cloud_invoice_import import normalize
from app.modules.tax_integration.invoice_line_comparison import compare_lines


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--snapshot', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    raw = args.snapshot.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != args.snapshot.with_suffix(args.snapshot.suffix+'.sha256').read_text().strip():
        raise ValueError('来源校验失败')
    snapshot = json.loads(raw)
    plan = {'source_sha256':digest,'items':[],'posting_allowed':False}
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity = db.get(Entity, snapshot['entity_id'])
        if not entity or entity.name != snapshot['account']:
            raise ValueError('主体不匹配')
        for direction, data in snapshot['directions'].items():
            local = {i.invoice_no:i for i in db.scalars(select(Invoice).where(
                Invoice.entity_id == entity.id, Invoice.direction == direction))}
            local_lines = defaultdict(list)
            for line in db.scalars(select(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
                    .where(Invoice.entity_id == entity.id, Invoice.direction == direction)):
                local_lines[line.invoice_id].append(line)
            entries = defaultdict(list)
            for line in data['entries']:
                entries[str(line.get('发票号码') or '')].append(line)
            cloud_numbers = set()
            for header in data['headers']:
                number = str(header.get('发票号码') or '')
                if not number or number in cloud_numbers:
                    raise ValueError('云端发票号码异常')
                cloud_numbers.add(number)
                inv = local.get(number)
                if inv:
                    differences = {}
                    for name, cloud, current in [
                        ('金额',Decimal(str(header.get('合计金额') or 0)),inv.amount_excl_tax),
                        ('税额',Decimal(str(header.get('合计税额') or 0)),inv.tax_amount),
                        ('价税合计',Decimal(str(header.get('价税合计') or 0)),inv.total_amount),
                        ('日期',str(header.get('开票日期') or '')[:10],str(inv.issue_date))]:
                        if cloud != current:
                            differences[name] = {'cloud':str(cloud),'local':str(current)}
                    line_diff = compare_lines(entries[number], local_lines[inv.id])
                    if line_diff['cloud_only'] or line_diff['local_only']:
                        differences['明细'] = line_diff
                    partner = str(header.get('供应商名称' if direction == 'input' else '客户名称') or '').strip()
                    if partner != (inv.counterparty_name or '').strip():
                        differences['对方'] = {'cloud':partner, 'local':inv.counterparty_name}
                    if differences:
                        plan['items'].append({'direction':direction,'number':number,'local_id':inv.id,
                            'status':'已存在但主表或明细有差异，需核对原件','differences':differences})
                    continue
                item = {'direction':direction,'number':number,'date':header.get('开票日期'),
                        'total':header.get('价税合计'),'cloud_voucher_id':header.get('vid')}
                try:
                    item['snapshot'] = normalize(entity.id, direction, header.get('pid'), number,
                                                 header, entries[number])
                    item['status'] = '可进入本地导入预览'
                except AppError as exc:
                    item['status'] = '需人工核对'
                    item['reason'] = exc.message
                plan['items'].append(item)
            for number in sorted(local.keys()-cloud_numbers):
                inv = local[number]
                if snapshot['start'] <= str(inv.issue_date) <= snapshot['end']:
                    plan['items'].append({'direction':direction,'number':number,'date':str(inv.issue_date),
                        'total':str(inv.total_amount),'status':'仅本地存在，保留待核对'})
    args.output.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
    print(dict(Counter(x['status'].encode('unicode_escape').decode() for x in plan['items'])))


if __name__ == '__main__':
    main()
