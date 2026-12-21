from pathlib import Path
import json
import sys
from sqlalchemy import create_engine, select
from app.core.config import get_settings
from app.modules.ledger.models import Account
from app.modules.ledger.account_codes import is_forbidden

def main():
    root = Path(__file__).resolve().parents[2]
    rows = json.loads((root / '.local/lemon-voucher-export/subjects.json').read_text(encoding='utf-8-sig'))['数据列表']
    ids = {r['科目ID']: r['科目编码'] for r in rows}
    codes = set(ids.values())
    if len(codes) != len(rows) or any(is_forbidden(c) for c in codes):
        raise RuntimeError('Duplicate or forbidden codes')
    required = {'5001','5051','5401','5601','5602','5603','3103'}
    if not required <= codes:
        raise RuntimeError('Missing required accounts')
    engine = create_engine(get_settings().database_url)
    with engine.begin() as conn:
        existing = {r.code: r for r in conn.execute(select(Account.__table__))}
        for r in rows:
            code = r['科目编码']
            parent = ids.get(r['父级科目ID'])
            if r['父级科目ID'] and not parent:
                raise RuntimeError('Missing parent ' + code)
            category = {1:'asset',2:'liability',4:'equity',5:'cost',6:'revenue'}[r['科目类别']]
            if code.startswith(('540','560','571','580')):
                category = 'expense'
            if code in existing:
                if existing[code].name != r['科目名称'] and existing[code].name != r['完整科目名称']:
                    raise RuntimeError('Existing name conflict ' + code)
                continue
            if '--apply' in sys.argv:
                conn.execute(Account.__table__.insert().values(code=code,name=r['完整科目名称'],
                    category=category,normal_side='debit' if r['余额方向']==1 else 'credit',
                    parent_code=parent,requires_party=bool(r['辅助核算']),requires_business_line=False,
                    requires_project=False,is_system=True,is_active=r['状态']==0))
        print('source',len(rows),'existing',len(existing),'missing',len(codes-existing.keys()),'apply', '--apply' in sys.argv)

if __name__ == '__main__':
    main()
