"""Cloud Run entrypoint that bridges PostgreSQL traffic to Q4 over userspace Tailscale.

When TAILSCALE_DB_PROXY_ENABLED is not "true", this module immediately execs uvicorn
with zero runtime overhead so local, Q4, and non-tailnet deployments remain unchanged.

When TAILSCALE_DB_PROXY_ENABLED is "true", this module:
1. Validates and rewrites DATABASE_URL from a Tailscale target (100.64.0.0/10 or *.ts.net)
   to a container-local loopback port (127.0.0.1:<local_port>).
2. Starts tailscaled in userspace networking mode (--tun=userspace-networking, --statedir=mem:)
   with a loopback SOCKS5 server.
3. Authenticates using either GCP Workload Identity Federation (TS_CLIENT_ID + GCE metadata
   OIDC token) or a Tailscale OAuth client / auth key (TS_AUTHKEY), passing credentials via
   0600 temporary files rather than command-line arguments.
4. Runs a local TCP-to-SOCKS5 forwarder targeting Q4 PostgreSQL, verifies TCP reachability,
   and supervises uvicorn alongside tailscaled with graceful tailscale logout on shutdown.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url

CHUNK_SIZE = 64 * 1024
DEFAULT_LOCAL_PORT = 15432
DEFAULT_SOCKS_PORT = 1055
DEFAULT_SOCKET_PATH = "/tmp/tailscaled.sock"
DEFAULT_TAGS = "tag:cloud-run"
CONNECT_TIMEOUT_SECONDS = 10.0
TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")
METADATA_IDENTITY_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"
)


@dataclass(frozen=True)
class ProxyRoute:
    target_host: str
    target_port: int
    local_port: int
    rewritten_database_url: str


def is_tailnet_host(host: str) -> bool:
    normalized = (host or "").strip().lower().rstrip(".")
    if not normalized:
        return False
    if normalized.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return ip.version == 4 and ip in TAILSCALE_CGNAT


def rewrite_database_url_for_local_proxy(
    database_url: str,
    *,
    local_port: int = DEFAULT_LOCAL_PORT,
    require_tailnet: bool = True,
) -> ProxyRoute:
    if not database_url or not database_url.strip():
        raise ValueError("DATABASE_URL is required when TAILSCALE_DB_PROXY_ENABLED=true")
    try:
        parsed = make_url(database_url.strip())
    except Exception:
        raise ValueError("DATABASE_URL is not a valid SQLAlchemy URL") from None
    if not parsed.drivername.startswith("postgresql") or not parsed.host or not parsed.database:
        raise ValueError("DATABASE_URL must be a valid PostgreSQL URL with host and database")
    target_host = parsed.host.strip()
    target_port = int(parsed.port or 5432)
    if require_tailnet and not is_tailnet_host(target_host):
        raise ValueError(
            "TAILSCALE_DB_PROXY_ENABLED=true requires DATABASE_URL to target a Tailscale IP (100.64.0.0/10) or *.ts.net host"
        )
    if not (1024 <= local_port <= 65535):
        raise ValueError("TAILSCALE_DB_LOCAL_PORT must be between 1024 and 65535")
    rewritten = parsed.set(host="127.0.0.1", port=local_port).render_as_string(hide_password=False)
    return ProxyRoute(
        target_host=target_host,
        target_port=target_port,
        local_port=local_port,
        rewritten_database_url=rewritten,
    )


def sanitize_hostname(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (raw or "").lower()).strip("-")
    if not cleaned:
        return "work-os-cloudrun"
    return cleaned[:63].rstrip("-") or "work-os-cloudrun"


def normalize_authkey(authkey: str) -> str:
    key = authkey.strip()
    if key.startswith("tskey-client-") and "?" not in key:
        return f"{key}?ephemeral=true&preauthorized=true"
    return key


def fetch_gcp_identity_token(audience: str, *, timeout: float = 5.0) -> str:
    query = urllib.parse.urlencode({"audience": audience, "format": "full"})
    request = urllib.request.Request(
        f"{METADATA_IDENTITY_URL}?{query}",
        headers={"Metadata-Flavor": "Google"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        token = response.read().decode("utf-8").strip()
    if not token:
        raise RuntimeError("GCP metadata server returned an empty OIDC identity token")
    return token


def _write_secret_tempfile(content: str, *, prefix: str) -> Path:
    fd, path = tempfile.mkstemp(prefix=prefix, dir="/tmp")
    try:
        os.chmod(path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return Path(path)


def _encode_socks5_connect_request(target_host: str, target_port: int) -> bytes:
    try:
        ip = ipaddress.ip_address(target_host)
    except ValueError:
        encoded = target_host.encode("utf-8")
        if not encoded or len(encoded) > 255:
            raise ValueError("Invalid target host for SOCKS5 CONNECT") from None
        addr_part = b"\x03" + bytes([len(encoded)]) + encoded
    else:
        if ip.version == 4:
            addr_part = b"\x01" + ip.packed
        else:
            addr_part = b"\x04" + ip.packed
    return b"\x05\x01\x00" + addr_part + struct.pack("!H", target_port)


async def open_socks5_connection(
    socks_host: str,
    socks_port: int,
    target_host: str,
    target_port: int,
    *,
    timeout: float = CONNECT_TIMEOUT_SECONDS,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(socks_host, socks_port),
        timeout=timeout,
    )
    try:
        writer.write(b"\x05\x01\x00")
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        greeting = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
        if greeting != b"\x05\x00":
            raise OSError(f"SOCKS5 handshake rejected with response {greeting!r}")

        writer.write(_encode_socks5_connect_request(target_host, target_port))
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        header = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
        ver, rep, _rsv, atyp = header
        if ver != 5 or rep != 0:
            raise OSError(f"SOCKS5 CONNECT failed (ver={ver}, rep={rep})")
        if atyp == 1:
            await asyncio.wait_for(reader.readexactly(6), timeout=timeout)
        elif atyp == 3:
            length = (await asyncio.wait_for(reader.readexactly(1), timeout=timeout))[0]
            await asyncio.wait_for(reader.readexactly(length + 2), timeout=timeout)
        elif atyp == 4:
            await asyncio.wait_for(reader.readexactly(18), timeout=timeout)
        else:
            raise OSError(f"Unsupported SOCKS5 reply address type: {atyp}")
        return reader, writer
    except Exception:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        raise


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


async def handle_socks5_tunnel_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    socks_host: str,
    socks_port: int,
    target_host: str,
    target_port: int,
) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    try:
        upstream_reader, upstream_writer = await open_socks5_connection(
            socks_host,
            socks_port,
            target_host,
            target_port,
        )
        await asyncio.gather(
            _relay(reader, upstream_writer),
            _relay(upstream_reader, writer),
        )
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        logging.warning("Tailscale SOCKS5 database tunnel connection failed")
    finally:
        await _close(upstream_writer)
        await _close(writer)


class BackgroundSocks5Bridge:
    """Runs a loopback TCP -> SOCKS5 forwarder in a background event-loop thread."""

    def __init__(
        self,
        *,
        local_port: int,
        socks_host: str,
        socks_port: int,
        target_host: str,
        target_port: int,
    ) -> None:
        self.local_port = local_port
        self.socks_host = socks_host
        self.socks_port = socks_port
        self.target_host = target_host
        self.target_port = target_port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop_event: asyncio.Event | None = None
        self._error: BaseException | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="tailnet-db-bridge", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=10.0):
            raise RuntimeError("Timed out starting local Tailscale DB bridge")
        if self._error is not None:
            raise RuntimeError("Failed to start local Tailscale DB bridge") from self._error

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except BaseException as exc:  # pragma: no cover - captured for startup propagation
            self._error = exc
            self._ready.set()
        finally:
            loop.close()

    async def _serve(self) -> None:
        self._stop_event = asyncio.Event()
        server = await asyncio.start_server(
            lambda r, w: handle_socks5_tunnel_client(
                r,
                w,
                socks_host=self.socks_host,
                socks_port=self.socks_port,
                target_host=self.target_host,
                target_port=self.target_port,
            ),
            host="127.0.0.1",
            port=self.local_port,
            backlog=128,
            reuse_address=True,
        )
        self._ready.set()
        async with server:
            await self._stop_event.wait()

    def stop(self) -> None:
        if self._loop is not None and self._stop_event is not None:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread is not None:
            self._thread.join(timeout=5.0)


def _wait_for_tailscaled_socket(socket_path: str, proc: subprocess.Popen[bytes], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"tailscaled exited prematurely with code {proc.returncode}")
        if Path(socket_path).exists():
            return
        time.sleep(0.2)
    raise RuntimeError(f"Timed out waiting for tailscaled socket at {socket_path}")


def _bring_up_tailscale(env: dict[str, str], *, socket_path: str) -> None:
    authkey = (env.get("TS_AUTHKEY") or "").strip()
    client_id = (env.get("TS_CLIENT_ID") or "").strip()
    tags = (env.get("TS_TAGS") or "").strip()
    hostname = sanitize_hostname(
        env.get("TS_HOSTNAME")
        or f"{env.get('K_SERVICE', 'work-os')}-{env.get('K_REVISION', 'cloudrun')}"
    )

    if not authkey and not client_id:
        raise RuntimeError("TAILSCALE_DB_PROXY_ENABLED=true requires TS_CLIENT_ID or TS_AUTHKEY")

    cmd = [
        "tailscale",
        f"--socket={socket_path}",
        "up",
        f"--hostname={hostname}",
        "--accept-dns=false",
        "--accept-routes=false",
    ]

    temp_files: list[Path] = []
    try:
        if authkey:
            normalized = normalize_authkey(authkey)
            key_file = _write_secret_tempfile(normalized, prefix="ts-authkey-")
            temp_files.append(key_file)
            cmd.append(f"--auth-key=file:{key_file}")
            if normalized.startswith("tskey-client-") and not tags:
                tags = DEFAULT_TAGS
        else:
            audience = (env.get("TS_AUDIENCE") or f"api.tailscale.com/{client_id}").strip()
            id_token = fetch_gcp_identity_token(audience)
            token_file = _write_secret_tempfile(id_token, prefix="ts-idtoken-")
            temp_files.append(token_file)
            cmd.append(f"--client-id={client_id}")
            cmd.append(f"--id-token=file:{token_file}")
            if not tags:
                tags = DEFAULT_TAGS

        if tags:
            cmd.append(f"--advertise-tags={tags}")

        last_err: str | None = None
        for attempt in range(1, 4):
            completed = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if completed.returncode == 0:
                logging.info("Tailscale userspace node authenticated as %s", hostname)
                return
            last_err = (completed.stderr or completed.stdout or "").strip()
            logging.warning("tailscale up attempt %s/3 failed (rc=%s)", attempt, completed.returncode)
            if attempt < 3:
                time.sleep(attempt * 2)
        raise RuntimeError(f"tailscale up failed after 3 attempts: {last_err}")
    finally:
        for path in temp_files:
            try:
                path.unlink()
            except OSError:
                pass


def _probe_local_bridge_to_target(
    socks_host: str,
    socks_port: int,
    target_host: str,
    target_port: int,
    *,
    attempts: int = 5,
) -> None:
    async def _once() -> None:
        _, writer = await open_socks5_connection(
            socks_host,
            socks_port,
            target_host,
            target_port,
            timeout=6.0,
        )
        await _close(writer)

    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            asyncio.run(_once())
            logging.info("Verified Tailscale SOCKS5 reachability to %s:%s", target_host, target_port)
            return
        except Exception as exc:
            last_exc = exc
            logging.warning(
                "Q4 PostgreSQL tailnet probe attempt %s/%s failed: %s",
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(2)
    raise RuntimeError(
        f"Unable to reach Q4 PostgreSQL at {target_host}:{target_port} through Tailscale"
    ) from last_exc


def parse_socks5_proxy(value: str, *, default_port: int = DEFAULT_SOCKS_PORT) -> tuple[str, int]:
    """Parse an existing host:port SOCKS5 proxy address (e.g. '127.0.0.1:11055')."""
    raw = (value or "").strip()
    if raw.startswith("socks5://"):
        raw = raw[len("socks5://"):]
    if not raw:
        raise ValueError("TAILSCALE_EXISTING_SOCKS5_PROXY must not be empty")
    if ":" in raw:
        host, port_text = raw.rsplit(":", 1)
        host = host.strip().strip("[]")
        port = int(port_text.strip())
    else:
        host = raw
        port = default_port
    if not host or not (1 <= port <= 65535):
        raise ValueError(f"Invalid SOCKS5 proxy address: {value!r}")
    return host, port


def _uvicorn_command(env: dict[str, str]) -> list[str]:
    host = env.get("APP_HOST") or "0.0.0.0"
    port = env.get("PORT") or env.get("APP_PORT") or "8080"
    return ["uvicorn", "app.main:app", "--host", host, "--port", str(port)]


def _stop_process(proc: subprocess.Popen[bytes] | None, *, timeout: float = 8.0) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3.0)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    env = dict(os.environ)

    if (env.get("TAILSCALE_DB_PROXY_ENABLED") or "false").strip().lower() != "true":
        cmd = _uvicorn_command(env)
        os.execvp(cmd[0], cmd)

    local_port = int(env.get("TAILSCALE_DB_LOCAL_PORT") or DEFAULT_LOCAL_PORT)
    socks_port = int(env.get("TAILSCALE_SOCKS_PORT") or DEFAULT_SOCKS_PORT)
    socket_path = env.get("TAILSCALE_SOCKET") or DEFAULT_SOCKET_PATH
    existing_socks = (env.get("TAILSCALE_EXISTING_SOCKS5_PROXY") or "").strip()

    route = rewrite_database_url_for_local_proxy(
        env.get("DATABASE_URL", ""),
        local_port=local_port,
    )

    tailscaled: subprocess.Popen[bytes] | None = None
    if existing_socks:
        socks_host, socks_port = parse_socks5_proxy(existing_socks, default_port=socks_port)
        logging.info(
            "Configured Tailscale DB bridge 127.0.0.1:%s -> %s:%s via existing SOCKS5 proxy %s:%s",
            route.local_port,
            route.target_host,
            route.target_port,
            socks_host,
            socks_port,
        )
    else:
        socks_host = "127.0.0.1"
        logging.info(
            "Configured Cloud Run Tailscale DB bridge 127.0.0.1:%s -> %s:%s",
            route.local_port,
            route.target_host,
            route.target_port,
        )
        tailscaled = subprocess.Popen(
            [
                "tailscaled",
                "--tun=userspace-networking",
                "--statedir=mem:",
                f"--socket={socket_path}",
                f"--socks5-server=127.0.0.1:{socks_port}",
            ],
            stdout=sys.stdout,
            stderr=sys.stderr,
        )

    bridge: BackgroundSocks5Bridge | None = None
    uvicorn_proc: subprocess.Popen[bytes] | None = None
    shutting_down = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logging.info("Received signal %s; shutting down Tailscale DB bridge supervisor", signum)
        shutting_down.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        if tailscaled is not None:
            _wait_for_tailscaled_socket(socket_path, tailscaled)
            _bring_up_tailscale(env, socket_path=socket_path)
        _probe_local_bridge_to_target(socks_host, socks_port, route.target_host, route.target_port)

        bridge = BackgroundSocks5Bridge(
            local_port=route.local_port,
            socks_host=socks_host,
            socks_port=socks_port,
            target_host=route.target_host,
            target_port=route.target_port,
        )
        bridge.start()

        app_env = dict(env)
        app_env["DATABASE_URL"] = route.rewritten_database_url
        app_env["TAILSCALE_DB_TARGET_HOST"] = route.target_host
        app_env["TAILSCALE_DB_TARGET_PORT"] = str(route.target_port)
        # Never expose Tailscale auth secrets to the web app child process.
        app_env.pop("TS_AUTHKEY", None)

        uvicorn_proc = subprocess.Popen(_uvicorn_command(app_env), env=app_env)

        while not shutting_down.is_set():
            app_rc = uvicorn_proc.poll()
            if app_rc is not None:
                return app_rc
            if tailscaled is not None:
                ts_rc = tailscaled.poll()
                if ts_rc is not None:
                    logging.error("tailscaled exited unexpectedly with code %s", ts_rc)
                    return 1
            time.sleep(0.5)
        return 0
    finally:
        _stop_process(uvicorn_proc, timeout=8.0)
        if bridge is not None:
            bridge.stop()
        if tailscaled is not None:
            try:
                subprocess.run(
                    ["tailscale", f"--socket={socket_path}", "logout"],
                    capture_output=True,
                    timeout=3,
                )
            except Exception:
                pass
            _stop_process(tailscaled, timeout=5.0)


if __name__ == "__main__":
    raise SystemExit(main())
