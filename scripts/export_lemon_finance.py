"""Export read-only LemonClaw ACC voucher data into a local migration package.

Run with the authenticated LemonClaw skill installed. Never commit the output.
No source or destination accounting records are modified.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def call(launcher, args, payload=None):
    process = subprocess.run(
        [sys.executable, str(launcher), *args],
        input=json.dumps(payload, ensure_ascii=False) if payload is not None else None,
        capture_output=True, text=True, encoding="utf-8", timeout=300,
    )
    try:
        result = json.loads(process.stdout)
    except ValueError as exc:
        raise RuntimeError("LemonClaw 未返回有效 JSON") from exc
    if process.returncode or not result.get("ok"):
        raise RuntimeError("LemonClaw 查询失败，请检查认证与账套")
    return result


def write_json(path, value):
    content = json.dumps(value, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(content)
    os.replace(tmp, path)
    return hashlib.sha256(content).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--account-name", required=True)
    parser.add_argument("--launcher", type=Path, default=Path.home() / ".codex/skills/lemonclaw/launcher/lemonclaw_launcher.py")
    args = parser.parse_args()
    current = call(args.launcher, ["account", "current"])
    context = current.get("current", {})
    if current.get("activeProduct") != "acc" or context.get("accountSetName") != args.account_name:
        raise RuntimeError("请先确认并选择指定的云财务账套")
    expected_asid = os.environ.get("LEMONCLAW_EXPECTED_ASID")
    expected_serviceid = os.environ.get("LEMONCLAW_EXPECTED_SERVICEID")
    if not expected_asid or not expected_serviceid:
        raise RuntimeError("缺少账套身份绑定配置")
    def verify_context():
        current = call(args.launcher, ["account", "current"])
        ctx = current.get("current", {})
        if (current.get("activeProduct") != "acc" or ctx.get("accountSetName") != args.account_name
                or str(ctx.get("asid")) != expected_asid or str(ctx.get("serviceid")) != expected_serviceid):
            raise RuntimeError("当前账套与绑定主体不匹配，已停止导出")
    verify_context()
    args.output.mkdir(parents=True, exist_ok=True)
    subjects = call(args.launcher, ["action", "run", "acc", "setting-subject-list", "--json-stdin"], {
        "query": {"showDisabled": True}, "_outputMode": "full",
    })["data"]
    write_json(args.output / "subjects.json", subjects)
    periods = call(args.launcher, ["action", "run", "acc", "setting-period-list", "--json-stdin"], {"_outputMode": "full"})["data"]["数据列表"]
    manifest = {"source": "lemon_acc", "account": args.account_name, "periods": [], "complete": False}
    write_json(args.output / "periods.json", periods)
    for period in periods:
        verify_context()
        pid = period["内部期间ID"]
        label = f"{period['会计年度']}-{int(period['会计月份']):02d}"
        result = call(args.launcher, ["action", "run", "acc", "voucher-paging-list", "--json-stdin"], {
            "query": {"selectorType": 0, "startPId": pid, "endPId": pid, "pageIndex": 1, "pageSize": 1000},
            "_outputMode": "full",
        })["data"]
        verify_context()
        rows = result.get("数据列表")
        total = result.get("总数")
        if not isinstance(rows, list) or total is None:
            raise RuntimeError(f"{label} 返回结构异常")
        digest = write_json(args.output / f"vouchers-{label}.json", {"period": period, "total": total, "rows": rows})
        manifest["periods"].append({"period": label, "total": total, "received": len(rows), "sha256": digest, "complete": len(rows) == int(total)})
        write_json(args.output / "manifest.json", manifest)
        print(f"{label}: {len(rows)}/{total}", flush=True)
    manifest["complete"] = all(p["complete"] for p in manifest["periods"])
    write_json(args.output / "manifest.json", manifest)
    if not manifest["complete"]:
        raise RuntimeError("部分期间数据不完整，禁止导入")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError, KeyError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
