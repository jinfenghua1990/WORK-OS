"""Build a local, read-only source-linked register of invoice and bank subjects."""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.ledger.historical_classification import link_cloud_invoice_vouchers, bank_subject_register
from app.modules.treasury.models import Invoice, InvoiceLine, BankTransaction
from app.modules.tax_integration.invoice_line_comparison import compare_lines


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cloud-vouchers', type=Path)
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != args.snapshot.with_suffix(args.snapshot.suffix+'.sha256').read_text().strip():
        raise ValueError('来源校验失败')
    source = json.loads(raw)
    headers, lines, raw_lines = [], defaultdict(list), defaultdict(list)
    for direction, data in source['directions'].items():
        headers.extend({**h, '_direction':direction} for h in data['headers'])
        for line in data['entries']:
            raw_lines[(direction,str(line.get('发票号码') or ''))].append(line)
            lines[(direction,str(line.get('发票号码') or ''))].append({
                'name':line.get('ename'),'amount':line.get('金额'),'tax':line.get('税额'),
                'tax_rate':line.get('taxRateText'),'tax_category':line.get('taxProjectText')})
    for header in headers:
        header['_line_names'] = [line.get('ename') for line in
            raw_lines[(header['_direction'],str(header.get('发票号码') or ''))]]
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity = db.get(Entity, source['entity_id'])
        if not entity or entity.name != source['account']:
            raise ValueError('主体不匹配')
        invoices = {(i.direction,i.invoice_no):i.id for i in db.scalars(select(Invoice).where(Invoice.entity_id == entity.id))}
        local_lines = defaultdict(list)
        for line in db.scalars(select(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
                .where(Invoice.entity_id == entity.id)):
            local_lines[line.invoice_id].append(line)
        vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity.id)).all()
        if args.cloud_vouchers:
            raw_vouchers = args.cloud_vouchers.read_bytes()
            if hashlib.sha256(raw_vouchers).hexdigest() != args.cloud_vouchers.with_suffix(
                    args.cloud_vouchers.suffix+'.sha256').read_text().strip():
                raise ValueError('云端凭证证据校验失败')
            cloud = json.loads(raw_vouchers)
            if cloud['entity_id'] != entity.id:
                raise ValueError('云端凭证主体不匹配')
            vouchers.extend(SimpleNamespace(id=-(i+1), **v) for i,v in enumerate(cloud['vouchers']))
        links = link_cloud_invoice_vouchers(headers, vouchers)
        invoice_rows = []
        for header, link in zip(headers, links):
            direction, number = header['_direction'], link['number']
            local_id = invoices.get((direction,number))
            comparison = compare_lines(raw_lines[(direction,number)], local_lines[local_id]) if local_id else None
            invoice_rows.append({'direction':direction,'number':number,'local_id':invoices.get((direction,number)),
                'line_comparison':comparison,
                'group_match':link.get('group_match'),
                'date':header.get('开票日期'),'total':header.get('价税合计'),
                'cloud_voucher_id':link['cloud_voucher_id'],'status':link['attribution']['status'] if
                link['vouchers'] else link['status'],
                'subjects':[{k:l.get(k) for k in ('subject_code','subject_name','debit','credit','memo')}
                            for l in link['attribution']['attributed_lines']],
                'subject_candidates':[{k:l.get(k) for k in ('subject_code','subject_name','debit','credit','memo')}
                                      for l in link['subject_candidates']],
                'voucher_context':[{'number':v['voucher_no'],'period':v['period']} for v in link['vouchers']],
                'linked_voucher_lines':[
                    {k:l.get(k) for k in ('subject_code','subject_name','debit','credit','memo')}
                    for l in link['vouchers'][0]['lines']
                ] if len(link['vouchers']) == 1 else [],
                'memo_vouchers':link['memo_vouchers'],
                'invoice_lines':lines[(direction,number)]})
        bank_hints = bank_subject_register(entity.id, None, None, db)['rows']
        bank_rows = [{'id':t.id,'date':str(t.tx_date),'direction':t.direction,'amount':str(t.amount),
                      'source_key':t.source_key,'references':bank_hints.get(t.id, []),
                      'status':'候选待复核' if bank_hints.get(t.id) else '无候选'}
                     for t in db.scalars(select(BankTransaction).where(BankTransaction.entity_id == entity.id))]
    result = {'entity_id':source['entity_id'],'account':source['account'],'source_sha256':digest,
              'generated_at':datetime.now(timezone.utc).isoformat(),'posting_allowed':False,
              'invoices':invoice_rows,'bank_transactions':bank_rows}
    encoded = json.dumps(result,ensure_ascii=False,indent=2,default=str).encode('utf8')
    args.output.write_bytes(encoded)
    args.output.with_suffix(args.output.suffix+'.sha256').write_text(hashlib.sha256(encoded).hexdigest(),encoding='ascii')
    print('invoices',len(invoice_rows),'bank',len(bank_rows),
          'invoice_with_subjects',sum(bool(r['subjects']) for r in invoice_rows),
          'invoice_with_candidates',sum(bool(r['subject_candidates']) for r in invoice_rows),
          'bank_with_subjects',sum(any(r['subjects'] for r in b['references']) for b in bank_rows))


if __name__ == '__main__':
    main()
