"""Read-only live Lemon voucher counts and content comparison against saved exports."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def call(launcher, action, payload):
    p = subprocess.run([sys.executable, str(launcher), 'action', 'run', 'acc', action, '--json-stdin'],
        input=json.dumps(payload), text=True, encoding='utf8', capture_output=True, timeout=90)
    data = json.loads(p.stdout)
    if p.returncode or not data.get('ok'):
        raise RuntimeError(f'{action}: {data.get("error", {}).get("code", p.returncode)}')
    return data['data']


def digest(rows):
    # Ignore list ordering while preserving all voucher content.
    lines = sorted(json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(',', ':')) for r in rows)
    return hashlib.sha256('\n'.join(lines).encode()).hexdigest()


def comparable(rows):
    # The full output contract renamed auxiliary accounting and omits two
    # legacy fields. Compare the fields returned by both versions.
    result = []
    for row in rows:
        head = {k:v for k,v in row.items() if k not in ('凭证分录', '红冲关联信息')}
        lines = []
        for line in row['凭证分录']:
            item = {k:v for k,v in line.items() if k not in ('基础科目名称', '辅助核算ID串', '辅助核算')}
            item['辅助核算'] = line.get('辅助核算', line.get('辅助核算ID串'))
            lines.append(item)
        head['凭证分录'] = lines
        result.append(head)
    return result


def main():
    p = argparse.ArgumentParser()
    for name in ('launcher', 'export-dir', 'output'):
        p.add_argument('--' + name, required=True)
    args = p.parse_args()
    launcher, folder = Path(args.launcher), Path(args.export_dir)
    periods = call(launcher, 'setting-period-list', {'_outputMode':'full'})['数据列表']
    results = []
    for period in periods:
        ym = f"{period['会计年度']:04d}-{period['会计月份']:02d}"
        if ym >= '2026-06':
            continue
        try:
            live = call(launcher, 'voucher-by-period', {'query':{'pid':period['内部期间ID']}, '_outputMode':'full'})
            saved = json.loads((folder / ('vouchers-' + ym + '.json')).read_text(encoding='utf8'))
            rows, old = live['数据列表'], saved['rows']
            results.append({'period':ym,'live_total':live['总数'],'saved_total':saved['total'],
                'content_equal':digest(comparable(rows))==digest(comparable(old)),
                'legacy_fields_verified':False, 'complete':len(rows)==live['总数']})
        except Exception as exc:
            results.append({'period':ym,'error':str(exc)[:200]})
        Path(args.output).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf8')
        print(ym, '异常' if 'error' in results[-1] else '一致' if results[-1]['content_equal'] else '有差异', flush=True)


if __name__ == '__main__':
    main()
