"""Tests for the SportAPI service layer (mocked HTTP)."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
import requests

from app.services.cache import TTLCache
from app.services.sportapi import SportAPIClient, SportAPIError


def _response(status_code=200, payload=None, headers=None, json_error=None):
    resp = Mock()
    resp.status_code = status_code
    resp.headers = headers or {}
    if json_error is not None:
        resp.json.side_effect = json_error
    else:
        resp.json.return_value = payload
    return resp


def _client(payload=None, status_code=200, headers=None, json_error=None, api_key="test-key"):
    session = Mock()
    session.get.return_value = _response(status_code=status_code, payload=payload, headers=headers, json_error=json_error)
    client = SportAPIClient(
        base_url="https://sportapi.ai/api",
        api_key=api_key,
        timeout_seconds=7,
        cache=TTLCache(),
        session=session,
    )
    return client, session


def test_request_sends_api_key_header_and_timeout():
    payload = {"success": True, "date": "2026-12-26", "data": []}
    client, session = _client(payload=payload)

    client.get_fixtures_by_date("2026-12-26", ttl_seconds=300)

    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert args[0] == "https://sportapi.ai/api/fixtures/date/2026-12-26"
    assert kwargs["headers"]["X-Api-Key"] == "test-key"
    assert kwargs["timeout"] == 7


def test_get_fixtures_parses_and_normalizes_fields():
    payload = {
        "success": True,
        "date": "2026-10-10",
        "data": [
            {
                "id": 13596176,
                "home_id": 311,
                "away_id": 352,
                "date": "2026-10-10",
                "datetime": "2026-10-10 13:30:00",
                "kickoff_utc": "2026-10-10T11:30:00Z",
                "home_score": 2,
                "away_score": 1,
                "status": "FT",
                "minute": None,
                "league_id": 24,
                "league_name": "Premier League",
                "home_team": "Arsenal",
                "away_team": "Leeds United",
                "home_logo": "espn-359.png",
                "away_logo": "",
            }
        ],
    }
    client, _ = _client(payload=payload)

    fixtures = client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert len(fixtures) == 1
    item = fixtures[0]
    assert item["id"] == 13596176
    assert item["home_team"]["name"] == "Arsenal"
    assert item["away_team"]["name"] == "Leeds United"
    assert item["score"]["home"] == 2
    assert item["score"]["away"] == 1
    assert item["competition"]["id"] == 24
    assert item["competition"]["name"] == "Premier League"
    assert item["kickoff_utc"] == "2026-10-10T11:30:00Z"
    assert item["datetime_local"] == "2026-10-10 13:30:00"
    assert item["status"] == "FT"
    # Filename is preserved but not exposed as a fabricated public URL.
    assert item["home_team"]["logo"] == "espn-359.png"
    assert item["home_team"]["logo_url"] is None
    assert item["away_team"]["logo"] is None


def test_optional_null_fixture_fields_do_not_crash():
    payload = {
        "success": True,
        "date": "2026-10-10",
        "data": [
            {
                "id": 1,
                "home_id": None,
                "away_id": None,
                "date": None,
                "datetime": None,
                "kickoff_utc": None,
                "home_score": None,
                "away_score": None,
                "status": None,
                "minute": None,
                "league_id": None,
                "league_name": None,
                "home_team": None,
                "away_team": None,
                "home_logo": None,
                "away_logo": None,
            }
        ],
    }
    client, _ = _client(payload=payload)

    fixtures = client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert fixtures[0]["id"] == 1
    assert fixtures[0]["score"]["home"] is None
    assert fixtures[0]["home_team"]["name"] is None
    assert fixtures[0]["competition"]["id"] is None


def test_get_fixture_details():
    payload = {
        "success": True,
        "fixture": {
            "id": 13596176,
            "home_team": "Arsenal",
            "away_team": "Leeds United",
            "home_score": 2,
            "away_score": 1,
            "status": "FT",
            "league_id": 24,
            "league_name": "Premier League",
            "kickoff_utc": "2026-10-10T11:30:00Z",
        },
    }
    client, _ = _client(payload=payload)

    fixture = client.get_fixture(13596176, ttl_live=30, ttl_finished=3600, ttl_default=300)

    assert fixture["id"] == 13596176
    assert fixture["status"] == "FT"


def test_get_fixture_events_parses_events():
    payload = {
        "success": True,
        "fixture_id": 13596176,
        "data": [
            {"id": 1, "event_type": "goal", "team_side": "away", "player_name": "J. Justin", "minute": "55'", "extra_info": "Goal"},
            {"id": 2, "event_type": "yellow_card", "team_side": "home", "player_name": "D. Rice", "minute": "36'", "extra_info": None},
        ],
    }
    client, _ = _client(payload=payload)

    result = client.get_fixture_events(13596176, ttl_live=30, ttl_finished=3600, ttl_default=300)

    assert result["fixture_id"] == 13596176
    assert len(result["events"]) == 2
    assert result["events"][0]["type"] == "goal"
    assert result["events"][0]["player_name"] == "J. Justin"
    assert result["events"][1]["type"] == "yellow_card"


def test_get_fixture_lineups_parses_and_handles_unavailable():
    payload = {
        "success": True,
        "fixture_id": 13596176,
        "available": False,
        "data": {"home": {"starters": [], "subs": []}, "away": {"starters": [], "subs": []}},
    }
    client, _ = _client(payload=payload)

    result = client.get_fixture_lineups(13596176, ttl_seconds=3600)

    assert result["fixture_id"] == 13596176
    assert result["available"] is False
    assert result["home"]["starters"] == []
    assert result["away"]["subs"] == []


def test_get_fixture_lineups_parses_players():
    payload = {
        "success": True,
        "fixture_id": 13596176,
        "available": True,
        "data": {
            "home": {
                "starters": [
                    {"name": "David Raya", "position": "Goalkeeper", "shirt": 1, "is_captain": False, "mins_played": 90}
                ],
                "subs": [
                    {"name": "P. Hincapie", "position": "Substitute", "shirt": 5, "is_captain": False, "mins_played": 8}
                ],
            },
            "away": {"starters": [], "subs": []},
        },
    }
    client, _ = _client(payload=payload)

    result = client.get_fixture_lineups(13596176, ttl_seconds=3600)

    assert result["available"] is True
    player = result["home"]["starters"][0]
    assert player["name"] == "David Raya"
    assert player["shirt_number"] == 1
    assert player["minutes_played"] == 90


def test_get_standings_parses_table():
    payload = {
        "success": True,
        "league": {"id": 24, "name": "Premier League", "slug": "premier-league", "zone": "England", "geo": "GB-ENG"},
        "season": "2026/27",
        "data": [
            {
                "position": 1,
                "team": {"id": 324, "name": "Manchester City", "short_name": "Man City", "slug": "manchester-city", "logo": "espn-382.png"},
                "played": 5,
                "won": 5,
                "draw": 0,
                "lost": 0,
                "goals_for": 13,
                "goals_against": 5,
                "goal_difference": 8,
                "points": 15,
                "form": [],
            }
        ],
        "groups": [],
    }
    client, _ = _client(payload=payload)

    result = client.get_standings(24, ttl_seconds=3600)

    assert result["league"]["name"] == "Premier League"
    assert result["season"] == "2026/27"
    assert result["table"][0]["team"]["name"] == "Manchester City"
    assert result["table"][0]["points"] == 15


def test_missing_api_key_raises_clear_error():
    client = SportAPIClient(base_url="https://sportapi.ai/api", api_key="", timeout_seconds=5, cache=TTLCache(), session=Mock())

    with pytest.raises(SportAPIError) as exc:
        client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert exc.value.status_code == 503
    assert exc.value.code == "missing_api_key"


def test_timeout_is_handled():
    session = Mock()
    session.get.side_effect = requests.Timeout("timed out")
    client = SportAPIClient(base_url="https://sportapi.ai/api", api_key="k", timeout_seconds=5, cache=TTLCache(), session=session)

    with pytest.raises(SportAPIError) as exc:
        client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert exc.value.status_code == 504
    assert exc.value.code == "provider_timeout"


@pytest.mark.parametrize(
    "status,expected_code,expected_status",
    [
        (401, "provider_unauthorized", 502),
        (403, "provider_forbidden", 502),
        (404, "not_found", 404),
        (429, "rate_limited", 429),
        (500, "provider_upstream_error", 502),
    ],
)
def test_http_errors_are_mapped(status, expected_code, expected_status):
    client, _ = _client(payload={"error": "x"}, status_code=status, headers={"Retry-After": "30"} if status == 429 else {})

    with pytest.raises(SportAPIError) as exc:
        client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert exc.value.code == expected_code
    assert exc.value.status_code == expected_status
    if status == 429:
        assert exc.value.details.get("retry_after") == "30"


def test_invalid_json_is_handled():
    client, _ = _client(payload=None, json_error=ValueError("bad json"))

    with pytest.raises(SportAPIError) as exc:
        client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert exc.value.code == "invalid_provider_response"


def test_cache_prevents_repeated_requests():
    payload = {"success": True, "date": "2026-10-10", "data": []}
    client, session = _client(payload=payload)

    client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)
    client.get_fixtures_by_date("2026-10-10", ttl_seconds=300)

    assert session.get.call_count == 1


def test_get_leagues_flattens_grouped_real_shape(monkeypatch):
    # Real API returns leagues grouped by country (verified during live check).
    payload = {
        "success": True,
        "data": [
            {
                "country": "Spain",
                "geo": "ES",
                "leagues": [
                    {"id": 1, "name": "Spanish La Liga", "geo": "ES", "domestic": 1, "has_standings": True, "has_fixtures": True},
                    {"id": 68102, "name": "Spanish La Liga 2", "geo": "ES", "domestic": 1, "has_standings": True, "has_fixtures": True},
                ],
            },
            {
                "country": "England",
                "geo": "GB-ENG",
                "leagues": [
                    {"id": 24, "name": "Premier League", "geo": "GB-ENG", "domestic": 1, "has_standings": True, "has_fixtures": True},
                ],
            },
        ],
    }
    client, _ = _client(payload=payload)

    leagues = client.get_leagues(ttl_seconds=60)

    assert len(leagues) == 3
    assert leagues[0]["name"] == "Spanish La Liga"
    assert leagues[0]["country"] == "Spain"


def test_mvp_competitions_prefers_top_flight_over_second_division(monkeypatch):
    # Regression: real API includes "Spanish La Liga 2"; must not beat "Spanish La Liga".
    payload = {
        "success": True,
        "data": [
            {"country": "Spain", "geo": "ES", "leagues": [
                {"id": 68102, "name": "Spanish La Liga 2", "geo": "ES", "domestic": 1},
                {"id": 1, "name": "Spanish La Liga", "geo": "ES", "domestic": 1},
            ]},
            {"country": "England", "geo": "GB-ENG", "leagues": [{"id": 24, "name": "Premier League", "geo": "GB-ENG", "domestic": 1}]},
            {"country": "Italy", "geo": "IT", "leagues": [{"id": 3, "name": "Italian Serie A", "geo": "IT", "domestic": 1}]},
            {"country": "Germany", "geo": "DE", "leagues": [{"id": 2, "name": "German Bundesliga", "geo": "DE", "domestic": 1}]},
            {"country": "France", "geo": "FR", "leagues": [{"id": 9, "name": "French Ligue 1", "geo": "FR", "domestic": 1}]},
            {"country": "Europe", "geo": "EU", "leagues": [{"id": 18, "name": "UEFA Champions League", "geo": "EU", "domestic": 0}]},
        ],
    }
    client, _ = _client(payload=payload)

    mvp = client.get_mvp_competitions(ttl_seconds=60)
    by_key = {item["key"]: item for item in mvp}

    assert by_key["la_liga"]["matched"] is True
    assert by_key["la_liga"]["provider_league"]["id"] == 1
    assert by_key["la_liga"]["provider_league"]["name"] == "Spanish La Liga"

