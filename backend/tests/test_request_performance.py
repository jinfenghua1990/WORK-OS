from __future__ import annotations

import json
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.performance import RequestPerformanceMiddleware, current_metrics


class TestRequestPerformance(unittest.TestCase):
    def test_sync_request_metrics_use_route_template_and_exclude_secrets(self):
        app = FastAPI()
        app.add_middleware(RequestPerformanceMiddleware)

        @app.get("/api/items/{item_id}")
        def item(item_id: str):
            metrics = current_metrics.get()
            assert metrics is not None
            metrics.record_sql(0.02)
            metrics.record_sql(0.03, failed=True)
            metrics.acquisition_count = 1
            metrics.acquisition_seconds = 0.01
            return {"ok": True}

        with self.assertLogs("uvicorn.error", level="INFO") as logs:
            with TestClient(app) as client:
                assert client.get("/api/items/private-id?secret=hidden",
                                  headers={"Authorization": "private-token"}).status_code == 200
        record = json.loads(logs.records[-1].message)
        assert record["route"] == "/api/items/{item_id}"
        assert record["sql_count"] == 2
        assert record["sql_errors"] == 1
        assert record["sql_ms"] == 50
        assert record["sql_max_ms"] == 30
        assert record["db_acquisition_ms"] == 10
        assert record["status"] == 200
        assert all(secret not in logs.records[-1].message
                   for secret in ["private-id", "hidden", "private-token"])
        assert current_metrics.get() is None


    def test_concurrent_requests_and_failures_are_isolated(self):
        app = FastAPI()
        app.add_middleware(RequestPerformanceMiddleware)

        @app.get("/api/count/{count}")
        def count_sql(count: int):
            metrics = current_metrics.get()
            for _ in range(count):
                metrics.record_sql(0.001)
            if count == 3:
                raise HTTPException(status_code=403)
            return {"count": count}

        with self.assertLogs("uvicorn.error", level="INFO") as logs:
            with TestClient(app) as client, ThreadPoolExecutor(max_workers=3) as executor:
                responses = list(executor.map(lambda i: client.get(f"/api/count/{i}"), (1, 2, 3)))
                assert [r.status_code for r in responses] == [200, 200, 403]
                assert client.get("/api/not-found?password=hidden").status_code == 404
                assert client.get("/not-api").status_code == 404
        records = [json.loads(r.message) for r in logs.records if r.name == "uvicorn.error"]
        assert sorted((r["sql_count"], r["status"]) for r in records) == [
            (0, 404), (1, 200), (2, 200), (3, 403)
        ]
        assert "hidden" not in " ".join(logs.output)
        assert current_metrics.get() is None
