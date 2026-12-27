"""Tests for internal API routes (mocked service layer)."""

from __future__ import annotations

import time
from unittest.mock import Mock

from app.services.metrics import get_metrics, reset_metrics
from app.services.sportapi import SportAPIError, build_client_from_config


def _mock_response(status_code, payload, headers=None):
    response = Mock()
    response.status_code = status_code
    response.headers = headers or {}
    response.json.return_value = payload
    return response


def _mock_client(monkeypatch, **methods):
    client = Mock()
    for name, value in methods.items():
        setattr(client, name, Mock(return_value=value))
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client)
    return client


def test_matches_requires_date(client):
    response = client.get("/api/matches")

    assert response.status_code == 400
    body = response.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "invalid_parameter"


def test_matches_rejects_invalid_date(client):
    response = client.get("/api/matches?date=2026-02-30")

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_parameter"


def test_matches_returns_filtered_data(app, monkeypatch):
    fixtures = [
        {
            "id": 1,
            "status": "FT",
            "competition": {"id": 24, "name": "Premier League"},
            "home_team": {"name": "Arsenal", "short_name": "ARS"},
            "away_team": {"name": "Chelsea", "short_name": "CHE"},
        },
        {
            "id": 2,
            "status": "Scheduled",
            "competition": {"id": 1, "name": "La Liga"},
            "home_team": {"name": "Barcelona", "short_name": "BAR"},
            "away_team": {"name": "Real Madrid", "short_name": "RMA"},
        },
    ]
    mock_client = _mock_client(monkeypatch, get_fixtures_by_date=fixtures)
    test_client = app.test_client()

    response = test_client.get("/api/matches?date=2026-10-10&league_id=24&status=FT&team=arsenal")

    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["count"] == 1
    assert body["data"][0]["id"] == 1
    mock_client.get_fixtures_by_date.assert_called_once()


def test_match_detail_api_routes_are_not_available(app, monkeypatch):
    _mock_client(monkeypatch)
    test_client = app.test_client()

    for path in (
        "/api/matches/99",
        "/api/matches/99/events",
        "/api/matches/99/lineups",
        "/api/matches/99/stats",
    ):
        response = test_client.get(path)
        assert response.status_code == 404
        assert response.get_json()["error"]["code"] == "not_found"


def test_leagues_route(app, monkeypatch):
    competitions = [{"key": "premier_league", "name": "Premier League", "matched": True, "provider_league": {"id": 24}}]
    _mock_client(monkeypatch, get_mvp_competitions=competitions)
    test_client = app.test_client()

    response = test_client.get("/api/leagues")

    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["data"][0]["provider_league"]["id"] == 24


def test_standings_route(app, monkeypatch):
    _mock_client(monkeypatch, get_standings={"league": {"id": 24}, "table": []})
    test_client = app.test_client()

    response = test_client.get("/api/standings/24")

    assert response.status_code == 200
    assert response.get_json()["data"]["league"]["id"] == 24


def test_provider_error_is_returned_as_json(app, monkeypatch):
    client = Mock()
    client.get_standings.side_effect = SportAPIError("Not found", status_code=404, code="not_found")
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client)
    test_client = app.test_client()

    response = test_client.get("/api/standings/999999")

    assert response.status_code == 404
    body = response.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "not_found"


def test_missing_api_key_error_is_returned_cleanly(app, monkeypatch):
    client = Mock()
    client.get_fixtures_by_date.side_effect = SportAPIError(
        "SportAPI key is not configured.", status_code=503, code="missing_api_key"
    )
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client)
    test_client = app.test_client()

    response = test_client.get("/api/matches?date=2026-10-10")

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "missing_api_key"


def test_invalid_league_id_param_returns_400(client):
    response = client.get("/api/matches?date=2026-10-10&league_id=abc")

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_parameter"


def test_429_backoff_persists_across_per_request_clients_and_expires(app, monkeypatch):
    reset_metrics()
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    app.config.update({"SPORTAPI_KEY": "test-key"})

    session = Mock()
    session.get.side_effect = [
        _mock_response(429, {"error": "rate limit"}, headers={"Retry-After": "120"}),
        _mock_response(200, {"success": True, "date": "2026-10-10", "data": []}),
    ]
    created_clients = []
    real_build = build_client_from_config

    def build_with_mock_session(config):
        client = real_build(config)
        client.session = session
        created_clients.append(client)
        return client

    monkeypatch.setattr("app.routes.api.build_client_from_config", build_with_mock_session)
    test_client = app.test_client()

    first = test_client.get("/api/matches?date=2026-10-10")
    assert first.status_code == 429
    assert first.get_json()["error"]["code"] == "rate_limited"
    assert session.get.call_count == 1
    assert len(created_clients) == 1

    # A second request builds a new client; the shared backoff still blocks it.
    second = test_client.get("/api/matches?date=2026-10-10")
    assert second.status_code == 429
    assert second.get_json()["error"]["code"] == "rate_limited"
    assert second.get_json()["error"]["details"]["cached_backoff"] is True
    assert session.get.call_count == 1
    assert len(created_clients) == 2
    assert created_clients[0] is not created_clients[1]
    assert get_metrics().snapshot()["rate_limit_backoff_hits"] == 1

    # Once Retry-After elapses, a new client may call the provider again.
    now[0] += 121
    third = test_client.get("/api/matches?date=2026-10-10")
    assert third.status_code == 200
    assert third.get_json()["data"] == []
    assert session.get.call_count == 2
    assert len(created_clients) == 3
