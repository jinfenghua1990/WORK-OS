from collections import OrderedDict
from threading import Lock
from time import monotonic


class LoginAttemptLimiter:
    """Bounded per-process throttle; does not trust forwarded IP headers.

    Used twice on the login path: once per account identifier and once per
    client IP. The IP bucket bounds how fast a single source can create new
    account buckets, which is what keeps the fixed capacity from turning into a
    global lockout.

    ``check`` only gates; ``allow`` gates and consumes budget. A source should be
    gated with ``check`` and charged with ``allow`` when the attempt actually
    fails. Otherwise a busy office behind one NAT address locks itself out
    through its own successful logins, and holding one valid credential becomes
    a way to keep a shared bucket permanently empty.
    """

    def __init__(self, limit: int = 10, window: int = 300, capacity: int = 8192):
        self.limit = limit
        self.window = window
        self.capacity = capacity
        self._attempts: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        while self._attempts:
            first = next(iter(self._attempts))
            if now - self._attempts[first][0] < self.window:
                break
            self._attempts.popitem(last=False)

    def check(self, username: str) -> bool:
        """Report whether another attempt is permitted, without consuming budget."""
        key = username.strip()
        with self._lock:
            now = monotonic()
            self._prune(now)
            _, count = self._attempts.get(key, (now, 0))
            if count >= self.limit:
                return False
            # Refuse new buckets rather than letting arbitrary usernames evict
            # an account's active limit. Expired buckets are reclaimed above.
            return key in self._attempts or len(self._attempts) < self.capacity

    def allow(self, username: str) -> bool:
        key = username.strip()
        with self._lock:
            now = monotonic()
            self._prune(now)
            started, count = self._attempts.get(key, (now, 0))
            if count >= self.limit:
                return False
            # Refuse new buckets rather than letting arbitrary usernames evict
            # an account's active limit. Expired buckets are reclaimed above.
            if key not in self._attempts and len(self._attempts) >= self.capacity:
                return False
            self._attempts[key] = (started, count + 1)
            return True

    def reset(self, username: str) -> None:
        with self._lock:
            self._attempts.pop(username.strip(), None)
