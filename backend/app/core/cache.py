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
