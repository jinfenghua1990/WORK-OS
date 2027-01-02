"""Unit tests for Cloudflare Tunnel reverse-proxy IP attribution & YAML validation."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.modules.foundation import deps


def _fake_request(headers: dict[str, str], host: str = "172.18.0.5") -> SimpleNamespace:
    lower = {k.lower(): v for k, v in headers.items()}
    return SimpleNamespace(headers=lower, client=SimpleNamespace(host=host))


def test_get_client_ip_prefers_cf_connecting_ip_when_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        deps,
        "get_settings",
        lambda: SimpleNamespace(trust_forwarded_for=True, trusted_edge_hops=0),
    )
    req = _fake_request({"CF-Connecting-IP": "203.0.113.42", "X-Forwarded-For": "198.51.100.1, 203.0.113.42"})
    assert deps.get_client_ip(req) == "203.0.113.42"


def test_get_client_ip_ignores_cf_connecting_ip_when_untrusted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        deps,
        "get_settings",
        lambda: SimpleNamespace(trust_forwarded_for=False, trusted_edge_hops=0),
    )
    req = _fake_request({"CF-Connecting-IP": "203.0.113.42"}, host="100.75.210.38")
    assert deps.get_client_ip(req) == "100.75.210.38"


def test_q4_cloudflared_compose_is_valid_yaml() -> None:
    root = Path(__file__).resolve().parents[2]
    data = yaml.safe_load((root / "docker" / "q4-cloudflared.compose.yaml").read_text(encoding="utf-8"))
    svc = data["services"]["q4-cloudflared"]
    assert svc["container_name"] == "workos-q4-cloudflared"
    assert "TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN}" in svc["environment"]
    workflow = yaml.safe_load((root / ".github" / "workflows" / "deploy-zspace-q4.yml").read_text(encoding="utf-8"))
    assert "deploy" in workflow["jobs"]
