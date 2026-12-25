"""Read auxiliary master data and balances from the selected ACC account via LemonClaw."""
import argparse
import json
import subprocess
import sys
from pathlib import Path


def run(launcher, action, payload):
    result = subprocess.run([sys.executable, str(launcher), "action", "run", "acc", action, "--json-stdin"],
        input=json.dumps(payload), capture_output=True, encoding="utf-8", timeout=120)
    response = json.loads(result.stdout)
    if result.returncode or not response.get("ok"):
        raise RuntimeError(f"{action}: {response.get('error', 'request failed')}")
    data = response["data"]
    if data.get("dataCompleteness", {}).get("complete") is False:
        raise RuntimeError(f"{action}: incomplete result")
    return data["数据列表"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--launcher", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    categories = run(args.launcher, "setting-assist-type-full-list", {"_outputMode":"full"})
    result = {"categories": categories, "masters": {}}
    for category in categories:
        code = category["辅助核算类别编码"]
        if not category["是否可操作"]:
            continue
        result["masters"][str(code)] = run(args.launcher, "setting-assist-list-by-type",
            {"query":{"aaTypeId":code, "showAll":True}, "_outputMode":"full"})
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k:len(v) for k,v in result["masters"].items()}))


if __name__ == "__main__":
    main()
