"""Read May closing supplier auxiliary balances from ACC for cutover review."""
import argparse
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from export_lemon_auxiliary_masters import run


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--launcher", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--account", required=True)
    args = p.parse_args()
    current = subprocess.run([sys.executable,str(args.launcher),"account","current"],
        capture_output=True,encoding="utf-8",check=True,timeout=30)
    context = json.loads(current.stdout)
    if context.get("activeProduct") != "acc" or context.get("current",{}).get("accountSetName") != args.account:
        raise ValueError("当前财务账套与指定主体不一致")
    periods = run(args.launcher, "setting-period-list", {"_outputMode":"full"})
    may = [r for r in periods if r["会计年度"] == 2026 and r["会计月份"] == 5]
    if len(may) != 1:
        raise ValueError("2026年5月期间不唯一")
    pid = may[0]["内部期间ID"]
    rows = run(args.launcher, "account-book-aa-trial-balance-query", {"query":{
        "period_s":pid,"period_e":pid,"aa_type":10002,"sbj_id":"2202","showall":True},
        "_outputMode":"full"})
    masters = run(args.launcher, "setting-assist-list-by-type",
        {"query":{"aaTypeId":10002,"showAll":True},"_outputMode":"full"})
    by_code = {}
    for master in masters:
        by_code.setdefault(str(master["编码"]), []).append(master)
    def money(value):
        return Decimal(str(value or 0).replace(",",""))
    lines, totals = [], []
    for row in rows:
        code = str(row["辅助核算编码"])
        net = money(row["期末余额-借方"]) - money(row["期末余额-贷方"])
        if code == "-":
            totals.append(net)
            continue
        matches = by_code.get(code, [])
        master = matches[0] if len(matches) == 1 else None
        lines.append({"source_code":code,"source_id":master["辅助核算ID"] if master else None,
            "name":master["名称"] if master else row["辅助核算项目"],
            "tax_id":master.get("统一社会信用代码") if master else None,
            "debit":str(max(net,Decimal(0))),"credit":str(max(-net,Decimal(0))),
            "master_match":bool(master)})
    net = sum((money(r["debit"])-money(r["credit"]) for r in lines),Decimal(0))
    result = {"account":args.account,"period":"2026-05","subject_code":"2202",
        "source":"lemon_acc_auxiliary_trial","lines":lines,"source_totals":[str(x) for x in totals],
        "matches_total":len(totals)==1 and net==totals[0],"posting_allowed":False}
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(len(lines),sum(r["master_match"] for r in lines),result["matches_total"])


if __name__ == "__main__":
    main()
