import asyncio

from app.ops.q4_db_proxy import _handle_client


def test_tcp_forwarder_relays_postgresql_protocol_bytes():
    async def run_probe():
        async def echo(reader, writer):
            while chunk := await reader.read(64 * 1024):
                writer.write(chunk)
                await writer.drain()
            writer.close()
            await writer.wait_closed()

        target = await asyncio.start_server(echo, "127.0.0.1", 0)
        target_port = target.sockets[0].getsockname()[1]
        proxy = await asyncio.start_server(
            lambda reader, writer: _handle_client(
                reader,
                writer,
                target_host="127.0.0.1",
                target_port=target_port,
            ),
            "127.0.0.1",
            0,
        )
        try:
            proxy_port = proxy.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            payload = b"workos-q4-proxy-probe"
            writer.write(payload)
            await writer.drain()
            received = await asyncio.wait_for(reader.readexactly(len(payload)), timeout=2)
            assert received == payload
            writer.close()
            await writer.wait_closed()
        finally:
            proxy.close()
            target.close()
            await proxy.wait_closed()
            await target.wait_closed()

    asyncio.run(run_probe())
