"""Small in-process TTL cache with metrics, negative caching, and request coalescing."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Event, Lock
import time
from typing import Any, Callable


@dataclass
class CacheEntry:
    """A cached value with expiration, optional ETag, and negative-cache flag."""

    value: Any
    expires_at: float
    etag: str | None = None
    negative: bool = False


@dataclass
class _Inflight:
    """Shared state for callers waiting on the same uncached resource."""

    event: Event
    result: Any = None


class TTLCache:
    """Thread-safe in-memory cache with per-entry TTLs and single-flight computation."""

    def __init__(self, max_entries: int = 500) -> None:
        self._entries: dict[str, CacheEntry] = {}
        self._inflight: dict[str, _Inflight] = {}
        self._lock = Lock()
        self.max_entries = max(1, int(max_entries))
        self._hits = 0
        self._misses = 0
        self._negative_hits = 0
        self._sets = 0
        self._expired = 0
        self._coalesced = 0

    def set_max_entries(self, max_entries: int) -> None:
        """Update the cache capacity safely while the cache is in use."""
        with self._lock:
            self.max_entries = max(1, int(max_entries))

    def _valid_entry(self, key: str, now: float) -> CacheEntry | None:
        """Return a live entry, counting hits/misses and pruning expired ones."""
        entry = self._entries.get(key)
        if entry is None:
            self._misses += 1
            return None
        if entry.expires_at <= now:
            self._entries.pop(key, None)
            self._expired += 1
            self._misses += 1
            return None
        self._hits += 1
        if entry.negative:
            self._negative_hits += 1
        return entry

    def get(self, key: str) -> Any | None:
        """Return a cached value when present and not expired."""
        with self._lock:
            entry = self._valid_entry(key, time.monotonic())
            return entry.value if entry is not None else None

    def get_entry(self, key: str) -> CacheEntry | None:
        """Return the full cache entry (including ETag/negative flag) when still valid."""
        with self._lock:
            return self._valid_entry(key, time.monotonic())

    def peek(self, key: str) -> CacheEntry | None:
        """Return a valid entry without affecting hit/miss counters."""
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry.expires_at <= now:
                return None
            return entry

    def set(
        self,
        key: str,
        value: Any,
        ttl_seconds: int,
        etag: str | None = None,
        *,
        negative: bool = False,
    ) -> None:
        """Store a value for the given TTL."""
        expires_at = time.monotonic() + max(1, int(ttl_seconds))
        with self._lock:
            self._store(key, CacheEntry(value=value, expires_at=expires_at, etag=etag, negative=negative))

    def _store(self, key: str, entry: CacheEntry) -> None:
        """Store an entry and keep the cache bounded (caller holds the lock)."""
        if key not in self._entries and len(self._entries) >= self.max_entries:
            now = time.monotonic()
            for stale_key in [k for k, e in self._entries.items() if e.expires_at <= now]:
                self._entries.pop(stale_key, None)
                self._expired += 1
            if len(self._entries) >= self.max_entries:
                # Drop the oldest inserted entry; dict preserves insertion order.
                self._entries.pop(next(iter(self._entries)), None)
        self._entries[key] = entry
        self._sets += 1

    def get_or_compute(
        self,
        key: str,
        compute: Callable[[], tuple[Any, int, bool, str | None]],
    ) -> tuple[Any, CacheEntry]:
        """Return a cached entry or compute it once for all concurrent callers.

        ``compute`` returns ``(value, ttl_seconds, negative, etag)`` or raises.
        Errors are propagated to every waiter and never corrupt cached data.
        """
        with self._lock:
            now = time.monotonic()
            entry = self._entries.get(key)
            if entry is not None and entry.expires_at > now:
                self._hits += 1
                if entry.negative:
                    self._negative_hits += 1
                return entry.value, entry
            if entry is not None and entry.expires_at <= now:
                self._entries.pop(key, None)
                self._expired += 1

            inflight = self._inflight.get(key)
            if inflight is None:
                # One cold miss per actual provider computation; waiters are coalesced.
                self._misses += 1
                inflight = _Inflight(event=Event())
                self._inflight[key] = inflight
                leader = True
            else:
                leader = False
                self._coalesced += 1

        if not leader:
            # The leader always signals the event in its finally block.
            inflight.event.wait()
            if isinstance(inflight.result, BaseException):
                raise inflight.result
            if inflight.result is not None:
                return inflight.result

        try:
            value, ttl_seconds, negative, etag = compute()
            new_entry = CacheEntry(
                value=value,
                expires_at=time.monotonic() + max(1, int(ttl_seconds)),
                etag=etag,
                negative=negative,
            )
            with self._lock:
                self._store(key, new_entry)
            inflight.result = (value, new_entry)
            return value, new_entry
        except BaseException as exc:
            inflight.result = exc
            raise
        finally:
            with self._lock:
                if self._inflight.get(key) is inflight:
                    self._inflight.pop(key, None)
            inflight.event.set()

    def delete(self, key: str) -> None:
        """Remove a cached entry if it exists."""
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        """Remove all cached entries (does not reset metrics)."""
        with self._lock:
            self._entries.clear()
            self._inflight.clear()

    def size(self) -> int:
        """Return the number of stored entries (including expired ones)."""
        with self._lock:
            return len(self._entries)

    def metrics(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of cache metrics."""
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "negative_hits": self._negative_hits,
                "sets": self._sets,
                "expired": self._expired,
                "coalesced": self._coalesced,
                "size": len(self._entries),
                "hit_ratio": round(self._hits / (self._hits + self._misses), 4)
                if (self._hits + self._misses)
                else None,
            }
