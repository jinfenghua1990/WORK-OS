"""Small TCP forwarder for the Q4 PostgreSQL service over its Tailscale IP.

The Docker port mapping binds the listener to the Q4 Tailscale interface only.
PostgreSQL still performs password authentication; Tailscale encrypts the hop.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

CHUNK_SIZE = 64 * 1024
CONNECT_TIMEOUT_SECONDS = 10


async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while chunk := await reader.read(CHUNK_SIZE):
        writer.write(chunk)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()
        await writer.drain()


async def _close(writer: asyncio.StreamWriter | None) -> None:
    if writer is None:
        return
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass


async def _handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    target_host: str,
    target_port: int,
) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    try:
        upstream_reader, upstream_writer = await asyncio.wait_for(
            asyncio.open_connection(target_host, target_port),
            timeout=CONNECT_TIMEOUT_SECONDS,
        )
        await asyncio.gather(
            _relay(reader, upstream_writer),
            _relay(upstream_reader, writer),
        )
    except (OSError, asyncio.TimeoutError):
        logging.warning("Q4 PostgreSQL proxy connection failed")
    finally:
        await _close(upstream_writer)
        await _close(writer)


async def _serve(args: argparse.Namespace) -> None:
    server = await asyncio.start_server(
        lambda reader, writer: _handle_client(
            reader,
            writer,
            target_host=args.target,
            target_port=args.target_port,
        ),
        host=args.listen,
        port=args.port,
        backlog=128,
        reuse_address=True,
    )
    logging.info(
        "Q4 PostgreSQL proxy listening on %s:%s to service %s:%s",
        args.listen,
        args.port,
        args.target,
        args.target_port,
    )
    async with server:
        await server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=15432)
    parser.add_argument("--target", default="workos-q4-db")
    parser.add_argument("--target-port", type=int, default=5432)
    parser.add_argument("--check-database", action="store_true")
    args = parser.parse_args()
    if args.check_database:
        _check_database()
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(_serve(args))


def _check_database() -> None:
    import psycopg

    url = os.environ.get("Q4_RUNTIME_DATABASE_URL", "")
    if not url:
        raise SystemExit("Q4_RUNTIME_DATABASE_URL is required")
    with psycopg.connect(url, connect_timeout=8) as connection:
        version = connection.execute("select current_setting('server_version')").fetchone()[0]
        role = connection.execute(
            "select current_user, rolsuper from pg_roles where rolname = current_user"
        ).fetchone()
        connection.execute("create temp table q4_proxy_probe(id integer primary key, value integer)")
        connection.execute("insert into q4_proxy_probe values (1, 10)")
        connection.execute("update q4_proxy_probe set value = 11 where id = 1")
        result = connection.execute(
            "select count(*), max(value) from q4_proxy_probe"
        ).fetchone()
        connection.rollback()
    if not version.startswith("18.") or role != ("workos_app", False) or result != (1, 11):
        raise SystemExit("Q4 runtime database verification failed")
    print("Q4_RUNTIME_DATABASE_RW=verified")


if __name__ == "__main__":
    main()
