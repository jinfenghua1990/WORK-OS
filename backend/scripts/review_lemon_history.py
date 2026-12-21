"""Read-only LemonCloud invoice extraction for historical classification review."""
import argparse
import json
import os
import subprocess
from collections import Counter
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--launcher", required=True)
    parser.add_argument("--account", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    def call(command, payload=None):
        proc = subprocess.run(["python", args.launcher, *command],
            input=json.dumps(payload) if payload is not None else None,
            capture_output=True, text=True, encoding="utf8", timeout=100,
            env={**os.environ, "PYTHONUTF8": "1"})
        result = json.loads(proc.stdout)
        if proc.returncode or not result.get("ok"):
            raise RuntimeError("柠檬云查询失败，未写入业务数据")
        return result

    def verify():
        context = call(["account", "current"])["result"]
        if context["activeProduct"] != "acc" or context["current"]["accountSetName"] != args.account:
            raise RuntimeError("当前财务账套不匹配")

    verify()
    output = {"account": args.account, "start": "2022-01", "end": "2026-05", "directions": {}}
    for direction, action in [("input", "invoice-purchase-paging-list"), ("output", "invoice-sales-paging-list")]:
        records = {}
        for year in range(2022, 2027):
            end = f"{year}-12-31" if year < 2026 else "2026-05-31"
            data = call(["action", "run", "acc", action, "--json-stdin"],
                {"query": {"pageIndex": 1, "pageSize": 1000},
                 "body": {"startDate": f"{year}-01-01", "endDate": end}, "_outputMode": "full"})["data"]
            rows = data.get("数据列表") or []
            total = int(data.get("总数") or 0)
            if len(rows) != total or data.get("dataCompleteness", {}).get("complete") is False:
                raise RuntimeError(f"{direction} {year} 列表不完整，停止生成汇总")
            for row in rows:
                number = str(row.get("发票号码") or "").strip()
                if not number:
                    raise RuntimeError("存在无号码发票，需人工核对")
                if number in records:
                    raise RuntimeError("存在重复发票号码，需人工核对")
                records[number] = {key: row.get(key) for key in (
                    "发票号码", "开票日期", "发票状态", "业务类型", "商品名称", "合计金额", "合计税额",
                    "价税合计", "关联凭证", "供应商名称", "客户名称")}
        output["directions"][direction] = list(records.values())
        print(direction, len(records), Counter(str(r.get("业务类型") or "未提供") for r in records.values()))
    verify()
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
