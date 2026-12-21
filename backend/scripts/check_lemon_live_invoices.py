"""Read-only comparison of ACC invoice lists with the stored historical snapshot."""
import argparse
import json
from decimal import Decimal
from pathlib import Path
from check_lemon_live_periods import call


def canonical(row):
    return (str(row['发票号码']), str(row['开票日期'])[:10], str(row.get('业务类型') or ''),
            Decimal(str(row.get('合计金额') or 0)), Decimal(str(row.get('合计税额') or 0)),
            Decimal(str(row.get('价税合计') or 0)), str(row.get('发票状态') or ''))


def main():
    p = argparse.ArgumentParser()
    for name in ('launcher', 'snapshot', 'output'):
        p.add_argument('--'+name, required=True)
    args = p.parse_args()
    snapshot = json.loads(Path(args.snapshot).read_text(encoding='utf8'))['directions']
    result = {}
    for direction, action in [('input','invoice-purchase-paging-list'),('output','invoice-sales-paging-list'),
                              ('uncredited','invoice-purchase-uncredited-paging-list')]:
        body = {'startDate':'1900-01-01','endDate':'2026-05-31'}
        rows, page, total = [], 1, None
        while total is None or len(rows) < total:
            data = call(Path(args.launcher), action, {'query':{'pageIndex':page,'pageSize':1000},
                'body':body,'_outputMode':'full'})
            total = data['总数']
            part = data['数据列表']
            if not part and len(rows) < total:
                raise ValueError('分页提前结束')
            rows.extend(part)
            page += 1
        old = [canonical(r) for r in snapshot.get(direction, [])]
        live = [canonical(r) for r in rows]
        from collections import Counter
        a,b = Counter(live),Counter(old)
        result[direction] = {'live':total,'returned':len(rows),'snapshot':len(old),
            'added':[r[0] for r in (a-b).elements()], 'missing_or_changed':[r[0] for r in (b-a).elements()],
            'before_2022':sum(r[1]<'2022-01-01' for r in live)}
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print({k:{a:len(v) if isinstance(v,list) else v for a,v in x.items()} for k,x in result.items()})


if __name__ == '__main__':
    main()
