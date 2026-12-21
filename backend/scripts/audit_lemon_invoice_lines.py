"""Compare source and local invoice lines without modifying accounting records."""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.treasury.models import Invoice, InvoiceLine


def cloud_line(row):
    rate = re.fullmatch(r'(\d+(?:\.\d+)?)%', str(row.get('taxRateText') or '').strip())
    if not rate or row.get('金额') is None or row.get('税额') is None:
        return None
    try:
        return (str(row.get('ename') or '').strip(), Decimal(str(row['金额']).replace(',', '')),
                Decimal(str(row['税额']).replace(',', '')), Decimal(rate.group(1))/100)
    except InvalidOperation:
        return None


def local_line(row):
    return (row.item_name.strip(), row.amount_excl_tax, row.tax_amount, row.tax_rate)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.snapshot.with_suffix(args.snapshot.suffix+'.sha256').read_text().strip():
        raise ValueError('来源校验失败')
    snapshot = json.loads(raw)
    results = []
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity = db.get(Entity, snapshot['entity_id'])
        if not entity or entity.name != snapshot['account']:
            raise ValueError('主体不匹配')
        invoices = db.scalars(select(Invoice).where(Invoice.entity_id == entity.id)).all()
        by_key = {(i.direction,i.invoice_no):i for i in invoices}
        local = defaultdict(list)
        for line in db.scalars(select(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
                .where(Invoice.entity_id == entity.id)):
            local[line.invoice_id].append(local_line(line))
        for direction, data in snapshot['directions'].items():
            source = defaultdict(list)
            for row in data['entries']:
                source[str(row.get('发票号码') or '')].append(cloud_line(row))
            for header in data['headers']:
                number = str(header.get('发票号码') or '')
                inv = by_key.get((direction,number))
                lines = source[number]
                status = ('本地缺票' if not inv else '云端明细待核实' if not lines or None in lines else
                          '本地无明细' if not local[inv.id] else
                          '明细一致' if Counter(lines)==Counter(local[inv.id]) else '明细差异')
                result = {'direction':direction,'number':number,'status':status,
                          'cloud_lines':len(lines),'local_lines':len(local[inv.id]) if inv else 0}
                if status == '明细差异':
                    result['cloud_only_lines'] = [list(map(str,x)) for x in (Counter(lines)-Counter(local[inv.id])).elements()]
                    result['local_only_lines'] = [list(map(str,x)) for x in (Counter(local[inv.id])-Counter(lines)).elements()]
                results.append(result)
    args.output.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    print(ascii(dict(Counter(r['status'] for r in results))))


if __name__ == '__main__':
    main()
