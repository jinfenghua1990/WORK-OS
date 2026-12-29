from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
import secrets

from openpyxl import load_workbook

from app.modules.accountant_pack import service as pack_service
from test_stage2_l2 import _login, stage2_client


def test_accountant_pack_overview_export_and_mail(stage2_client, tmp_path, monkeypatch) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")

    monkeypatch.setattr(pack_service, "MAIL_CONFIG_PATH", tmp_path / "mail_config.json")
    monkeypatch.setattr(pack_service, "DELIVERY_LOG_PATH", tmp_path / "delivery_logs.json")

    token = secrets.token_hex(3).upper()
    entity_res = client.post(
        "/api/v1/foundation/entities",
        json={
            "code": f"AP{token}",
            "name": f"月度报送测试{token}",
            "taxpayer_type": "general",
            "base_currency": "CNY",
        },
    )
    assert entity_res.status_code == 201, entity_res.text
    eid = entity_res.json()["id"]

    ov_res = client.get(f"/api/v1/accountant-pack/overview?entity_id={eid}&year=2026&month=11")
    assert ov_res.status_code == 200, ov_res.text
    ov = ov_res.json()
    assert ov["period"] == "2026-11"
    assert len(ov["trend_6m"]) == 6
    assert ov["summary"]["bank_count"] == 0
    assert ov["mail_status"]["configured"] is False

    exp_res = client.get(f"/api/v1/accountant-pack/export?entity_id={eid}&year=2026&month=11")
    assert exp_res.status_code == 200
    assert "spreadsheetml" in exp_res.headers["content-type"]
    wb = load_workbook(BytesIO(exp_res.content))
    assert wb.sheetnames == ["01_月度总览", "02_银行流水明细", "03_销售金额汇总", "04_出库明细(SKU)"]

    # Unconfigured send returns clear 400 error
    fail_send = client.post(
        "/api/v1/accountant-pack/send-email",
        json={"entity_id": eid, "year": 2026, "month": 11, "to_addrs": ["acc@example.com"]},
    )
    assert fail_send.status_code == 400
    assert fail_send.json()["code"] == "SMTP_NOT_CONFIGURED"

    # Keep the fake SMTP test independent of local DNS and proxy settings.
    monkeypatch.setattr(pack_service, "socket", SimpleNamespace(
        IPPROTO_TCP=pack_service.socket.IPPROTO_TCP,
        getaddrinfo=lambda host, port, proto: [(None, None, proto, "", ("1.1.1.1", 0))],
    ))
    # Save SMTP config and verify masked response
    cfg_res = client.put(
        "/api/v1/accountant-pack/mail-config",
        json={
            "smtp_host": "smtp.qq.com",
            "smtp_port": 465,
            "smtp_username": "sender@qq.com",
            "smtp_password": "secret_auth_code",
            "smtp_from": "sender@qq.com",
            "default_to": "acc@example.com",
        },
    )
    assert cfg_res.status_code == 200, cfg_res.text
    cfg = cfg_res.json()
    assert cfg["configured"] is True
    assert cfg["has_password"] is True
    assert "smtp_password" not in cfg

    sent_payloads = []

    class DummySMTP:
        def __init__(self, host: str, port: int, timeout: int = 30) -> None:
            self.host = host
            self.port = port

        def login(self, user: str, pwd: str) -> None:
            assert user == "sender@qq.com"
            assert pwd == "secret_auth_code"

        def sendmail(self, from_addr: str, to_addrs: list[str], raw: str) -> dict:
            sent_payloads.append((from_addr, to_addrs, len(raw)))
            return {}

        def quit(self) -> None:
            return None

    monkeypatch.setattr(pack_service.smtplib, "SMTP_SSL", DummySMTP)

    send_res = client.post(
        "/api/v1/accountant-pack/send-email",
        json={"entity_id": eid, "year": 2026, "month": 11, "to_addrs": ["acc@example.com"], "note": "请查收"},
    )
    assert send_res.status_code == 200, send_res.text
    assert send_res.json()["ok"] is True
    assert send_res.json()["log"]["status"] == "sent"
    assert len(sent_payloads) == 1
    assert sent_payloads[0][1] == ["acc@example.com"]
