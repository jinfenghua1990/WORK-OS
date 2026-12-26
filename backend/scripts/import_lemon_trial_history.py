"""Archive source trial balances as reference data, without posting journals."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from decimal import Decimal

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import func, select, text
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.deployment_targets import validate_live_runtime
from app.core.storage import get_storage_backend
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.historical_trial import HistoricalTrialBalance


def parse(data, account):
    doc=json.loads(data)
    if doc.get('account')!=account or doc.get('source')!='lemon_acc_trial_balance':
        raise ValueError('来源或主体不匹配')
    periods={}
    fields=('期初余额-借方','期初余额-贷方','本期发生-借方','本期发生-贷方','期末余额-借方','期末余额-贷方')
    for item in doc['periods']:
        period=item['period']
        if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',period) or not '2022-01'<=period<'2026-10' or period in periods:
            raise ValueError('期间重复或超出范围')
        codes=set()
        for row in item['rows']:
            code=str(row['科目编码'])
            if not code or code in codes: raise ValueError('科目编码为空或重复')
            codes.add(code)
            for field in fields:
                value=Decimal(str(row[field]).replace(',',''))
                if not value.is_finite(): raise ValueError('金额无效')
        periods[period]=item['rows']
    if len(periods) not in (53,57) or sorted(periods)!=[f'{2022+i//12}-{1+i%12:02}' for i in range(len(periods))]: raise ValueError('期间数量不完整')
    return periods


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--source',required=True); p.add_argument('--account',required=True)
    p.add_argument('--apply',action='store_true'); args=p.parse_args()
    data=Path(args.source).read_bytes(); periods=parse(data,args.account)
    digest=hashlib.sha256(data).hexdigest(); settings=get_settings(); validate_live_runtime(settings)
    with SessionLocal() as db:
        if not args.apply: db.execute(text('SET TRANSACTION READ ONLY'))
        entity=db.scalar(select(Entity).where(Entity.name==args.account,Entity.is_active))
        if not entity: raise ValueError('主体不存在')
        if args.apply:
            db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f'historical-trial:{entity.id}',0))))
        existing={r.period_ym:r for r in db.scalars(select(HistoricalTrialBalance).where(HistoricalTrialBalance.entity_id==entity.id))}
        conflicts=[p for p,rows in periods.items() if p in existing and existing[p].rows!=rows]
        if conflicts: raise ValueError('已有不同数据，停止写入')
        pending={p:r for p,r in periods.items() if p not in existing}
        print('待写入',len(pending),'重复',len(periods)-len(pending),'差异',len(conflicts))
        if not args.apply or not pending: return
        storage=get_storage_backend(settings)
        if storage.backend_name!='r2': raise ValueError('需要 R2 归档')
        stored=storage.put_bytes(data,content_type='application/json')
        storage.get_bytes(stored.object_key,expected_sha256=digest)
        for period,rows in pending.items():
            db.add(HistoricalTrialBalance(entity_id=entity.id,period_ym=period,rows=rows,
                source_sha256=digest,source_object_key=stored.object_key))
        write_audit_log(db,actor_user_id=None,actor_username='system:lemon-history-import',
            action='historical.trial_balances.import',resource_type='entity',resource_id=entity.id,
            after_snapshot={'periods':len(pending),'sha256':digest,'object_key':stored.object_key})
        db.commit()
        print('已保存',len(pending),'期历史余额参考')


if __name__=='__main__': main()
