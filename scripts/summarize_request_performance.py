"""Summarize structured WORK-OS request logs; no database or credentials needed.

Usage: python scripts/summarize_request_performance.py < server.log
Supports plain Uvicorn logs and JSON Lines with a Cloud Logging textPayload.
Keep deployment/revision distinct; use comparable time windows and status codes.
"""
from collections import defaultdict
import csv
import json
import math
import statistics
import sys


def parse(line):
    try:
        item = json.loads(line[line.index("{"):])
        if "textPayload" in item:
            payload = item["textPayload"]
            item = json.loads(payload[payload.index("{"):])
        elif "jsonPayload" in item:
            item = item["jsonPayload"]
        if item.get("event") == "work_os.request_performance":
            return item
    except (ValueError, TypeError, AttributeError, KeyError):
        pass
    return None


def summarize(lines):
    groups = defaultdict(list)
    for line in lines:
        item = parse(line)
        if item is None:
            continue
        key = tuple(item.get(k) or "" for k in (
            "deployment", "service", "revision", "method", "route", "status"
        ))
        groups[key].append(item)

    for key, rows in sorted(groups.items()):
        timings = sorted(row["duration_ms"] for row in rows)
        mean = lambda field: round(statistics.mean(row[field] for row in rows), 2)
        yield (*key, len(rows), round(statistics.median(timings), 2),
               timings[math.ceil(len(rows) * 0.95) - 1], timings[-1],
               mean("sql_count"), mean("sql_ms"), mean("db_acquisition_ms"),
               sum(row["sql_errors"] for row in rows),
               sum(row["db_acquisition_errors"] for row in rows))


if __name__ == "__main__":
    writer = csv.writer(sys.stdout)
    writer.writerow(("deployment", "service", "revision", "method", "route", "status",
                     "samples", "p50_ms", "p95_ms", "max_ms", "mean_sql_count",
                     "mean_sql_ms", "mean_db_acquisition_ms", "sql_errors", "db_acquisition_errors"))
    writer.writerows(summarize(sys.stdin))
