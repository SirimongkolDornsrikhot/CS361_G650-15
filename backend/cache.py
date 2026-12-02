from collections import OrderedDict
import threading
import time
from typing import Any, Callable, Optional


class TTLCache:
    """Thread-safe in-process TTL cache using monotonic time and LRU eviction."""

    def __init__(
        self,
        ttl_seconds: float = 15.0,
        maxsize: int = 256,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.maxsize = maxsize
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def _now(self) -> float:
        return self._clock() if self._clock is not None else time.monotonic()

    def _purge_expired(self, now: float) -> None:
        expired_keys = [k for k, (expires_at, _) in self._entries.items() if now >= expires_at]
        for k in expired_keys:
            self._entries.pop(k, None)

    def get(self, key: Any) -> Optional[Any]:
        with self._lock:
            now = self._now()
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return value

    def set(self, key: Any, value: Any) -> None:
        with self._lock:
            now = self._now()
            self._purge_expired(now)
            self._entries[key] = (now + self.ttl_seconds, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self.maxsize:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


activities_cache = TTLCache(ttl_seconds=15.0, maxsize=256)


def clear_activities_cache() -> None:
    activities_cache.clear()
