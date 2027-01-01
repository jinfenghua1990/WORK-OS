from __future__ import annotations

import asyncio
import ipaddress
import struct

import pytest

from app.ops.cloudrun_tailnet import (
    BackgroundSocks5Bridge,
    handle_socks5_tunnel_client,
    is_tailnet_host,
    normalize_authkey,
    rewrite_database_url_for_local_proxy,
    sanitize_hostname,
)


def test_rewrite_database_url_for_local_proxy_accepts_tailnet_ip_and_ts_net():
    route = rewrite_database_url_for_local_proxy(
        "postgresql+psycopg://workos_app:p%40ss%3A1@100.75.210.38:15432/workos",
        local_port=15432,
    )
    assert route.target_host == "100.75.210.38"
    assert route.target_port == 15432
    assert route.local_port == 15432
    assert route.rewritten_database_url == "postgresql+psycopg://workos_app:p%40ss%3A1@127.0.0.1:15432/workos"

    ts_route = rewrite_database_url_for_local_proxy(
        "postgresql+psycopg://workos_app:secret@zspace-q4.tail1234.ts.net/workos",
        local_port=16432,
    )
    assert ts_route.target_host == "zspace-q4.tail1234.ts.net"
    assert ts_route.target_port == 5432
    assert ts_route.rewritten_database_url.endswith("@127.0.0.1:16432/workos")


def test_rewrite_database_url_rejects_public_non_tailnet_hosts():
    assert is_tailnet_host("100.75.210.38") is True
    assert is_tailnet_host("zspace-q4.tailnet.ts.net") is True
    assert is_tailnet_host("1.2.3.4") is False
    assert is_tailnet_host("db.example.com") is False

    with pytest.raises(ValueError, match="Tailscale IP"):
        rewrite_database_url_for_local_proxy(
            "postgresql+psycopg://workos_app:secret@aws-0-ap-northeast-1.pooler.supabase.com:5432/postgres"
        )


def test_normalize_authkey_and_hostname():
    assert normalize_authkey("tskey-client-abc123") == "tskey-client-abc123?ephemeral=true&preauthorized=true"
    assert normalize_authkey("tskey-client-abc123?ephemeral=false") == "tskey-client-abc123?ephemeral=false"
    assert normalize_authkey("tskey-auth-xyz") == "tskey-auth-xyz"
    assert sanitize_hostname("work-os-production_00099") == "work-os-production-00099"
    assert len(sanitize_hostname("a" * 80)) == 63


def test_socks5_tunnel_relays_bytes_end_to_end():
    async def run_probe() -> None:
        # 1) Echo backend representing Q4 PostgreSQL
        async def echo_backend(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            while chunk := await reader.read(65536):
                writer.write(chunk)
                await writer.drain()
            writer.close()
            await writer.wait_closed()

        backend = await asyncio.start_server(echo_backend, "127.0.0.1", 0)
        backend_port = backend.sockets[0].getsockname()[1]

        # 2) Minimal RFC 1928 SOCKS5 server representing tailscaled --socks5-server
        async def mock_socks5(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            ver, nmethods = await reader.readexactly(2)
            assert ver == 5
            methods = await reader.readexactly(nmethods)
            assert 0 in methods
            writer.write(b"\x05\x00")
            await writer.drain()

            ver, cmd, _rsv, atyp = await reader.readexactly(4)
            assert (ver, cmd) == (5, 1)
            if atyp == 1:
                host = str(ipaddress.ip_address(await reader.readexactly(4)))
            elif atyp == 3:
                length = (await reader.readexactly(1))[0]
                host = (await reader.readexactly(length)).decode("utf-8")
            else:
                raise AssertionError(f"Unexpected atyp {atyp}")
            (port,) = struct.unpack("!H", await reader.readexactly(2))
            upstream_r, upstream_w = await asyncio.open_connection(host, port)
            writer.write(b"\x05\x00\x00\x01" + b"\x7f\x00\x00\x01" + struct.pack("!H", port))
            await writer.drain()

            async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
                while data := await src.read(65536):
                    dst.write(data)
                    await dst.drain()
                if dst.can_write_eof():
                    dst.write_eof()

            try:
                await asyncio.gather(pipe(reader, upstream_w), pipe(upstream_r, writer))
            finally:
                upstream_w.close()
                writer.close()

        socks = await asyncio.start_server(mock_socks5, "127.0.0.1", 0)
        socks_port = socks.sockets[0].getsockname()[1]

        # 3) Local TCP -> SOCKS5 tunnel under test
        tunnel = await asyncio.start_server(
            lambda r, w: handle_socks5_tunnel_client(
                r,
                w,
                socks_host="127.0.0.1",
                socks_port=socks_port,
                target_host="127.0.0.1",
                target_port=backend_port,
            ),
            "127.0.0.1",
            0,
        )
        tunnel_port = tunnel.sockets[0].getsockname()[1]

        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", tunnel_port)
            payload = b"workos-cloudrun-tailnet-postgres-probe"
            writer.write(payload)
            await writer.drain()
            received = await asyncio.wait_for(reader.readexactly(len(payload)), timeout=2.0)
            assert received == payload
            writer.close()
            await writer.wait_closed()
        finally:
            tunnel.close()
            socks.close()
            backend.close()
            await tunnel.wait_closed()
            await socks.wait_closed()
            await backend.wait_closed()

    asyncio.run(run_probe())


def test_background_bridge_starts_and_stops_cleanly():
    bridge = BackgroundSocks5Bridge(
        local_port=0,
        socks_host="127.0.0.1",
        socks_port=1055,
        target_host="100.75.210.38",
        target_port=15432,
    )
    bridge.start()
    bridge.stop()


def test_parse_socks5_proxy_and_local_worker_opt_out(monkeypatch):
    from app.core.runtime import local_queue_runtime
    from app.ops.cloudrun_tailnet import parse_socks5_proxy

    assert parse_socks5_proxy("127.0.0.1:11055") == ("127.0.0.1", 11055)
    assert parse_socks5_proxy("socks5://127.0.0.1:11055") == ("127.0.0.1", 11055)
    assert parse_socks5_proxy("127.0.0.1", default_port=1055) == ("127.0.0.1", 1055)
    with pytest.raises(ValueError):
        parse_socks5_proxy("")
    with pytest.raises(ValueError):
        parse_socks5_proxy("127.0.0.1:70000")

    fake_cfg = type("Cfg", (), {"app_env": "production"})()
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.setenv("WORKOS_DISABLE_LOCAL_WORKERS", "true")
    assert local_queue_runtime(fake_cfg) is False
    monkeypatch.delenv("WORKOS_DISABLE_LOCAL_WORKERS", raising=False)
    assert local_queue_runtime(fake_cfg) is True
