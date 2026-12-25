"""Read-only export of auxiliary references for historical review."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from check_lemon_live_periods import call


def main():
    parser = argparse.ArgumentParser()
    for name in ("launcher", "subjects", "account", "output"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    launcher = Path(args.launcher)
    current = subprocess.run([sys.executable, str(launcher), "account", "current"],
        capture_output=True, text=True, encoding="utf8", check=True)
    if json.loads(current.stdout)["current"]["accountSetName"] != args.account:
        raise ValueError("当前账套与指定主体不一致")
    subject_path = Path(args.subjects)
    manifest = json.loads((subject_path.parent / "manifest.json").read_text(encoding="utf8"))
    if not manifest.get("complete") or manifest.get("account") != args.account or manifest.get("source") != "lemon_acc":
        raise ValueError("科目导出账套或完整性校验失败")
    subjects = json.loads(subject_path.read_text(encoding="utf8"))["数据列表"]
    config = {str(s["科目编码"]): str(s["辅助核算类别ID"]) for s in subjects
              if s.get("辅助核算") and str(s.get("辅助核算类别ID")) in ("10001", "10002")}
    masters = {}
    for kind in sorted(set(config.values())):
        data = call(launcher, "setting-assist-list-by-type",
                    {"query": {"aaTypeId": int(kind), "showAll": True}, "_outputMode": "full"})
        masters[kind] = {str(r["辅助核算ID"]): {"code": str(r.get("编码") or ""),
            "name": str(r.get("名称") or ""),
            "tax_id": str(r.get("统一社会信用代码") or "")} for r in data["数据列表"]}
    result = {"source": "lemon_acc_auxiliary", "account": args.account, "subjects": config, "masters": masters}
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print("辅助核算类别", len(masters), "科目配置", len(config))


if __name__ == "__main__":
    main()
