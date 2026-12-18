"""Fetch read-only ACC report snapshots for the periods in an exported package."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
from export_lemon_finance import call, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("--account-name", required=True)
    parser.add_argument("--launcher", type=Path, default=Path.home() / ".codex/skills/lemonclaw/launcher/lemonclaw_launcher.py")
    args = parser.parse_args()
    current = call(args.launcher, ["account", "current"])
    if current.get("activeProduct") != "acc" or current.get("current", {}).get("accountSetName") != args.account_name:
        raise RuntimeError("当前账套与指定账套不一致")
    periods = json.loads((args.package / "periods.json").read_text(encoding="utf-8"))
    output = args.package / "reports"
    output.mkdir(exist_ok=True)
    jobs = []
    for p in periods:
        pid = p["内部期间ID"]
        month = f"{p['会计年度']}-{int(p['会计月份']):02d}"
        for action, query in [
            ("account-book-trial-balance-query", {"period_s": pid, "period_e": pid}),
            ("statement-income-sheet-query", {"PId": pid}),
            ("statement-balance-sheet-query", {"PId": pid}),
            ("statement-cash-flow-statement-query", {"PId": pid, "CalMethod": 1, "IsClass": True}),
        ]:
            jobs.append((month, action, query))

    def fetch(job):
        month, action, query = job
        path = output / f"{month}-{action}.json"
        if path.exists():
            return {"month": month, "action": action, "sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest()}
        result = call(args.launcher, ["action", "run", "acc", action, "--json-stdin"], {"query": query, "_outputMode": "full"})
        digest = write_json(path, result["data"])
        return {"month": month, "action": action, "sha256": digest}

    entries, failures = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fetch, job): job for job in jobs}
        for future in as_completed(futures):
            try:
                entries.append(future.result())
            except Exception as exc:
                failures.append({"month": futures[future][0], "action": futures[future][1], "error": type(exc).__name__})
            if (len(entries) + len(failures)) % 20 == 0:
                print(f"报表 {len(entries)} 成功，{len(failures)} 失败 / {len(jobs)}", flush=True)
    write_json(output / "manifest.json", {"complete": not failures, "entries": entries, "failures": failures})
    print(f"完成 {len(entries)}/{len(jobs)}，失败 {len(failures)}", flush=True)
    if failures:
        raise RuntimeError("部分报表查询失败，请检查并重新运行")


if __name__ == "__main__":
    main()
