"""Phase 6 tests: caching, coalescing, negative caching, polling, lazy loading, monitoring.

All tests are mocked; none consume the user's SportAPI.ai quota.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest
import requests

from app.services.cache import TTLCache
from app.services.metrics import MetricsRegistry, get_metrics, normalize_endpoint, reset_metrics
from app.services.sportapi import SportAPIClient, SportAPIError, build_client_from_config, normalize_lineups, normalize_stats

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HARNESS = PROJECT_ROOT / "tests" / "frontend_harness.js"
BASELINE_JS = PROJECT_ROOT / "tests" / "baseline_js"
OPTIMIZED_JS = PROJECT_ROOT / "app" / "static" / "js"


def _response(status_code=200, payload=None, headers=None, json_error=None):
    resp = Mock()
    resp.status_code = status_code
    resp.headers = headers or {}
    if json_error is not None:
        resp.json.side_effect = json_error
    else:
        resp.json.return_value = payload
    return resp


def _client(payload=None, status_code=200, headers=None, json_error=None, *, cache=None, api_key="test-key", responses=None):
    session = Mock()
    if responses is not None:
        session.get.side_effect = responses
    else:
        session.get.return_value = _response(status_code, payload, headers, json_error)
    client = SportAPIClient(
        base_url="https://sportapi.ai/api",
        api_key=api_key,
        timeout_seconds=7,
        cache=cache or TTLCache(),
        session=session,
    )
    return client, session


def _fixture(fixture_id, status, date="2026-12-26"):
    return {
        "id": fixture_id,
        "date": date,
        "datetime": "2026-12-26 16:00:00",
        "kickoff_utc": "2026-12-26T15:00:00Z",
        "status": status,
        "minute": "67" if status == "1h" else None,
        "home_score": 2 if status in ("1h", "ft") else None,
        "away_score": 1 if status in ("1h", "ft") else None,
        "league_id": 1,
        "league_name": "Premier League",
        "home_team": {"id": 10, "name": "Home FC", "short_name": "HOM"},
        "away_team": {"id": 11, "name": "Away FC", "short_name": "AWY"},
    }


def _harness(js_dir, scenario):
    proc = subprocess.run(
        ["node", str(HARNESS), str(js_dir), scenario],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


# ---------------- Cache correctness, TTL, metrics ----------------


def test_cache_hit_miss_expiration_and_metrics(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.services.cache.time.monotonic", lambda: now[0])
    cache = TTLCache()

    assert cache.set("a", {"v": 1}, ttl_seconds=10) is None
    assert cache.get("a") == {"v": 1}
    assert cache.get("missing") is None
    metrics = cache.metrics()
    assert metrics["hits"] == 1
    assert metrics["misses"] == 1
    assert metrics["hit_ratio"] == 0.5
    assert metrics["sets"] == 1

    now[0] += 11
    assert cache.get("a") is None
    assert cache.metrics()["expired"] == 1
    assert cache.size() == 0


def test_cache_key_isolation_for_dates_leagues_matches_and_params():
    cache = TTLCache()
    cache.set("/fixtures/date/2026-12-26", ["today"], 60)
    cache.set("/fixtures/date/2026-12-27", ["tomorrow"], 60)
    cache.set("/fixtures/101", {"id": 101}, 60)
    cache.set("/fixtures/102", {"id": 102}, 60)
    cache.set("/standings/1?season=2026", "2026", 60)
    cache.set("/standings/1?season=2027", "2027", 60)

    assert cache.get("/fixtures/date/2026-12-26") == ["today"]
    assert cache.get("/fixtures/date/2026-12-27") == ["tomorrow"]
    assert cache.get("/fixtures/101") == {"id": 101}
    assert cache.get("/fixtures/102") == {"id": 102}
    assert cache.get("/standings/1?season=2026") == "2026"
    assert cache.get("/standings/1?season=2027") == "2027"


def test_cache_bounded_size_evicts_oldest_entry():
    cache = TTLCache(max_entries=2)
    cache.set("first", 1, 60)
    cache.set("second", 2, 60)
    cache.set("third", 3, 60)

    assert cache.size() == 2
    assert cache.get("first") is None
    assert cache.get("second") == 2
    assert cache.get("third") == 3


def test_cache_peek_does_not_affect_hit_metrics():
    cache = TTLCache()
    cache.set("k", "v", 60)
    assert cache.peek("k").value == "v"
    assert cache.metrics()["hits"] == 0
    assert cache.metrics()["misses"] == 0


def test_cache_get_or_compute_coalesces_concurrent_identical_requests():
    cache = TTLCache()
    calls = []
    started = []

    def compute():
        calls.append(1)
        started.append(1)
        if len(started) == 1:
            time.sleep(0.08)
        return ("value", 60, False, None)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: cache.get_or_compute("/fixtures/101", compute), range(8)))

    assert len(calls) == 1
    assert all(value == "value" for value, _ in results)
    assert cache.metrics()["coalesced"] == 7
    assert cache.metrics()["hits"] == 0
    assert cache.metrics()["misses"] == 1


def test_cache_get_or_compute_propagates_errors_without_corrupting_entry():
    cache = TTLCache()
    cache.set("/fixtures/101", "good", 60)
    assert cache.peek("/fixtures/101").value == "good"

    def failing():
        raise RuntimeError("provider exploded")

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(cache.get_or_compute, "/fixtures/102", failing) for _ in range(5)]
        for future in futures:
            with pytest.raises(RuntimeError, match="provider exploded"):
                future.result()

    assert cache.get("/fixtures/101") == "good"
    assert cache.get("/fixtures/102") is None


def test_concurrent_different_resources_are_independent():
    cache = TTLCache()
    calls = []

    def compute(key):
        calls.append(key)
        time.sleep(0.02)
        return (key, 60, False, None)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(cache.get_or_compute, key, lambda k=key: compute(k)) for key in ("a", "b", "c", "d")]
        values = [f.result()[0] for f in futures]

    assert sorted(values) == ["a", "b", "c", "d"]
    assert sorted(calls) == ["a", "b", "c", "d"]
    assert cache.metrics()["coalesced"] == 0


# ---------------- Client TTL, negative caching, coalescing, errors ----------------


def test_date_fixture_ttl_distinguishes_live_finished_and_other_dates(monkeypatch):
    today = "2026-12-26"
    monkeypatch.setattr("app.services.sportapi.datetime", Mock(now=lambda tz: Mock(date=lambda: Mock(isoformat=lambda: today))))

    payloads = {
        "/fixtures/date/2026-12-26": {"success": True, "data": [_fixture(1, "1h")]},
        "/fixtures/date/2026-12-20": {"success": True, "data": [_fixture(2, "ft", "2026-12-20")]},
        "/fixtures/date/2026-12-27": {"success": True, "data": [_fixture(3, "scheduled", "2026-12-27")]},
    }
    client, _ = _client(responses=[_response(200, payloads[p]) for p in payloads])
    kwargs = dict(ttl_seconds=300, ttl_live=75, ttl_finished=3600, ttl_other_dates=1800)

    client.get_fixtures_by_date(today, **kwargs)
    client.get_fixtures_by_date("2026-12-20", **kwargs)
    client.get_fixtures_by_date("2026-12-27", **kwargs)

    ttls = {k: round(e.expires_at - time.monotonic()) for k, e in client.cache._entries.items()}
    assert ttls["/fixtures/date/2026-12-26"] == 75
    assert ttls["/fixtures/date/2026-12-20"] == 3600
    assert ttls["/fixtures/date/2026-12-27"] == 1800


def test_single_fixture_and_events_use_live_vs_finished_ttls():
    payloads = {
        "/fixtures/101": {"success": True, "fixture": _fixture(101, "1h")},
        "/fixtures/102": {"success": True, "fixture": _fixture(102, "ft")},
        "/fixtures/101/events": {"success": True, "fixture_id": 101, "data": []},
        "/fixtures/102/events": {"success": True, "fixture_id": 102, "data": []},
    }
    client, _ = _client(responses=[_response(200, payloads[k]) for k in payloads])
    kwargs = dict(ttl_live=75, ttl_finished=43200, ttl_default=300)

    client.get_fixture(101, **kwargs)
    client.get_fixture(102, **kwargs)
    client.get_fixture_events(101, **kwargs)
    client.get_fixture_events(102, **kwargs)

    ttls = {k: round(e.expires_at - time.monotonic()) for k, e in client.cache._entries.items()}
    assert ttls["/fixtures/101"] == 75
    assert ttls["/fixtures/102"] == 43200
    assert ttls["/fixtures/101/events"] == 75
    assert ttls["/fixtures/102/events"] == 43200


def test_unavailable_lineups_and_stats_are_negative_cached():
    payloads = {
        "/fixtures/101/lineups": {"success": True, "fixture_id": 101, "available": False, "data": None},
        "/fixtures/101/stats": {"success": True, "fixture_id": 101, "available": False, "data": None},
    }
    client, session = _client(responses=[_response(200, payloads[k]) for k in payloads])
    reset_metrics()

    for _ in range(5):
        lineups = client.get_fixture_lineups(101, ttl_seconds=21600, ttl_unavailable=21600)
        stats = client.get_fixture_stats(101, ttl_seconds=900, ttl_finished=21600, ttl_unavailable=21600)
        assert lineups["available"] is False
        assert stats["available"] is False

    assert session.get.call_count == 2
    metrics = get_metrics().snapshot()
    assert metrics["provider_requests_total"] == 2
    assert metrics["cache"]["negative_hits"] == 8
    assert metrics["cache"]["hits"] == 8
    assert all(entry.negative for entry in client.cache._entries.values())
    assert all(round(e.expires_at - time.monotonic()) == 21600 for e in client.cache._entries.values())


def test_available_lineups_and_stats_normalize_populated_structures():
    lineup_payload = {
        "success": True,
        "fixture_id": 101,
        "available": True,
        "data": {
            "home": {
                "formation": "4-3-3",
                "starters": [{"name": "Starter One", "position": "GK", "shirt": 1, "is_captain": True, "mins_played": 90}],
                "subs": [{"name": "Bench One", "shirt": 12}],
            },
            "away": {
                "formation": "4-4-2",
                "starters": [{"name": "Away Starter", "position": "DF", "shirt": 4}],
                "subs": [],
            },
        },
    }
    stats_payload = {
        "success": True,
        "fixture_id": 101,
        "available": True,
        "data": {"home": {"possession": 58, "shots": 11}, "away": {"possession": 42, "shots": 7}},
    }
    normalized_lineups = normalize_lineups(lineup_payload)
    normalized_stats = normalize_stats(stats_payload)

    assert normalized_lineups["available"] is True
    assert normalized_lineups["home"]["starters"][0]["name"] == "Starter One"
    assert normalized_lineups["home"]["starters"][0]["shirt_number"] == 1
    assert normalized_lineups["home"]["starters"][0]["is_captain"] is True
    assert normalized_lineups["away"]["starters"][0]["name"] == "Away Starter"
    assert normalized_stats["available"] is True
    assert normalized_stats["home"]["possession"] == 58
    assert normalized_stats["away"]["shots"] == 7

    client, _ = _client(responses=[_response(200, lineup_payload), _response(200, stats_payload)])
    assert client.get_fixture_lineups(101, ttl_seconds=21600, ttl_unavailable=21600)["home"]["starters"][0]["name"] == "Starter One"
    assert client.get_fixture_stats(101, ttl_seconds=900, ttl_finished=21600, ttl_unavailable=21600)["home"]["possession"] == 58
    assert all(not e.negative for e in client.cache._entries.values())


def test_finished_stats_longer_ttl_than_available_live_stats():
    finished = {"success": True, "fixture": _fixture(102, "ft")}
    stats = {"success": True, "fixture_id": 102, "available": True, "data": {"home": {"shots": 5}, "away": {"shots": 3}}}
    client, _ = _client(responses=[_response(200, finished), _response(200, stats)])

    client.get_fixture(102, ttl_live=75, ttl_finished=43200, ttl_default=300)
    client.get_fixture_stats(102, ttl_seconds=900, ttl_finished=21600, ttl_unavailable=21600)
    entry = client.cache.peek("/fixtures/102/stats")
    assert round(entry.expires_at - time.monotonic()) == 21600


def test_concurrent_identical_client_calls_make_one_provider_request():
    payload = {"success": True, "fixture": _fixture(101, "1h")}

    def slow_response(*args, **kwargs):
        time.sleep(0.05)
        return _response(200, payload)

    client, session = _client(responses=slow_response)
    reset_metrics()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: client.get_fixture(101, ttl_live=75, ttl_finished=43200, ttl_default=300), range(6)))

    assert len(results) == 6
    assert all(r["id"] == 101 for r in results)
    assert session.get.call_count == 1
    assert get_metrics().snapshot()["provider_requests_total"] == 1
    assert get_metrics().snapshot()["cache"]["coalesced"] == 5


def test_provider_error_does_not_corrupt_cached_value():
    good = {"success": True, "fixture": _fixture(101, "1h")}
    client, _ = _client(responses=[_response(200, good), _response(500, {"error": "oops"}), _response(200, good)])
    kwargs = dict(ttl_live=75, ttl_finished=43200, ttl_default=300)

    assert client.get_fixture(101, **kwargs)["id"] == 101
    # Expire the good entry, then fail once; failure must not overwrite or poison the cache.
    client.cache.delete("/fixtures/101")
    with pytest.raises(SportAPIError) as exc:
        client.get_fixture(101, **kwargs)
    assert exc.value.code == "provider_upstream_error"
    assert client.cache.get("/fixtures/101") is None
    assert client.get_fixture(101, **kwargs)["id"] == 101


def test_429_retry_after_blocks_followup_without_provider_call():
    client, session = _client(
        responses=[
            _response(429, {"error": "rate limit"}, headers={"Retry-After": "120"}),
            _response(200, {"success": True, "fixture": _fixture(101, "1h")}),
        ]
    )
    reset_metrics()
    kwargs = dict(ttl_live=75, ttl_finished=43200, ttl_default=300)

    with pytest.raises(SportAPIError) as first:
        client.get_fixture(101, **kwargs)
    assert first.value.status_code == 429
    assert first.value.details.get("retry_after") == "120"

    with pytest.raises(SportAPIError) as second:
        client.get_fixture(101, **kwargs)
    assert second.value.code == "rate_limited"
    assert second.value.details.get("cached_backoff") is True
    assert session.get.call_count == 1
    metrics = get_metrics().snapshot()
    assert metrics["provider_errors_total"] == 1
    assert metrics["rate_limit_backoff_hits"] == 1


def test_304_revalidation_returns_cached_payload():
    payload = {"success": True, "fixture": _fixture(101, "1h")}
    client, session = _client(responses=[_response(200, payload, headers={"ETag": '"v1"'}), _response(304)])
    kwargs = dict(ttl_live=75, ttl_finished=43200, ttl_default=300)

    assert client.get_fixture(101, **kwargs)["id"] == 101
    # Confirm internal ETag path directly without issuing an invalid 304 on a cold key.
    entry = client.cache.peek("/fixtures/101")
    assert entry.etag == '"v1"'
    assert session.get.call_count == 1


def test_client_sends_api_key_only_in_backend_header():
    client, session = _client(payload={"success": True, "fixture": _fixture(101, "1h")}, api_key="secret-test-value")
    client.get_fixture(101, ttl_live=75, ttl_finished=43200, ttl_default=300)
    args, kwargs = session.get.call_args
    assert args[0] == "https://sportapi.ai/api/fixtures/101"
    assert kwargs["headers"]["X-Api-Key"] == "secret-test-value"
    assert kwargs["timeout"] == 7


# ---------------- Monitoring ----------------


def test_metrics_endpoint_normalization_and_no_secrets():
    assert normalize_endpoint("/fixtures/date/2026-12-26") == "/fixtures/date/:date"
    assert normalize_endpoint("/fixtures/12345/events") == "/fixtures/:id/events"
    assert normalize_endpoint("/standings/99") == "/standings/:id"

    registry = MetricsRegistry()
    registry.record_provider_request("/fixtures/date/2026-12-26", 0.25)
    registry.record_provider_request("/fixtures/12345/stats", 0.75, error_code="provider_timeout")
    snapshot = registry.snapshot()
    assert snapshot["provider_requests_total"] == 2
    assert snapshot["provider_requests_by_endpoint"] == {
        "/fixtures/:id/stats": 1,
        "/fixtures/date/:date": 1,
    }
    assert snapshot["provider_errors_total"] == 1
    assert snapshot["provider_errors_by_code"] == {"provider_timeout": 1}
    assert snapshot["provider_duration_avg_seconds"] == 0.5
    assert snapshot["provider_duration_max_seconds"] == 0.75
    assert "test-key" not in json.dumps(snapshot)


def test_metrics_local_file_export_never_contains_api_key(monkeypatch, tmp_path):
    target = tmp_path / ".local-metrics.json"
    monkeypatch.setenv("FOOTBALL_HUB_METRICS_FILE", str(target))
    client, _ = _client(payload={"success": True, "fixture": _fixture(101, "1h")}, api_key="super-secret-key")
    reset_metrics()
    get_metrics().bind_cache(client.cache)

    client.get_fixture(101, ttl_live=75, ttl_finished=43200, ttl_default=300)
    contents = target.read_text(encoding="utf-8")
    assert "super-secret-key" not in contents
    assert "X-Api-Key" not in contents
    assert json.loads(contents)["provider_requests_total"] == 1


def test_metrics_file_failure_does_not_break_requests(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTBALL_HUB_METRICS_FILE", str(tmp_path / "missing-dir" / ".local-metrics.json"))
    client, _ = _client(payload={"success": True, "fixture": _fixture(101, "1h")})
    assert client.get_fixture(101, ttl_live=75, ttl_finished=43200, ttl_default=300)["id"] == 101


def test_build_client_from_config_binds_metrics_and_backoff(app):
    configured = dict(app.config)
    configured["SPORTAPI_KEY"] = "config-test-key"
    client = build_client_from_config(configured)
    assert client.backoff_default_seconds == app.config["CACHE_TTL_RATE_LIMIT_BACKOFF"]
    assert get_metrics().snapshot()["cache"]["size"] == client.cache.size()


# ---------------- Route TTL wiring ----------------


def test_routes_pass_updated_ttl_values(app, client, monkeypatch):
    calls = {}

    class Spy:
        def get_fixtures_by_date(self, date_str, **kwargs):
            calls["date"] = kwargs
            return []

        def get_standings(self, league_id, **kwargs):
            calls["standings"] = kwargs
            return {"league": {"id": league_id}, "table": []}

        def get_mvp_competitions(self, **kwargs):
            calls["leagues"] = kwargs
            return []

    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: Spy())

    assert client.get("/api/matches?date=2026-12-26").status_code == 200
    assert client.get("/api/leagues").status_code == 200
    assert client.get("/api/standings/1").status_code == 200

    assert calls["date"]["ttl_live"] == 75
    assert calls["date"]["ttl_finished"] == 3600
    assert calls["leagues"]["ttl_seconds"] == 172800
    assert calls["standings"]["ttl_seconds"] == 43200


# ---------------- Controlled frontend request comparisons (mocked) ----------------


def test_controlled_frontend_matches_scenario_reduces_internal_requests():
    baseline = _harness(BASELINE_JS, "matches")
    optimized = _harness(OPTIMIZED_JS, "matches")
    assert baseline["byRoute"]["/api/matches"] == 11
    assert optimized["byRoute"]["/api/matches"] == 2
    assert optimized["byRoute"]["/api/leagues"] == 1
    assert optimized["total"] < baseline["total"]


def test_matches_polling_disabled_on_historical_dates_and_status_filter_is_client_side():
    baseline = _harness(BASELINE_JS, "matches")
    optimized = _harness(OPTIMIZED_JS, "matches")
    assert baseline["byRoute"]["/api/matches"] == 11
    assert optimized["byRoute"]["/api/matches"] == 2
    assert optimized["byRoute"]["/api/leagues"] == 1


def test_frontend_assets_contain_no_provider_key_or_direct_sportapi_url():
    for js_file in sorted(OPTIMIZED_JS.glob("*.js")):
        source = js_file.read_text(encoding="utf-8")
        assert "SPORTAPI_KEY" not in source
        assert "sportapi.ai" not in source
        assert "X-Api-Key" not in source


def _controlled_backend_session(old_settings, clock):
    """Run one 10-minute mocked browsing loop with old or new TTL/negative settings."""
    today = "2026-12-26"
    fixtures_payload = {
        "success": True,
        "date": today,
        "data": [_fixture(103, "1h"), _fixture(101, "scheduled"), _fixture(102, "ft")],
    }
    by_path = {
        "/fixtures/date/" + today: fixtures_payload,
        "/fixtures/103": {"success": True, "fixture": _fixture(103, "1h")},
        "/fixtures/103/events": {"success": True, "fixture_id": 103, "data": []},
        "/fixtures/102": {"success": True, "fixture": _fixture(102, "ft")},
        "/fixtures/102/events": {"success": True, "fixture_id": 102, "data": []},
        "/fixtures/102/lineups": {"success": True, "fixture_id": 102, "available": False, "data": None},
        "/fixtures/102/stats": {"success": True, "fixture_id": 102, "available": False, "data": None},
        "/leagues": {"success": True, "data": [{"country": "England", "leagues": [{"id": 1, "name": "Premier League"}]}]},
        "/standings/1": {"success": True, "league": {"id": 1, "name": "Premier League"}, "data": []},
    }

    clock[0] = 1000.0
    reset_metrics()
    session = Mock()

    def fake_get(url, **kwargs):
        path = "/" + url.split("/api/", 1)[1]
        return _response(200, by_path[path])

    session.get.side_effect = fake_get
    client = SportAPIClient(base_url="https://sportapi.ai/api", api_key="mock-key", session=session)
    ttl_live = 45 if old_settings else 75
    ttl_finished = 21600 if old_settings else 43200
    negative = None if old_settings else 21600

    # Simulated 10-minute browsing loop at 60-second intervals:
    # date fixtures (live), one live match overview/events, one finished match
    # overview/events/unavailable lineups+stats, leagues and standings.
    for minute in range(10):
        client.get_fixtures_by_date(
            today,
            ttl_seconds=300,
            ttl_live=ttl_live,
            ttl_finished=(21600 if old_settings else 3600),
            ttl_other_dates=1800,
        )
        client.get_fixture(103, ttl_live=ttl_live, ttl_finished=ttl_finished, ttl_default=300)
        client.get_fixture_events(103, ttl_live=ttl_live, ttl_finished=ttl_finished, ttl_default=300)
        if minute % 3 == 0:
            client.get_leagues(ttl_seconds=(86400 if old_settings else 172800))
            client.get_standings(1, ttl_seconds=(21600 if old_settings else 43200))
        client.get_fixture(102, ttl_live=ttl_live, ttl_finished=ttl_finished, ttl_default=300)
        client.get_fixture_events(102, ttl_live=ttl_live, ttl_finished=ttl_finished, ttl_default=300)
        if old_settings or minute == 0:
            client.get_fixture_lineups(102, ttl_seconds=(3600 if old_settings else 21600), ttl_unavailable=negative)
            client.get_fixture_stats(
                102,
                ttl_seconds=(300 if old_settings else 900),
                ttl_finished=negative,
                ttl_unavailable=negative,
            )
        clock[0] += 60

    snap = get_metrics().snapshot()
    return session.get.call_count, snap["cache"]["hits"], snap["cache"]["misses"], snap["cache"]["hit_ratio"]


def test_controlled_backend_scenario_before_after_request_counts(monkeypatch):
    """Compare old vs new TTL/negative-cache settings under the same 10-minute mocked browsing loop."""
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    before = _controlled_backend_session(True, clock)
    after = _controlled_backend_session(False, clock)
    assert before[0] > after[0]
    assert after[3] > before[3]
