"""Read-only comparison of the Lemon export and WORK-OS historical ledger."""
import argparse
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.ledger.historical import HistoricalVoucher, SourceVoucher, fingerprint


def movements(vouchers):
    totals = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for period, lines in vouchers:
        for line in lines:
            pair = totals[(period, line['subject_code'])]
            pair[0] += Decimal(str(line['debit']))
            pair[1] += Decimal(str(line['credit']))
    return totals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--export-dir', required=True)
    args = parser.parse_args()
    source = json.loads(Path(args.source).read_text(encoding='utf8'))
    source = [SourceVoucher.model_validate(v) for v in source if v['period'] < '2026-06']
    if not source or len({v.source_account for v in source}) != 1:
        raise ValueError('来源为空或包含多个账套')
    by_key = {v.source_key: v for v in source}
    if len(by_key) != len(source):
        raise ValueError('来源凭证键重复')
    export_dir = Path(args.export_dir)
    manifest = json.loads((export_dir / 'manifest.json').read_text(encoding='utf8'))
    if not manifest['complete'] or manifest['account'] != source[0].source_account:
        raise ValueError('原始导出清单不完整或账套不一致')
    raw_issues = []
    raw_count = 0
    normalized_by_number = {(v.period, v.voucher_word, v.voucher_number): v for v in source}
    for period in manifest['periods']:
        if period['period'] >= '2026-06':
            continue
        raw = json.loads((export_dir / ('vouchers-' + period['period'] + '.json')).read_text(encoding='utf8'))
        if not period['complete'] or period['total'] != len(raw['rows']) or raw['total'] != len(raw['rows']):
            raw_issues.append(period['period'] + ': 导出数量不符')
        for voucher in raw['rows']:
            raw_count += 1
            key = (period['period'], str(voucher['凭证字']), str(voucher['凭证号数字']))
            normalized = normalized_by_number.get(key)
            if not normalized:
                raw_issues.append(str(key) + ': 缺标准凭证')
                continue
            def raw_line(x):
                return (str(x['科目编码']), str(x['科目名称']).split('_', 1)[0], str(x['摘要'] or ''),
                        Decimal(str(x['借方金额'])), Decimal(str(x['贷方金额'])))
            def normalized_line(x):
                return (x.subject_code, x.subject_name, x.memo, x.debit, x.credit)
            if (normalized.source_header != {k:v for k,v in voucher.items() if k != '凭证分录'} or
                Counter(map(raw_line, voucher['凭证分录'])) != Counter(map(normalized_line, normalized.lines))):
                raw_issues.append(str(key) + ': 原始分录或表头不同')
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity = db.scalar(select(Entity).where(Entity.name == source[0].source_account))
        if not entity:
            raise ValueError('主体不存在')
        local = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity.id,
            HistoricalVoucher.period_ym < '2026-06')).all()
        local_keys = {v.source_key: v for v in local}
        missing = sorted(by_key.keys() - local_keys.keys())
        extra = sorted(local_keys.keys() - by_key.keys())
        changed = sorted(k for k in by_key.keys() & local_keys.keys()
                         if fingerprint(by_key[k]) != local_keys[k].content_hash)
        src = movements((v.period, [x.model_dump(mode='json') for x in v.lines]) for v in source)
        dst = movements((v.period_ym, v.lines) for v in local)
        differences = [{'period': p, 'subject': c, 'source': list(map(str, src.get((p,c), [0,0]))),
                        'local': list(map(str, dst.get((p,c), [0,0])))}
                       for p,c in sorted(src.keys() | dst.keys()) if src.get((p,c), [0,0]) != dst.get((p,c), [0,0])]
        report = {'raw_vouchers': raw_count, 'raw_issues': raw_issues, 'source_vouchers': len(source), 'local_vouchers': len(local), 'missing': missing,
                  'extra': extra, 'changed_hash': changed, 'monthly_subject_differences': differences,
                  'monthly_subject_pairs': len(src), 'source_unbalanced': [v.source_key for v in source
                    if sum(x.debit for x in v.lines) != sum(x.credit for x in v.lines)],
                  'local_unbalanced': [v.source_key for v in local if v.debit != v.credit]}
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print({k: len(v) if isinstance(v, list) else v for k,v in report.items()})


if __name__ == '__main__':
    main()
