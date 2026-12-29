"""Lightweight, process-local metrics for provider consumption and cache behavior.

These counters describe application-level activity in a single Python process.
They do NOT represent SportAPI.ai dashboard usage and never include credentials,
authorization headers, or full provider responses.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from threading import Lock
import time
from typing import Any

from app.services.cache import TTLCache

METRICS_FILE_ENV = "FOOTBALL_HUB_METRICS_FILE"


def normalize_endpoint(path: str) -> str:
    """Return a bounded endpoint label (no raw IDs or dates)."""
    clean = "/" + str(path or "").strip().lstrip("/")
    clean = re.sub(r"^/fixtures/date/\d{4}-\d{2}-\d{2}$", "/fixtures/date/:date", clean)
    clean = re.sub(r"^/fixtures/\d+/", "/fixtures/:id/", clean)
    clean = re.sub(r"^/fixtures/\d+$", "/fixtures/:id", clean)
    clean = re.sub(r"^/teams/\d+/logo$", "/teams/:id/logo", clean)
    clean = re.sub(r"^/standings/\d+$", "/standings/:id", clean)
    return clean if clean != "/" else "/unknown"


class MetricsRegistry:
    """Thread-safe counters for provider calls and cache results."""

    def __init__(self, cache: TTLCache | None = None) -> None:
        self._lock = Lock()
        self._cache = cache
        self._provider_requests = 0
        self._by_endpoint: dict[str, int] = {}
        self._errors = 0
        self._errors_by_code: dict[str, int] = {}
        self._duration_total = 0.0
        self._duration_count = 0
        self._duration_max = 0.0
        self._backoff_hits = 0

    def bind_cache(self, cache: TTLCache) -> None:
        with self._lock:
            self._cache = cache

    def record_provider_request(
        self,
        path: str,
        duration_seconds: float,
        *,
        error_code: str | None = None,
    ) -> None:
        endpoint = normalize_endpoint(path)
        duration = max(0.0, float(duration_seconds))
        with self._lock:
            self._provider_requests += 1
            self._by_endpoint[endpoint] = self._by_endpoint.get(endpoint, 0) + 1
            self._duration_total += duration
            self._duration_count += 1
            self._duration_max = max(self._duration_max, duration)
            if error_code:
                self._errors += 1
                self._errors_by_code[error_code] = self._errors_by_code.get(error_code, 0) + 1
            snapshot = self._snapshot_locked()
        self._maybe_write_local_file(snapshot)

    def record_backoff_hit(self) -> None:
        """Count a request blocked locally due to provider Retry-After backoff."""
        with self._lock:
            self._backoff_hits += 1
            snapshot = self._snapshot_locked()
        self._maybe_write_local_file(snapshot)

    def _snapshot_locked(self) -> dict[str, Any]:
        cache_metrics = self._cache.metrics() if self._cache is not None else {}
        avg = round(self._duration_total / self._duration_count, 4) if self._duration_count else None
        return {
            "provider_requests_total": self._provider_requests,
            "provider_requests_by_endpoint": dict(sorted(self._by_endpoint.items())),
            "provider_errors_total": self._errors,
            "provider_errors_by_code": dict(sorted(self._errors_by_code.items())),
            "provider_duration_seconds_total": round(self._duration_total, 4),
            "provider_duration_avg_seconds": avg,
            "provider_duration_max_seconds": round(self._duration_max, 4),
            "rate_limit_backoff_hits": self._backoff_hits,
            "cache": cache_metrics,
            "note": "Application-level single-process counters; not SportAPI.ai dashboard usage.",
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def reset(self) -> None:
        with self._lock:
            self._provider_requests = 0
            self._by_endpoint.clear()
            self._errors = 0
            self._errors_by_code.clear()
            self._duration_total = 0.0
            self._duration_count = 0
            self._duration_max = 0.0
            self._backoff_hits = 0

    def _maybe_write_local_file(self, snapshot: dict[str, Any]) -> None:
        """Optionally write a local-only JSON snapshot (opt-in via env var)."""
        target = os.getenv(METRICS_FILE_ENV)
        if not target:
            return
        try:
            path = Path(target)
            payload = dict(snapshot)
            payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            # Monitoring must never break application requests.
            pass


_metrics = MetricsRegistry()


def get_metrics() -> MetricsRegistry:
    """Return the shared in-process metrics registry."""
    return _metrics


def snapshot() -> dict[str, Any]:
    """Return a safe metrics snapshot."""
    return _metrics.snapshot()


def reset_metrics() -> None:
    """Reset counters (mainly for tests)."""
    _metrics.reset()


def format_report() -> str:
    """Format metrics as readable local text without secrets."""
    data = snapshot()
    cache = data["cache"]
    lines = [
        "Football Center local metrics (single process; NOT SportAPI dashboard usage)",
        f"Provider requests: {data['provider_requests_total']}",
        f"By endpoint: {json.dumps(data['provider_requests_by_endpoint'])}",
        f"Provider errors: {data['provider_errors_total']} {json.dumps(data['provider_errors_by_code'])}",
        f"Duration avg/max seconds: {data['provider_duration_avg_seconds']} / {data['provider_duration_max_seconds']}",
        f"Rate-limit backoff hits: {data['rate_limit_backoff_hits']}",
        f"Cache hits/misses: {cache.get('hits', 0)} / {cache.get('misses', 0)}",
        f"Cache hit ratio: {cache.get('hit_ratio')}",
        f"Negative-cache hits: {cache.get('negative_hits', 0)}",
        f"Coalesced requests: {cache.get('coalesced', 0)}",
        f"Cache sets / expired / size: {cache.get('sets', 0)} / {cache.get('expired', 0)} / {cache.get('size', 0)}",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect local Football Center metrics.")
    parser.add_argument("--file", help="Path to a local metrics JSON file written by a running dev server.")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text.")
    args = parser.parse_args()
    if args.file:
        data = json.loads(Path(args.file).read_text(encoding="utf-8"))
        if args.json:
            print(json.dumps(data, indent=2))
        else:
            cache = data.get("cache", {})
            print(f"Metrics file: {args.file} (updated {data.get('updated_at', 'unknown')})")
            print(f"Provider requests: {data.get('provider_requests_total', 0)}")
            print(f"By endpoint: {json.dumps(data.get('provider_requests_by_endpoint', {}))}")
            print(f"Provider errors: {data.get('provider_errors_total', 0)}")
            print(f"Cache hit ratio: {cache.get('hit_ratio')} (hits {cache.get('hits', 0)}, misses {cache.get('misses', 0)})")
            print(f"Negative-cache hits: {cache.get('negative_hits', 0)}; coalesced: {cache.get('coalesced', 0)}")
    else:
        print(json.dumps(snapshot(), indent=2) if args.json else format_report())


if __name__ == "__main__":
    main()
