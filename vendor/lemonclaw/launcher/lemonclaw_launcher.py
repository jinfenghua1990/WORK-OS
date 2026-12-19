#!/usr/bin/env python3
"""Python-only launcher for the standard LemonClaw SkillHub skill."""

from __future__ import print_function

import errno
import hashlib
import json
import os
import platform
import posixpath
import random
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import cmp_to_key
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


LAUNCHER_VERSION = "1.0.1"
# Materialized from the selected config/environments profile at build time.
SKILL_DOWNLOAD_URL = "https://download.ningmengyun.com/Skills/lemonclaw.zip"
SKILL_MANIFEST_URL = "https://download.ningmengyun.com/Skills/skill-manifest.json"
LAUNCHER_SOURCE = "lemonclaw-standard-launcher"
DEFAULT_REMOTE_MANIFEST_URL = (
    "https://download.ningmengyun.com/Skills/lemonclaw/runtime-manifest.json"
)
TRUSTED_RUNTIME_HOSTS = frozenset(("download.ningmengyun.com",))
ENVIRONMENT_CHANNELS = {"production": "stable", "test": "test"}
CHANNEL_ENVIRONMENTS = {channel: environment for environment, channel in ENVIRONMENT_CHANNELS.items()}
SUPPORTED_TARGETS = {
    ("win32", "x64"): "win32-x64",
    ("win32", "arm64"): "win32-arm64",
    ("darwin", "x64"): "darwin-x64",
    ("darwin", "arm64"): "darwin-arm64",
    ("linux", "x64"): "linux-x64",
    ("linux", "arm64"): "linux-arm64",
}

MANIFEST_TIMEOUT_SECONDS = 5
SKILL_CHECK_TIMEOUT_SECONDS = 10
SOCKET_TIMEOUT_SECONDS = 30
OPERATION_TIMEOUT_SECONDS = 4 * 60
SMOKE_TEST_TIMEOUT_SECONDS = 30
UPDATE_INTERVAL_SECONDS = 60 * 60
UPDATE_RETRY_SECONDS = 5 * 60
UPDATE_JITTER_SECONDS = 5 * 60
LOCK_STALE_SECONDS = 10 * 60
LOCK_WAIT_SECONDS = 2 * 60
STALE_TEMP_SECONDS = 24 * 60 * 60
RUNTIME_RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ARCHIVE_ENTRIES = 50_000
MAX_UNPACKED_BYTES = 512 * 1024 * 1024
ARCHIVE_ROOT = "lemonclaw-runtime"


class LauncherError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def utc_now():
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def public_error(error):
    return {
        "ok": False,
        "source": LAUNCHER_SOURCE,
        "error": getattr(error, "code", "launcher_error"),
        "message": str(error)[:500],
    }


