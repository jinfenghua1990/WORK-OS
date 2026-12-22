"""Small in-process TTL cache for hot read-only lookups.

Work-OS talks to a remote Postgres with high round-trip latency, so a single
redundant query per request is expensive. This cache keeps short-lived copies
of data that changes rarely (session profiles, reference tables, scopes).

Rules:
- Only cache JSON-like / immutable values, never ORM instances bound to a Session.
- Keep TTLs short (seconds to minutes) so other workers or DB-side updates are
  observed quickly.
- Call ``invalidate`` (optionally by key prefix) from the write path so the
  current process sees its own writes immediately.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

_LOCK = threading.Lock()
_STORE: dict[str, tuple[float, Any]] = {}
# A page load can fire many requests at once. Without a per-key lock, every
# request that misses the cache would run the same expensive loader (for
# example, a remote session-profile query) in parallel. Keep one loader per
# key and let the other callers reuse its result.
_KEY_LOCKS: dict[str, threading.RLock] = {}
_KEY_LOCKS_GUARD = threading.Lock()


def _key_lock(key: str) -> threading.RLock:
    with _KEY_LOCKS_GUARD:
        lock = _KEY_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _KEY_LOCKS[key] = lock
        return lock


def get(key: str) -> Any | None:
    now = time.monotonic()
    with _LOCK:
        entry = _STORE.get(key)
        if entry is None:
            return None
        if entry[0] <= now:
            _STORE.pop(key, None)
            return None
        return entry[1]


def set(key: str, value: Any, ttl_seconds: float) -> None:
    with _LOCK:
        _STORE[key] = (time.monotonic() + ttl_seconds, value)


def get_or_set(key: str, ttl_seconds: float, loader: Callable[[], Any]) -> Any:
    cached = get(key)
    if cached is not None:
        return cached
    lock = _key_lock(key)
    with lock:
        # Another request may have populated the entry while we waited.
        cached = get(key)
        if cached is not None:
            return cached
        value = loader()
        if value is not None:
            set(key, value, ttl_seconds)
        return value


def invalidate(*prefixes: str) -> None:
    """Drop keys equal to or starting with any of the given prefixes."""
    if not prefixes:
        return
    with _LOCK:
        for key in list(_STORE):
            if any(key == prefix or key.startswith(prefix) for prefix in prefixes):
                _STORE.pop(key, None)


def clear() -> None:
    with _LOCK:
        _STORE.clear()
