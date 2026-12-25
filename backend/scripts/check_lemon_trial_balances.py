"""Compare live Lemon monthly trial movements against imported voucher lines."""
import argparse
import json
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.foundation.models import Entity
from check_lemon_live_periods import call


def money(v):
    return Decimal(str(v or 0).replace(',', ''))


def main():
    p=argparse.ArgumentParser()
    for name in ('launcher','output','entity'):
        p.add_argument('--'+name,required=True)
    p.add_argument('--snapshot',help='保存来源科目余额表供历史对照')
    args=p.parse_args()
    launcher=Path(args.launcher)
    periods=call(launcher,'setting-period-list',{'_outputMode':'full'})['数据列表']
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        entity=db.scalar(select(Entity).where(Entity.name==args.entity))
        if not entity: raise ValueError('主体不存在')
        vouchers=db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id==entity.id,
            HistoricalVoucher.period_ym<'2026-06')).all()
        movements=defaultdict(list)
        for v in vouchers:
            movements[v.period_ym].extend(v.lines)
    results=[]
    snapshots=[]
    for period in periods:
        ym=f"{period['会计年度']:04d}-{period['会计月份']:02d}"
        if ym>='2026-06': continue
        pid=period['内部期间ID']
        try:
            data=call(launcher,'account-book-trial-balance-query',{'query':{'period_s':pid,'period_e':pid},'_outputMode':'full'})
            rows=data['数据列表']
            if len(rows)!=data['总数']: raise ValueError('余额表返回不完整')
            snapshots.append({'period':ym,'rows':rows})
            dif=[]
            for row in rows:
                code=str(row['科目编码'])
                lines=[l for l in movements[ym] if code=='0' or str(l['subject_code']).startswith(code)]
                debit=sum((money(l['debit']) for l in lines),Decimal(0))
                credit=sum((money(l['credit']) for l in lines),Decimal(0))
                expected=(money(row['本期发生-借方']),money(row['本期发生-贷方']))
                opening=money(row['期初余额-借方'])-money(row['期初余额-贷方'])
                closing=money(row['期末余额-借方'])-money(row['期末余额-贷方'])
                if (debit,credit)!=expected or opening+debit-credit!=closing:
                    dif.append({'code':code,'name':row['科目名称'],'local':[str(debit),str(credit)],
                        'source':list(map(str,expected)),'source_opening':str(opening),'source_closing':str(closing)})
            results.append({'period':ym,'rows':len(rows),'differences':dif})
        except Exception as exc:
            results.append({'period':ym,'error':str(exc)[:200]})
        Path(args.output).write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
        if args.snapshot:
            Path(args.snapshot).write_text(json.dumps({'account':args.entity,'source':'lemon_acc_trial_balance',
                'periods':snapshots},ensure_ascii=False,separators=(',',':')),encoding='utf8')
        print(ym, '异常' if 'error' in results[-1] else f"{len(results[-1]['differences'])} 差异",flush=True)


if __name__=='__main__': main()