def _jsonable(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def write_json_line(payload):
    # ASCII JSON remains valid UTF-8 and works with legacy Windows pipe encodings.
    sys.stdout.write(json.dumps(_jsonable(payload), ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _duration_from_env(name, fallback, allow_zero=False, env=None):
    source = os.environ if env is None else env
    raw = str(source.get(name, "")).strip()
    if not raw:
        return fallback
    try:
        value = float(raw)
    except ValueError:
        return fallback
    if value < 0 or (value == 0 and not allow_zero):
        return fallback
    return value


def deadline_after(seconds=OPERATION_TIMEOUT_SECONDS):
    return time.monotonic() + float(seconds)


def remaining_seconds(deadline, cap=None, code="runtime_update_timeout"):
    if deadline is None:
        value = cap if cap is not None else OPERATION_TIMEOUT_SECONDS
    else:
        value = max(0.0, deadline - time.monotonic())
        if cap is not None:
            value = min(value, cap)
    if value <= 0:
        raise LauncherError(code, "LemonClaw runtime operation exceeded its time budget.")
    return value


def next_check_at(env=None, retry=False):
    source = os.environ if env is None else env
    base = _duration_from_env(
        "LEMONCLAW_UPDATE_RETRY_SECONDS" if retry else "LEMONCLAW_UPDATE_INTERVAL_SECONDS",
        UPDATE_RETRY_SECONDS if retry else UPDATE_INTERVAL_SECONDS,
        env=source,
    )
    jitter_cap = 0
    if not retry:
        jitter_cap = _duration_from_env(
            "LEMONCLAW_UPDATE_JITTER_SECONDS",
            UPDATE_JITTER_SECONDS,
            allow_zero=True,
            env=source,
        )
    jitter = random.uniform(0, jitter_cap) if jitter_cap > 0 else 0
    target = datetime.now(timezone.utc) + timedelta(seconds=base + jitter)
    return target.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def launcher_home(env=None):
    source = os.environ if env is None else env
    override = str(source.get("LEMONCLAW_CLI_HOME", "")).strip()
    return Path(override).expanduser().resolve() if override else (Path.home() / ".lemonclaw-cli").resolve()


def runtime_paths(home, runtime_version, target):
    home = Path(home).resolve()
    runtime = home / "runtimes" / runtime_version / target
    return {
        "home": home,
        "downloads": home / "downloads",
        "runtimes": home / "runtimes",
        "runtime": runtime,
        "lock": home / "install.lock",
        "current": home / "current.json",
        "previous": home / "current.prev.json",
        "updateState": home / "update-state.json",
    }


def target_key(system=None, machine=None):
    system_value = (system or platform.system()).lower()
    platform_name = {"windows": "win32", "darwin": "darwin", "linux": "linux"}.get(system_value, system_value)
    machine_value = (machine or platform.machine()).lower()
    architecture = {
        "amd64": "x64",
        "x86_64": "x64",
        "x64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }.get(machine_value, machine_value)
    target = SUPPORTED_TARGETS.get((platform_name, architecture))
    if not target:
        supported = ", ".join(SUPPORTED_TARGETS.values())
        raise LauncherError(
            "unsupported_platform",
            "LemonClaw CLI {} does not support {}-{}. Supported targets: {}.".format(
                LAUNCHER_VERSION, platform_name, architecture, supported
            ),
        )
    return target


def safe_relative_path(value, field):
    text = str(value or "").replace("\\", "/")
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise LauncherError("invalid_runtime_manifest", "{} must be a relative path.".format(field))
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise LauncherError("invalid_runtime_manifest", "{} contains an unsafe path.".format(field))
    return text


def is_semver(value):
    return re.fullmatch(r"\d+\.\d+\.\d+", str(value or "")) is not None


def is_date_batch(value):
    return re.fullmatch(r"\d{8}\.\d+", str(value or "")) is not None


def validate_runtime_version(value):
    text = str(value or "").strip()
    if not is_semver(text) and not is_date_batch(text):
        raise LauncherError(
            "invalid_runtime_manifest", "runtimeVersion must be semver or YYYYMMDD.N text."
        )
    return text


def _compare_parts(left, right):
    size = max(len(left), len(right))
    for index in range(size):
        a = int(left[index]) if index < len(left) else 0
        b = int(right[index]) if index < len(right) else 0
        if a > b:
            return 1
        if a < b:
            return -1
    return 0


def compare_semver(left, right):
    if not is_semver(left) or not is_semver(right):
        raise LauncherError("invalid_version_compare", "Both versions must be semantic versions.")
    return _compare_parts(str(left).split("."), str(right).split("."))


def compare_runtime_versions(left, right):
    a = validate_runtime_version(left)
    b = validate_runtime_version(right)
    if is_date_batch(a) and is_date_batch(b):
        return _compare_parts(a.split("."), b.split("."))
    if is_semver(a) and is_semver(b):
        return compare_semver(a, b)
    return 1 if is_date_batch(a) else -1


def _validate_https_url(value, code, trusted_hosts=None):
    allowed = TRUSTED_RUNTIME_HOSTS if trusted_hosts is None else frozenset(trusted_hosts)
    parsed = urlparse(str(value or ""))
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in allowed or parsed.username or parsed.password:
        raise LauncherError(code, "HTTPS URL host is not allowed: {}".format(host or "<missing>"))
    return parsed.geturl()


def distribution_channel_for_manifest_url(url):
    path = urlparse(str(url or "")).path.rstrip("/")
    match = re.fullmatch(r"/Skills/lemonclaw(test)?/runtime-manifest\.json", path)
    return ("test" if match.group(1) else "stable") if match else None


def validate_manifest(payload, trusted_hosts=None):
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise LauncherError("invalid_runtime_manifest", "Runtime manifest version must be 1.")
    allowed = TRUSTED_RUNTIME_HOSTS if trusted_hosts is None else frozenset(trusted_hosts)
    runtime_version = validate_runtime_version(payload.get("runtimeVersion"))
    channel = str(payload.get("channel", "stable")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", channel):
        raise LauncherError("invalid_runtime_manifest", "channel is invalid.")
    minimum = str(payload.get("minLauncherVersion", "0.0.0")).strip()
    if not is_semver(minimum):
        raise LauncherError("invalid_runtime_manifest", "minLauncherVersion must be semantic version text.")
    if compare_semver(LAUNCHER_VERSION, minimum) < 0:
        raise LauncherError(
            "launcher_too_old",
            "LemonClaw launcher {} is older than required {}.".format(LAUNCHER_VERSION, minimum),
        )
    max_bytes = payload.get("maxBytes")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0 or max_bytes > 209715200:
        raise LauncherError(
            "invalid_runtime_manifest", "maxBytes must be between 1 and 209715200."
        )
    runtimes = payload.get("runtimes")
    if not isinstance(runtimes, dict):
        raise LauncherError("invalid_runtime_manifest", "runtimes must be an object.")
    normalized = {
        "version": 1,
        "channel": channel,
        "runtimeVersion": runtime_version,
        "minLauncherVersion": minimum,
        "publishedAt": None if payload.get("publishedAt") is None else str(payload.get("publishedAt")).strip(),
        "maxBytes": max_bytes,
        "allowedHosts": sorted(allowed),
        "runtimes": {},
    }
    for target, value in runtimes.items():
        if not isinstance(value, dict):
            raise LauncherError("invalid_runtime_manifest", "Runtime entry {} is invalid.".format(target))
        url = _validate_https_url(value.get("url"), "invalid_runtime_manifest", allowed)
        sha256 = str(value.get("sha256", "")).lower()
        if not re.fullmatch(r"[a-f0-9]{64}", sha256):
            raise LauncherError(
                "invalid_runtime_manifest", "Runtime SHA256 for {} is invalid.".format(target)
            )
        byte_count = value.get("bytes")
        if (
            isinstance(byte_count, bool)
            or not isinstance(byte_count, int)
            or byte_count <= 0
            or byte_count > max_bytes
        ):
            raise LauncherError(
                "invalid_runtime_manifest", "Runtime size for {} is invalid.".format(target)
            )
        if value.get("archiveType") != "tar.gz":
            raise LauncherError(
                "invalid_runtime_manifest",
                "Runtime archive type for {} must be tar.gz.".format(target),
            )
        normalized["runtimes"][target] = {
            "url": url,
            "sha256": sha256,
            "bytes": byte_count,
            "archiveType": "tar.gz",
            "pythonPath": safe_relative_path(value.get("pythonPath"), "{}.pythonPath".format(target)),
        }
    return normalized


def load_manifest(file_path=None):
    bundled = file_path is None
    path = Path(file_path) if file_path else Path(__file__).with_name("runtime-manifest.json")
    try:
        with path.open("r", encoding="utf-8") as stream:
            payload = json.load(stream)
    except Exception as error:
        raise LauncherError("invalid_runtime_manifest", "Cannot read runtime manifest: {}".format(error))
    manifest = validate_manifest(payload)
    expected_channel = (
        distribution_channel_for_manifest_url(DEFAULT_REMOTE_MANIFEST_URL) if bundled else None
    )
    if expected_channel and manifest["channel"] != expected_channel:
        raise LauncherError(
            "runtime_channel_mismatch",
            "Bundled runtime channel {} does not match launcher channel {}.".format(
                manifest["channel"], expected_channel
            ),
        )
    return manifest


class _SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, trusted_hosts):
        super().__init__()
        self.trusted_hosts = frozenset(trusted_hosts)

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        absolute = urljoin(request.full_url, new_url)
        _validate_https_url(absolute, "runtime_download_rejected", self.trusted_hosts)
        return super().redirect_request(request, file_pointer, code, message, headers, absolute)


def _open_https(url, trusted_hosts, timeout, error_code):
    _validate_https_url(url, error_code, trusted_hosts)
    opener = build_opener(_SafeRedirectHandler(trusted_hosts))
    request = Request(url, headers={"User-Agent": "{}/{}".format(LAUNCHER_SOURCE, LAUNCHER_VERSION)})
    try:
        response = opener.open(request, timeout=max(0.1, timeout))
    except HTTPError as error:
        raise LauncherError(error_code, "Remote request returned HTTP {}.".format(error.code))
    except (URLError, TimeoutError, OSError) as error:
        raise LauncherError(error_code, "Remote request failed: {}".format(error))
    _validate_https_url(response.geturl(), error_code, trusted_hosts)
    return response


def fetch_remote_manifest(env=None, deadline=None):
    source = os.environ if env is None else env
    url = str(source.get("LEMONCLAW_RUNTIME_MANIFEST_URL", "")).strip() or DEFAULT_REMOTE_MANIFEST_URL
    request_deadline = deadline_after(MANIFEST_TIMEOUT_SECONDS)
    if deadline is not None:
        request_deadline = min(request_deadline, deadline)
    timeout = remaining_seconds(request_deadline, MANIFEST_TIMEOUT_SECONDS, "remote_manifest_timeout")
    try:
        with _open_https(url, TRUSTED_RUNTIME_HOSTS, timeout, "remote_manifest_failed") as response:
            data = response.read(MAX_MANIFEST_BYTES + 1)
    except LauncherError:
        raise
    except Exception as error:
        raise LauncherError("remote_manifest_failed", str(error))
    if len(data) > MAX_MANIFEST_BYTES:
        raise LauncherError("remote_manifest_too_large", "Remote manifest exceeded the allowed size.")
    try:
        payload = json.loads(data.decode("utf-8"))
    except Exception as error:
        raise LauncherError("remote_manifest_invalid_json", str(error))
    return validate_manifest(payload)


def runtime_entry(manifest, target):
    entry = manifest.get("runtimes", {}).get(target)
    if not entry:
        raise LauncherError(
            "runtime_not_published", "No published LemonClaw runtime is available for {}.".format(target)
        )
    return entry


def sha256_file(file_path, deadline=None):
    digest = hashlib.sha256()
    with Path(file_path).open("rb") as stream:
        while True:
            remaining_seconds(deadline, OPERATION_TIMEOUT_SECONDS)
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(file_path, entry, deadline=None):
    path = Path(file_path)
    actual_size = path.stat().st_size
    if actual_size != entry["bytes"]:
        raise LauncherError(
            "runtime_size_mismatch",
            "Runtime archive size mismatch: expected {}, got {}.".format(entry["bytes"], actual_size),
        )
    digest = sha256_file(path, deadline)
    if digest != entry["sha256"]:
        raise LauncherError("runtime_hash_mismatch", "Runtime archive SHA256 verification failed.")
    return digest


def download_archive(entry, destination, manifest, deadline=None):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(
        destination.name + ".partial-{}-{}".format(os.getpid(), int(time.time() * 1000))
    )
    timeout = remaining_seconds(deadline, SOCKET_TIMEOUT_SECONDS, "runtime_download_timeout")
    received = 0
    try:
        with _open_https(
            entry["url"], manifest["allowedHosts"], timeout, "runtime_download_failed"
        ) as response:
            declared_text = response.headers.get("Content-Length")
            if declared_text:
                try:
                    declared = int(declared_text)
                except ValueError:
                    declared = -1
                if declared != entry["bytes"] or declared > manifest["maxBytes"]:
                    raise LauncherError(
                        "runtime_size_mismatch", "Runtime Content-Length does not match the manifest."
                    )
            with partial.open("xb") as output:
                while True:
                    remaining_seconds(deadline, SOCKET_TIMEOUT_SECONDS, "runtime_download_timeout")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > entry["bytes"] or received > manifest["maxBytes"]:
                        raise LauncherError(
                            "runtime_size_mismatch", "Runtime download exceeded the allowed size."
                        )
                    output.write(chunk)
        verify_archive(partial, entry, deadline)
        os.replace(str(partial), str(destination))
        return destination
    finally:
        try:
            partial.unlink()
        except FileNotFoundError:
            pass


def validate_archive_path(value):
    text = str(value or "").replace("\\", "/")
    if not text or "\0" in text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise LauncherError("unsafe_runtime_archive", "Unsafe archive path: {}".format(text))
    normalized = posixpath.normpath(text)
    if normalized == ".." or normalized.startswith("../"):
        raise LauncherError(
            "unsafe_runtime_archive", "Archive path escapes the destination: {}".format(text)
        )
    if normalized != ARCHIVE_ROOT and not normalized.startswith(ARCHIVE_ROOT + "/"):
        raise LauncherError(
            "unsafe_runtime_archive",
            "Archive entry is outside {}: {}".format(ARCHIVE_ROOT, text),
        )
    return normalized


def _safe_destination(root, archive_path):
    normalized = validate_archive_path(archive_path)
    relative = normalized[len(ARCHIVE_ROOT) :].lstrip("/")
    destination = root.joinpath(*relative.split("/")) if relative else root
    root_text = os.path.normcase(str(root.resolve()))
    destination_text = os.path.normcase(str(destination.resolve(strict=False)))
    if os.path.commonpath((root_text, destination_text)) != root_text:
        raise LauncherError("unsafe_runtime_archive", "Archive path escapes the destination.")
    return destination


def inspect_archive(archive, deadline=None):
    remaining_seconds(deadline, OPERATION_TIMEOUT_SECONDS)
    entries = 0
    unpacked = 0
    seen = set()
    try:
        with tarfile.open(str(archive), "r:gz", errorlevel=2) as bundle:
            members = bundle.getmembers()
    except (tarfile.TarError, OSError) as error:
        raise LauncherError("unsafe_runtime_archive", "Cannot inspect runtime archive: {}".format(error))
    for member in members:
        normalized = validate_archive_path(member.name)
        if normalized in seen and normalized != ARCHIVE_ROOT:
            raise LauncherError("unsafe_runtime_archive", "Runtime archive contains duplicate paths.")
        seen.add(normalized)
        if not (member.isdir() or member.isreg() or member.issym() or member.islnk()):
            raise LauncherError(
                "unsafe_runtime_archive", "Unsupported archive entry type: {}".format(member.type)
            )
        if member.size < 0:
            raise LauncherError("unsafe_runtime_archive", "Runtime archive contains a negative size.")
        if member.issym():
            link = str(member.linkname or "").replace("\\", "/")
            if not link or link.startswith("/") or re.match(r"^[A-Za-z]:", link):
                raise LauncherError("unsafe_runtime_archive", "Unsafe symbolic link target: {}".format(link))
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(normalized), link))
            validate_archive_path(resolved)
        elif member.islnk():
            validate_archive_path(member.linkname)
        entries += 1
        if member.isreg():
            unpacked += member.size
        if entries > MAX_ARCHIVE_ENTRIES or unpacked > MAX_UNPACKED_BYTES:
            raise LauncherError(
                "unsafe_runtime_archive", "Runtime archive exceeds extraction limits."
            )
    return members, {"entries": entries, "unpackedBytes": unpacked}


def _ensure_no_symlink_parents(root, destination):
    current = destination.parent
    root = root.resolve()
    while current != root and current != current.parent:
        if current.is_symlink():
            raise LauncherError("unsafe_runtime_archive", "Archive extraction crossed a symbolic link.")
        current = current.parent


def extract_archive(archive, destination, deadline=None):
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    members, _ = inspect_archive(archive, deadline)
    with tarfile.open(str(archive), "r:gz", errorlevel=2) as bundle:
        directories = [member for member in members if member.isdir()]
        files = [member for member in members if member.isreg()]
        links = [member for member in members if member.issym() or member.islnk()]
        for member in sorted(directories, key=lambda item: item.name.count("/")):
            target = _safe_destination(destination, member.name)
            target.mkdir(parents=True, exist_ok=True)
        for member in files:
            remaining_seconds(deadline, OPERATION_TIMEOUT_SECONDS)
            target = _safe_destination(destination, member.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            _ensure_no_symlink_parents(destination, target)
            if target.exists() or target.is_symlink():
                raise LauncherError("unsafe_runtime_archive", "Archive attempted to overwrite a path.")
            source = bundle.extractfile(member)
            if source is None:
                raise LauncherError("unsafe_runtime_archive", "Archive file content is missing.")
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            if os.name != "nt":
                target.chmod(member.mode & 0o777)
        for member in links:
            remaining_seconds(deadline, OPERATION_TIMEOUT_SECONDS)
            target = _safe_destination(destination, member.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            _ensure_no_symlink_parents(destination, target)
            if target.exists() or target.is_symlink():
                raise LauncherError("unsafe_runtime_archive", "Archive attempted to overwrite a link.")
            if member.issym():
                os.symlink(member.linkname, str(target))
            else:
                source = _safe_destination(destination, member.linkname)
                if not source.is_file() or source.is_symlink():
                    raise LauncherError("unsafe_runtime_archive", "Archive hard-link target is invalid.")
                os.link(str(source), str(target))
        if os.name != "nt":
            for member in sorted(directories, key=lambda item: item.name.count("/"), reverse=True):
                _safe_destination(destination, member.name).chmod(member.mode & 0o777)


def read_json(path):
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _remove_path(path):
    path = Path(path)
    for attempt in range(8):
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.exists():
                shutil.rmtree(str(path))
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == 7:
                raise
            time.sleep(min(0.05 * (attempt + 1), 0.25))


def _replace_path(source, destination):
    for attempt in range(10):
        try:
            os.replace(str(source), str(destination))
            return
        except OSError:
            if attempt == 9:
                raise
            time.sleep(min(0.05 * (attempt + 1), 0.25))


def write_json_atomic(path, payload, previous_file=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-{}-{}".format(os.getpid(), int(time.time() * 1000)))
    with temporary.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(_jsonable(payload), stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        if previous_file and path.exists():
            previous = read_json(path)
            if previous:
                write_json_atomic(previous_file, previous)
        _replace_path(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _process_is_alive(pid):
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    try:
        os.kill(value, 0)
        return True
    except OSError as error:
        return error.errno != errno.ESRCH


class _InstallLock:
    def __init__(self, path, token):
        self.path = Path(path)
        self.token = token

    def release(self):
        owner = read_json(self.path)
        if owner and owner.get("token") == self.token:
            _remove_path(self.path)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()


def acquire_lock(path, wait_seconds=LOCK_WAIT_SECONDS, deadline=None, optional=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    token = str(uuid.uuid4())
    wait_deadline = time.monotonic() + max(0, float(wait_seconds))
    while True:
        try:
            descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                payload = json.dumps({"pid": os.getpid(), "token": token, "createdAt": utc_now()})
                os.write(descriptor, payload.encode("utf-8"))
            finally:
                os.close(descriptor)
            return _InstallLock(path, token)
        except FileExistsError:
            owner = read_json(path)
            if owner and owner.get("token") and not _process_is_alive(owner.get("pid")):
                current = read_json(path)
                if current and current.get("token") == owner.get("token"):
                    _remove_path(path)
                continue
            try:
                stale = time.time() - path.stat().st_mtime > LOCK_STALE_SECONDS
            except FileNotFoundError:
                continue
            if stale:
                _remove_path(path)
                continue
            deadline_expired = deadline is not None and time.monotonic() >= deadline
            if optional or wait_seconds <= 0 or time.monotonic() >= wait_deadline or deadline_expired:
                if optional:
                    return None
                raise LauncherError(
                    "runtime_install_locked",
                    "Timed out waiting for another LemonClaw runtime installation.",
                )
            time.sleep(0.25)


def read_runtime_metadata(runtime_directory):
    metadata = read_json(Path(runtime_directory) / "runtime.json")
    if not metadata or metadata.get("schemaVersion") != 1:
        raise LauncherError("runtime_invalid", "Installed runtime metadata version is invalid.")
    return metadata


def runtime_deployment_identity(metadata):
    environment = str(metadata.get("environment") or "").strip()
    channel = str(metadata.get("channel") or "").strip()
    # Archives published before environment-aware builds were production
    # archives. Test launchers still require explicit test metadata.
    if not environment and not channel:
        environment = "production"
        channel = ENVIRONMENT_CHANNELS[environment]
    elif environment and not channel:
        channel = ENVIRONMENT_CHANNELS.get(environment, "")
    elif channel and not environment:
        environment = CHANNEL_ENVIRONMENTS.get(channel, "")
    if not environment or not channel or ENVIRONMENT_CHANNELS.get(environment) != channel:
        raise LauncherError("runtime_invalid", "Installed runtime environment metadata is invalid.")
    return {"environment": environment, "channel": channel}


def manifest_deployment_identity(manifest):
    channel = str(manifest.get("channel", "stable")).strip()
    environment = CHANNEL_ENVIRONMENTS.get(channel)
    if not environment:
        raise LauncherError(
            "invalid_runtime_manifest",
            "Unsupported runtime channel: {}.".format(channel or "<empty>"),
        )
    return {"environment": environment, "channel": channel}


def resolve_runtime_python(runtime_directory, metadata):
    runtime_directory = Path(runtime_directory).resolve()
    relative = safe_relative_path(metadata.get("pythonPath"), "runtime.pythonPath")
    python_path = runtime_directory.joinpath(*relative.split("/")).resolve(strict=False)
    root_text = os.path.normcase(str(runtime_directory))
    python_text = os.path.normcase(str(python_path))
    if os.path.commonpath((root_text, python_text)) != root_text or not python_path.is_file():
        raise LauncherError("runtime_invalid", "Installed runtime Python executable is missing.")
    return python_path


def inspect_runtime(runtime_directory, expected=None):
    metadata = read_runtime_metadata(runtime_directory)
    deployment = runtime_deployment_identity(metadata)
    if expected and (
        metadata.get("runtimeVersion") != expected.get("runtimeVersion")
        or metadata.get("target") != expected.get("target")
    ):
        raise LauncherError(
            "runtime_invalid", "Installed runtime identity does not match the launcher manifest."
        )
    if expected and (
        (expected.get("environment") and deployment["environment"] != expected.get("environment"))
        or (expected.get("channel") and deployment["channel"] != expected.get("channel"))
    ):
        raise LauncherError(
            "runtime_environment_mismatch",
            "Installed runtime environment {}/{} does not match {}/{}.".format(
                deployment["environment"],
                deployment["channel"],
                expected.get("environment") or "expected",
                expected.get("channel") or "channel",
            ),
        )
    return {
        "environment": deployment["environment"],
        "channel": deployment["channel"],
        "metadata": metadata,
        "python": resolve_runtime_python(runtime_directory, metadata),
    }


def runtime_environment(runtime_directory, base=None):
    runtime_directory = Path(runtime_directory).resolve()
    app = runtime_directory / "app"
    env = dict(os.environ if base is None else base)
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(app),
            "SSL_CERT_FILE": str(app / "certifi" / "cacert.pem"),
            "LEMONCLAW_RUNTIME_ROOT": str(runtime_directory),
        }
    )
    return env


def smoke_test_runtime(runtime_directory, expected, deadline=None):
    inspected = inspect_runtime(runtime_directory, expected)
    timeout = remaining_seconds(deadline, SMOKE_TEST_TIMEOUT_SECONDS, "runtime_health_check_timeout")
    command = [
        str(inspected["python"]),
        "-c",
        "import certifi,json,openpyxl,ssl,lemonclaw_cli; print(json.dumps({'ok':True,'cli':lemonclaw_cli.__version__}))",
    ]
    try:
        result = subprocess.run(
            command,
            cwd=str(Path(runtime_directory)),
            env=runtime_environment(runtime_directory),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            universal_newlines=True,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LauncherError("runtime_health_check_failed", str(error)[:500])
    if result.returncode != 0:
        raise LauncherError(
            "runtime_health_check_failed", (result.stderr or "runtime health check failed").strip()[:500]
        )
    try:
        payload = json.loads(result.stdout.strip())
    except ValueError:
        payload = None
    if not isinstance(payload, dict) or payload.get("ok") is not True or not isinstance(payload.get("cli"), str):
        raise LauncherError(
            "runtime_health_check_failed", "Runtime health check returned unexpected output."
        )
    return inspected


def current_payload(manifest, target, paths, entry, manifest_source):
    deployment = manifest_deployment_identity(manifest)
    return {
        "schemaVersion": 1,
        "environment": deployment["environment"],
        "channel": deployment["channel"],
        "runtimeVersion": manifest["runtimeVersion"],
        "target": target,
        "runtimeDirectory": str(paths["runtime"]),
        "manifestSource": manifest_source or "bundled",
        "runtimeArchiveSha256": entry.get("sha256") if entry else None,
        "minLauncherVersion": manifest["minLauncherVersion"],
        "verifiedLauncherVersion": LAUNCHER_VERSION,
        "installedAt": utc_now(),
    }


def resolve_current_runtime(home=None, target=None, strict=True, env=None, manifest=None):
    home = launcher_home(env) if home is None else Path(home).resolve()
    target = target or target_key()
    manifest = manifest or load_manifest()
    deployment = manifest_deployment_identity(manifest)
    last_error = None
    for index, pointer in enumerate((home / "current.json", home / "current.prev.json")):
        current = read_json(pointer)
        if not current or current.get("schemaVersion") != 1 or current.get("target") != target:
            continue
        try:
            version = validate_runtime_version(current.get("runtimeVersion"))
            paths = runtime_paths(home, version, target)
            inspected = inspect_runtime(
                paths["runtime"],
                {
                    "environment": deployment["environment"],
                    "channel": deployment["channel"],
                    "runtimeVersion": version,
                    "target": target,
                },
            )
            return {
                "environment": inspected["environment"],
                "channel": inspected["channel"],
                "current": current,
                "target": target,
                "paths": paths,
                "runtimeVersion": version,
                "recoveredFromPrevious": index == 1,
            }
        except LauncherError as error:
            last_error = error
    if not strict:
        return None
    if last_error:
        raise last_error
    raise LauncherError("runtime_not_installed", "LemonClaw runtime is not installed.")


def _public_update_error(error):
    return {"code": getattr(error, "code", "runtime_update_failed"), "message": str(error)[:300]}


def _write_update_state(home, patch):
    path = Path(home) / "update-state.json"
    state = read_json(path) or {}
    state.update({"schemaVersion": 1})
    state.update(patch)
    state["updatedAt"] = utc_now()
    write_json_atomic(path, state)


def _record_update_success(home, env, patch=None):
    state = {"lastCheckedAt": utc_now(), "nextCheckAt": next_check_at(env), "lastError": None}
    state.update(patch or {})
    try:
        _write_update_state(home, state)
    except OSError:
        pass


def _record_update_failure(home, env, error, patch=None):
    state = {
        "lastCheckedAt": utc_now(),
        "nextCheckAt": next_check_at(env, retry=True),
        "lastError": _public_update_error(error),
    }
    state.update(patch or {})
    try:
        _write_update_state(home, state)
    except OSError:
        pass


def _record_remote_failure(home, env, error):
    stable_codes = {
        "invalid_remote_manifest_url",
        "invalid_runtime_manifest",
        "launcher_too_old",
        "runtime_channel_mismatch",
        "runtime_not_published",
        "same_runtime_version_hash_changed",
    }
    if getattr(error, "code", None) in stable_codes:
        _record_update_success(home, env, {"lastError": _public_update_error(error)})
    else:
        _record_update_failure(home, env, error)


def _install_verified_archive(archive, entry, manifest, paths, target, manifest_source, deadline):
    verify_archive(archive, entry, deadline)
    parent = paths["runtime"].parent
    staging = parent / ".staging-{}-{}-{}".format(target, os.getpid(), int(time.time() * 1000))
    backup = paths["runtime"].with_name(
        paths["runtime"].name + ".backup-{}-{}".format(os.getpid(), int(time.time() * 1000))
    )
    staging.mkdir(parents=True, exist_ok=False)
    try:
        extract_archive(archive, staging, deadline)
        deployment = manifest_deployment_identity(manifest)
        smoke_test_runtime(
            staging,
            {
                "environment": deployment["environment"],
                "channel": deployment["channel"],
                "runtimeVersion": manifest["runtimeVersion"],
                "target": target,
            },
            deadline,
        )
        parent.mkdir(parents=True, exist_ok=True)
        if paths["runtime"].exists():
            _replace_path(paths["runtime"], backup)
        try:
            _replace_path(staging, paths["runtime"])
        except Exception:
            if backup.exists() and not paths["runtime"].exists():
                _replace_path(backup, paths["runtime"])
            raise
        _remove_path(backup)
        write_json_atomic(
            paths["current"],
            current_payload(manifest, target, paths, entry, manifest_source),
            previous_file=paths["previous"],
        )
        return paths["runtime"]
    finally:
        _remove_path(staging)
        if backup.exists() and paths["runtime"].exists():
            _remove_path(backup)


def ensure_runtime(
    manifest,
    target,
    home,
    entry=None,
    force=False,
    manifest_source="bundled",
    deadline=None,
    lock_held=False,
):
    entry = entry or runtime_entry(manifest, target)
    paths = runtime_paths(home, manifest["runtimeVersion"], target)
    deadline = deadline or deadline_after()
    lock = None if lock_held else acquire_lock(paths["lock"], deadline=deadline)
    try:
        if not force and paths["runtime"].exists():
            try:
                deployment = manifest_deployment_identity(manifest)
                smoke_test_runtime(
                    paths["runtime"],
                    {
                        "environment": deployment["environment"],
                        "channel": deployment["channel"],
                        "runtimeVersion": manifest["runtimeVersion"],
                        "target": target,
                    },
                    deadline,
                )
                write_json_atomic(
                    paths["current"],
                    current_payload(manifest, target, paths, entry, manifest_source),
                    previous_file=paths["previous"],
                )
                return {
                    "installed": False,
                    "target": target,
                    "runtimeVersion": manifest["runtimeVersion"],
                    "runtimeDirectory": str(paths["runtime"]),
                }
            except LauncherError as error:
                if error.code != "runtime_environment_mismatch":
                    raise
        paths["downloads"].mkdir(parents=True, exist_ok=True)
        archive = paths["downloads"] / "lemonclaw-runtime-{}-{}.tar.gz".format(
            manifest["runtimeVersion"], target
        )
        if archive.exists():
            try:
                verify_archive(archive, entry, deadline)
            except LauncherError:
                _remove_path(archive)
        if not archive.exists():
            download_archive(entry, archive, manifest, deadline)
        runtime_directory = _install_verified_archive(
            archive, entry, manifest, paths, target, manifest_source, deadline
        )
        try:
            _remove_path(archive)
        except OSError:
            pass
        return {
            "installed": True,
            "target": target,
            "runtimeVersion": manifest["runtimeVersion"],
            "runtimeDirectory": str(runtime_directory),
        }
    except LauncherError:
        raise
    except Exception as error:
        raise LauncherError("runtime_install_failed", str(error)[:500])
    finally:
        if lock:
            lock.release()


def select_candidate_manifest(bundled, remote, target):
    bundled_entry = runtime_entry(bundled, target)
    if remote is None:
        return {"manifest": bundled, "entry": bundled_entry, "source": "bundled"}
    if remote["channel"] != bundled["channel"]:
        raise LauncherError(
            "runtime_channel_mismatch",
            "Remote runtime channel {} does not match launcher channel {}.".format(
                remote["channel"], bundled["channel"]
            ),
        )
    remote_entry = runtime_entry(remote, target)
    comparison = compare_runtime_versions(remote["runtimeVersion"], bundled["runtimeVersion"])
    if comparison < 0:
        return {"manifest": bundled, "entry": bundled_entry, "source": "bundled"}
    if comparison == 0 and remote_entry["sha256"] != bundled_entry["sha256"]:
        raise LauncherError(
            "same_runtime_version_hash_changed",
            "Remote runtime uses the bundled version with a different archive hash.",
        )
    return {"manifest": remote, "entry": remote_entry, "source": "remote"}


def _same_version_hash_changed(current, entry):
    current_hash = (current or {}).get("runtimeArchiveSha256")
    return bool(current_hash and entry.get("sha256") and current_hash != entry["sha256"])


def _should_check_remote(home, env, force=False):
    if force:
        return True
    state = read_json(Path(home) / "update-state.json") or {}
    next_text = state.get("nextCheckAt")
    if next_text:
        try:
            target = datetime.fromisoformat(str(next_text).replace("Z", "+00:00"))
            return datetime.now(timezone.utc) >= target
        except ValueError:
            return True
    last_text = state.get("lastCheckedAt")
    if not last_text:
        return True
    try:
        last = datetime.fromisoformat(str(last_text).replace("Z", "+00:00"))
    except ValueError:
        return True
    interval = _duration_from_env(
        "LEMONCLAW_UPDATE_INTERVAL_SECONDS", UPDATE_INTERVAL_SECONDS, env=env
    )
    return (datetime.now(timezone.utc) - last).total_seconds() >= interval


def _current_at_least(current, manifest):
    return bool(
        current
        and compare_runtime_versions(current["runtimeVersion"], manifest["runtimeVersion"]) >= 0
    )


def bootstrap_runtime(env=None, home=None, target=None, force=False, deadline=None):
    env = dict(os.environ if env is None else env)
    home = launcher_home(env) if home is None else Path(home).resolve()
    target = target or target_key()
    deadline = deadline or deadline_after()
    bundled = load_manifest()
    paths = runtime_paths(home, bundled["runtimeVersion"], target)
    lock = acquire_lock(paths["lock"], wait_seconds=remaining_seconds(deadline), deadline=deadline)
    try:
        current = resolve_current_runtime(home, target, strict=False, manifest=bundled)
        remote = None
        remote_error = None
        if env.get("LEMONCLAW_NO_AUTO_UPDATE") != "1":
            try:
                remote = fetch_remote_manifest(env, deadline)
                runtime_entry(remote, target)
            except LauncherError as error:
                remote_error = error
        try:
            candidate = select_candidate_manifest(bundled, remote, target)
        except LauncherError as error:
            remote_error = error
            candidate = select_candidate_manifest(bundled, None, target)
        if (
            candidate["source"] == "remote"
            and current
            and current["runtimeVersion"] == candidate["manifest"]["runtimeVersion"]
            and _same_version_hash_changed(current.get("current"), candidate["entry"])
        ):
            remote_error = LauncherError(
                "same_runtime_version_hash_changed",
                "Remote runtime uses the current version with a different archive hash.",
            )
            candidate = select_candidate_manifest(bundled, None, target)
        if current:
            comparison = compare_runtime_versions(
                current["runtimeVersion"], candidate["manifest"]["runtimeVersion"]
            )
            if comparison > 0 or (comparison == 0 and not force):
                if remote_error:
                    _record_remote_failure(home, env, remote_error)
                elif remote:
                    _record_update_success(
                        home, env, {"lastRemoteRuntimeVersion": remote["runtimeVersion"]}
                    )
                result = dict(current)
                result["installed"] = False
                if remote_error:
                    result["updateError"] = _public_update_error(remote_error)
                return result
        try:
            installed = ensure_runtime(
                candidate["manifest"],
                target,
                home,
                entry=candidate["entry"],
                force=force,
                manifest_source=candidate["source"],
                deadline=deadline,
                lock_held=True,
            )
            if remote_error:
                _record_remote_failure(home, env, remote_error)
            elif remote:
                _record_update_success(
                    home,
                    env,
                    {
                        "lastInstalledRuntimeVersion": candidate["manifest"]["runtimeVersion"],
                        "lastRemoteRuntimeVersion": remote["runtimeVersion"],
                    },
                )
            cleanup_runtime_cache(home=home, target=target, silent=True, manifest=candidate["manifest"])
            result = resolve_current_runtime(home, target, manifest=candidate["manifest"])
            result["installed"] = installed["installed"]
            if remote_error:
                result["updateError"] = _public_update_error(remote_error)
            return result
        except LauncherError as error:
            if current and _current_at_least(current, bundled):
                _record_update_failure(home, env, error)
                result = dict(current)
                result.update({"installed": False, "updateError": _public_update_error(error)})
                return result
            if candidate["source"] == "remote" and time.monotonic() < deadline:
                try:
                    bundled_result = ensure_runtime(
                        bundled,
                        target,
                        home,
                        entry=runtime_entry(bundled, target),
                        manifest_source="bundled",
                        deadline=deadline,
                        lock_held=True,
                    )
                    _record_update_failure(home, env, error)
                    result = resolve_current_runtime(home, target, manifest=bundled)
                    result.update(
                        {"installed": bundled_result["installed"], "updateError": _public_update_error(error)}
                    )
                    return result
                except LauncherError:
                    pass
            _record_update_failure(home, env, error)
            raise
    finally:
        lock.release()


def maybe_auto_update(env=None, home=None, target=None, force_check=False, deadline=None):
    env = dict(os.environ if env is None else env)
    home = launcher_home(env) if home is None else Path(home).resolve()
    target = target or target_key()
    bundled = load_manifest()
    current = resolve_current_runtime(home, target, strict=False, manifest=bundled)
    if not current:
        return bootstrap_runtime(env, home, target, deadline=deadline)
    if env.get("LEMONCLAW_NO_AUTO_UPDATE") == "1" or not _should_check_remote(
        home, env, force_check
    ):
        result = dict(current)
        result["updateSkipped"] = True
        return result
    deadline = deadline or deadline_after()
    lock = acquire_lock(current["paths"]["lock"], wait_seconds=0, deadline=deadline, optional=True)
    if lock is None:
        result = dict(current)
        result.update({"updateSkipped": True, "updateReason": "locked"})
        return result
    try:
        active = resolve_current_runtime(home, target, strict=False, manifest=bundled) or current
        if not _should_check_remote(home, env, force_check):
            result = dict(active)
            result["updateSkipped"] = True
            return result
        try:
            remote = fetch_remote_manifest(env, deadline)
            if remote["channel"] != bundled["channel"]:
                raise LauncherError(
                    "runtime_channel_mismatch",
                    "Remote runtime channel {} does not match launcher channel {}.".format(
                        remote["channel"], bundled["channel"]
                    ),
                )
            entry = runtime_entry(remote, target)
        except LauncherError as error:
            _record_remote_failure(home, env, error)
            result = dict(active)
            result["updateError"] = _public_update_error(error)
            return result
        comparison = compare_runtime_versions(remote["runtimeVersion"], active["runtimeVersion"])
        if comparison < 0:
            _record_update_success(home, env, {"lastRemoteRuntimeVersion": remote["runtimeVersion"]})
            result = dict(active)
            result.update({"updateSkipped": True, "updateReason": "remote_older"})
            return result
        if comparison == 0:
            if _same_version_hash_changed(active.get("current"), entry):
                error = LauncherError(
                    "same_runtime_version_hash_changed",
                    "Remote runtime uses the current version with a different archive hash.",
                )
                _record_remote_failure(home, env, error)
                result = dict(active)
                result["updateError"] = _public_update_error(error)
                return result
            _record_update_success(home, env, {"lastRemoteRuntimeVersion": remote["runtimeVersion"]})
            result = dict(active)
            result.update({"updateSkipped": True, "updateReason": "current"})
            return result
        try:
            installed = ensure_runtime(
                remote,
                target,
                home,
                entry=entry,
                manifest_source="remote",
                deadline=deadline,
                lock_held=True,
            )
            _record_update_success(
                home,
                env,
                {
                    "lastInstalledRuntimeVersion": remote["runtimeVersion"],
                    "lastRemoteRuntimeVersion": remote["runtimeVersion"],
                },
            )
            cleanup_runtime_cache(home=home, target=target, silent=True, manifest=remote)
            result = resolve_current_runtime(home, target, manifest=remote)
            result["installed"] = installed["installed"]
            return result
        except LauncherError as error:
            _record_update_failure(home, env, error)
            result = dict(active)
            result["updateError"] = _public_update_error(error)
            return result
    finally:
        lock.release()


def update_runtime(env=None, home=None, target=None, force=False, deadline=None):
    env = dict(os.environ if env is None else env)
    home = launcher_home(env) if home is None else Path(home).resolve()
    target = target or target_key()
    deadline = deadline or deadline_after()
    bundled = load_manifest()
    paths = runtime_paths(home, bundled["runtimeVersion"], target)
    lock = acquire_lock(paths["lock"], deadline=deadline)
    try:
        current = resolve_current_runtime(home, target, strict=False, manifest=bundled)
        try:
            remote = fetch_remote_manifest(env, deadline)
            if remote["channel"] != bundled["channel"]:
                raise LauncherError(
                    "runtime_channel_mismatch",
                    "Remote runtime channel {} does not match launcher channel {}.".format(
                        remote["channel"], bundled["channel"]
                    ),
                )
            entry = runtime_entry(remote, target)
        except LauncherError as error:
            _record_remote_failure(home, env, error)
            raise
        if current:
            comparison = compare_runtime_versions(remote["runtimeVersion"], current["runtimeVersion"])
            if comparison < 0:
                _record_update_success(home, env, {"lastRemoteRuntimeVersion": remote["runtimeVersion"]})
                result = dict(current)
                result.update({"installed": False, "updateSkipped": True, "updateReason": "remote_older"})
                return result
            if comparison == 0 and _same_version_hash_changed(current.get("current"), entry):
                error = LauncherError(
                    "same_runtime_version_hash_changed",
                    "Remote runtime uses the current version with a different archive hash.",
                )
                _record_remote_failure(home, env, error)
                raise error
            if comparison == 0 and not force:
                _record_update_success(home, env, {"lastRemoteRuntimeVersion": remote["runtimeVersion"]})
                result = dict(current)
                result.update({"installed": False, "updateSkipped": True, "updateReason": "current"})
                return result
        try:
            installed = ensure_runtime(
                remote,
                target,
                home,
                entry=entry,
                force=force,
                manifest_source="remote",
                deadline=deadline,
                lock_held=True,
            )
            _record_update_success(
                home,
                env,
                {
                    "lastInstalledRuntimeVersion": remote["runtimeVersion"],
                    "lastRemoteRuntimeVersion": remote["runtimeVersion"],
                },
            )
            cleanup_runtime_cache(home=home, target=target, silent=True, manifest=remote)
            result = resolve_current_runtime(home, target, manifest=remote)
            result["installed"] = installed["installed"]
            return result
        except LauncherError as error:
            _record_update_failure(home, env, error)
            raise
    finally:
        lock.release()


def runtime_status(env=None, home=None, target=None, manifest=None):
    env = os.environ if env is None else env
    home = launcher_home(env) if home is None else Path(home).resolve()
    target = target or target_key()
    manifest = manifest or load_manifest()
    current = resolve_current_runtime(home, target, strict=False, manifest=manifest)
    state = read_json(home / "update-state.json")
    if not current:
        return {"installed": False, "target": target, "home": str(home), "updateState": state}
    return {
        "installed": True,
        "target": target,
        "runtimeVersion": current["runtimeVersion"],
        "runtimeDirectory": str(current["paths"]["runtime"]),
        "recoveredFromPrevious": bool(current.get("recoveredFromPrevious")),
        "current": current["current"],
        "updateState": state,
    }


def cleanup_runtime_cache(
    env=None, home=None, target=None, keep_versions=2, silent=False, manifest=None
):
    env = os.environ if env is None else env
    home = launcher_home(env) if home is None else Path(home).resolve()
    target = target or target_key()
    manifest = manifest or load_manifest()
    current = resolve_current_runtime(home, target, strict=False, manifest=manifest)
    previous = read_json(home / "current.prev.json")
    removed = {"backups": 0, "downloads": 0, "staging": 0, "runtimes": 0}
    now = time.time()
    try:
        downloads = home / "downloads"
        if downloads.exists():
            for path in downloads.iterdir():
                age = now - path.stat().st_mtime
                if ".partial-" in path.name and age > STALE_TEMP_SECONDS:
                    _remove_path(path)
                    removed["downloads"] += 1
                elif path.is_file() and path.name.endswith(".tar.gz") and age > RUNTIME_RETENTION_SECONDS:
                    _remove_path(path)
                    removed["downloads"] += 1
    except OSError:
        if not silent:
            raise
    versions = []
    runtimes = home / "runtimes"
    try:
        versions = [path for path in runtimes.iterdir() if path.is_dir()] if runtimes.exists() else []
        for version_path in versions:
            for path in version_path.iterdir():
                if path.name.startswith(".staging-") and now - path.stat().st_mtime > STALE_TEMP_SECONDS:
                    _remove_path(path)
                    removed["staging"] += 1
                elif ".backup-" in path.name and now - path.stat().st_mtime > STALE_TEMP_SECONDS:
                    _remove_path(path)
                    removed["backups"] += 1
    except OSError:
        if not silent:
            raise
    try:
        versions.sort(
            key=cmp_to_key(
                lambda left, right: -compare_runtime_versions(left.name, right.name)
            )
        )
    except LauncherError:
        versions.sort(key=lambda path: path.name, reverse=True)
    keep = {path.name for path in versions[: max(int(keep_versions), 1)]}
    if current:
        keep.add(current["runtimeVersion"])
    if previous and previous.get("target") == target and previous.get("runtimeVersion"):
        keep.add(str(previous["runtimeVersion"]))
    for version_path in versions:
        if version_path.name in keep:
            continue
        try:
            if now - version_path.stat().st_mtime > RUNTIME_RETENTION_SECONDS:
                _remove_path(version_path)
                removed["runtimes"] += 1
        except OSError:
            if not silent:
                raise
    return removed


def read_skill_version():
    """Read the installed skill version, generated by the release build."""
    try:
        payload = json.loads(Path(__file__).with_name("skill-version.json").read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] != 1:
            raise ValueError("Invalid skill version schema")
        version = payload.get("skillVersion")
        if not isinstance(version, str) or version != version.strip():
            raise ValueError("Invalid skill version text")
        return validate_runtime_version(version)
    except (OSError, ValueError, LauncherError) as error:
        raise LauncherError(
            "invalid_skill_version", "Bundled skill-version.json is missing or invalid. Reinstall the skill package."
        ) from error


def skill_release_result(release, channel, local_version):
    if not isinstance(release, dict) or release.get("version") != 1:
        raise ValueError("Invalid skill manifest schema")
    if release.get("channel") != channel or release.get("url") != SKILL_DOWNLOAD_URL:
        raise ValueError("Skill release channel or download URL mismatch")
    version = validate_runtime_version(release.get("skillVersion"))
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(release.get("sha256", ""))):
        raise ValueError("Invalid skill archive SHA256")
    size = release.get("bytes")
    if type(size) is not int or size <= 0:
        raise ValueError("Invalid skill archive size")
    return {
        "status": "update_available" if compare_runtime_versions(version, local_version) > 0 else "current",
        "localVersion": local_version, "latestVersion": version,
        "channel": channel, "downloadUrl": SKILL_DOWNLOAD_URL,
        "sha256": release["sha256"], "bytes": size,
    }


class _SkillCheckLock:
    def __init__(self, stream):
        self.stream = stream

    def release(self):
        # Closing the descriptor releases the OS lock, also on process exit.
        # Keep the file: unlinking it could let waiters lock different inodes.
        self.stream.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()


def acquire_skill_check_lock(path, wait_seconds=MANIFEST_TIMEOUT_SECONDS):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    until = time.monotonic() + max(0, wait_seconds)
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    # Windows permits locking a byte beyond EOF; no owner record needed.
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return _SkillCheckLock(stream)
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= until:
                    stream.close()
                    return None
                time.sleep(min(0.05, max(0, until - time.monotonic())))
    except BaseException:
        stream.close()
        raise


def skill_update_state_path(env):
    channel = distribution_channel_for_manifest_url(DEFAULT_REMOTE_MANIFEST_URL)
    identity = hashlib.sha256(str(Path(__file__).resolve()).encode("utf-8")).hexdigest()[:16]
    return launcher_home(env) / ("skill-update-{}-{}.json".format(channel, identity))


def check_skill_update(force=False, env=None):
    env = dict(os.environ if env is None else env)
    try:
        local_version = read_skill_version()
    except LauncherError as error:
        return {"status": "check_failed", "message": str(error)}
    state_path = skill_update_state_path(env)
    lock = None
    try:
        lock = acquire_skill_check_lock(state_path.with_suffix(".lock"))
        if lock is not None:
            with lock:
                # Re-read the cache only after acquiring the lock. A preceding
                # check may already have refreshed it while we were waiting.
                return _check_skill_update_locked(local_version, force, env)
        failure = {"status": "check_in_progress"}
    except OSError as error:
        failure = {"status": "check_failed", "message": str(error)}
    # Never overwrite another checker's cache when the lock is unavailable.
    state = read_json(state_path) or {}
    if state.get("localVersion") == local_version and state.get("manifestUrl") == SKILL_MANIFEST_URL:
        try:
            cached = skill_release_result(state.get("release"),
                distribution_channel_for_manifest_url(DEFAULT_REMOTE_MANIFEST_URL), local_version)
            if cached["status"] == "update_available":
                cached["cached"] = True
                return cached
        except (ValueError, LauncherError):
            pass
    return failure


def _download_skill_manifest():
    """Worker-only network operation; never reads or writes the update cache."""
    with _open_https(SKILL_MANIFEST_URL, TRUSTED_RUNTIME_HOSTS,
                     MANIFEST_TIMEOUT_SECONDS, "skill_manifest_failed") as response:
        raw = response.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError("Skill manifest is too large")
    return json.loads(raw.decode("utf-8-sig"))


def _fetch_skill_release(timeout=SKILL_CHECK_TIMEOUT_SECONDS, env=None):
    # A socket timeout alone does not bound DNS or a slowly trickling response.
    # The worker owns no cache/lock handles and cannot commit after it is stopped.
    child_env = dict(os.environ)
    child_env.update(env or {})
    child_env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    try:
        completed = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "_skill_manifest_fetch"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=child_env, timeout=timeout, close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        # subprocess.run kills and waits for the worker before raising timeout.
        raise LauncherError("skill_check_timeout", "Skill version check exceeded its time limit.")
    if completed.returncode != 0:
        raise LauncherError("skill_manifest_failed", "Skill manifest request failed.")
    return json.loads(completed.stdout.decode("utf-8"))


def _check_skill_update_locked(local_version, force=False, env=None):
    """Return release metadata only; never install or replace the host's skill."""
    env = dict(os.environ if env is None else env)
    channel = distribution_channel_for_manifest_url(DEFAULT_REMOTE_MANIFEST_URL)
    manifest_url = SKILL_MANIFEST_URL
    state_path = skill_update_state_path(env)
    now = time.time()
    deadline = deadline_after(SKILL_CHECK_TIMEOUT_SECONDS)
    state = read_json(state_path) or {}
    cached = None
    if state.get("localVersion") == local_version and state.get("manifestUrl") == manifest_url:
        try:
            cached = skill_release_result(state.get("release"), channel, local_version)
            cached["cached"] = True
        except (ValueError, LauncherError):
            pass
    else:
        state = {}
    if env.get("LEMONCLAW_NO_SKILL_UPDATE_CHECK") == "1" and not force:
        return cached or {"status": "disabled"}
    try:
        if not force and now < float(state.get("nextCheckAt", 0)):
            return cached or {"status": "skipped"}
        release = _fetch_skill_release(timeout=remaining_seconds(deadline, code="skill_check_timeout"), env=env)
        remaining_seconds(deadline, code="skill_check_timeout")
        result = skill_release_result(release, channel, local_version)
        state = {"localVersion": local_version, "manifestUrl": manifest_url,
                 "release": release, "nextCheckAt": now + UPDATE_INTERVAL_SECONDS}
        try:
            write_json_atomic(state_path, state)
        except OSError:
            pass
        return result
    except Exception as error:
        # Network failure alone does not block; retain any already known update.
        state.update({"localVersion": local_version, "manifestUrl": manifest_url,
                      "nextCheckAt": now + UPDATE_RETRY_SECONDS})
        try:
            write_json_atomic(state_path, state)
        except OSError:
            pass
        if cached and cached["status"] == "update_available":
            cached["checkError"] = str(error)
            return cached
        return {"status": "check_failed", "message": str(error)}


def skill_update_gate(args):
    if not args or any(flag in args for flag in ("--help", "-h")):
        return False
    if args[0] not in ("auth", "account", "action"):
        return False
    # Do not delay credential submission or consume its stdin.
    if args[0] == "auth" and args[1:] != ["status"]:
        return False
    result = check_skill_update()
    if result.get("status") != "update_available":
        return False
    result.update({
        "ok": False, "status": "skill_update_required",
        "businessExecuted": False,
        "message": "发现新版 LemonClaw skill，本次业务未执行。请先更新整个 skill 包，再继续业务。",
        "nextSteps": [
            "从 downloadUrl 下载 ZIP，核对 sha256 和 bytes。",
            "按当前客户端支持的方式安装到实际 skill 目录；Launcher 不负责安装。",
            "安装后重新加载 SKILL.md；不支持自动安装或重新加载时，提供下载链接并请用户处理。",
            "确认新版已生效后，再继续本次未执行的请求；不要重放此前已成功的业务操作。",
        ],
    })
    write_json_line(result)
    return True


def command_runtime_policy(args):
    if not args or "--help" in args or "-h" in args:
        return "current"
    if args[0] in ("auth", "skill-root"):
        return "current"
    if args[0] == "action":
        return "auto"
    if args[0] == "account":
        if len(args) > 1 and args[1] in ("list", "select", "switch"):
            return "auto"
        return "current"
    return "current"


def runtime_for_policy(policy):
    if policy == "auto":
        return maybe_auto_update()
    current = resolve_current_runtime(strict=False)
    return current or bootstrap_runtime()


def run_runtime_python(arguments, runtime=None):
    runtime = runtime or resolve_current_runtime()
    runtime_directory = runtime["paths"]["runtime"]
    metadata = read_runtime_metadata(runtime_directory)
    python_path = resolve_runtime_python(runtime_directory, metadata)
    try:
        code = subprocess.call(
            [str(python_path)] + list(arguments),
            cwd=str(runtime_directory),
            env=runtime_environment(runtime_directory),
        )
    except KeyboardInterrupt:
        return 130
    return code if code >= 0 else 1


def public_runtime_result(result):
    return {"ok": True, **{key: value for key, value in result.items() if key != "paths"}}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["_skill_manifest_fetch"]:
        write_json_line(_download_skill_manifest())
        return 0
    if "--version" in args or "-v" in args:
        print("lemonclaw-cli {}".format(LAUNCHER_VERSION))
        return 0
    if args == ["skill", "check-update"]:
        result = check_skill_update(force=True)
        write_json_line(result)
        return 1 if result["status"] in ("check_failed", "check_in_progress") else 0
    if len(args) >= 2 and args[0] == "auth" and args[1] == "login":
        write_json_line(
            {
                "status": "not_logged_in",
                "error": "workbuddy_device_flow_not_available",
                "message": (
                    "The standard Skill must request an API Key and save it with "
                    "auth save-key --stdin; auth login is reserved for WorkBuddy."
                ),
            }
        )
        return 2
    if len(args) >= 2 and args[0] == "runtime":
        command = args[1]
        if command == "install":
            write_json_line(public_runtime_result(bootstrap_runtime(force="--force" in args)))
            return 0
        if command == "update":
            write_json_line(public_runtime_result(update_runtime(force="--force" in args)))
            return 0
        if command == "status":
            write_json_line({"ok": True, **runtime_status()})
            return 0
        if command == "cleanup":
            write_json_line({"ok": True, "removed": cleanup_runtime_cache()})
            return 0
    if skill_update_gate(args):
        return 3
    runtime = runtime_for_policy(command_runtime_policy(args))
    return run_runtime_python(["-m", "lemonclaw_cli.main"] + args, runtime)


def entrypoint():
    if sys.version_info < (3, 8):
        write_json_line(
            public_error(
                LauncherError(
                    "python_too_old", "The standard LemonClaw skill requires Python 3.8 or newer."
                )
            )
        )
        return 1
    try:
        return main()
    except Exception as error:
        write_json_line(public_error(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(entrypoint())
