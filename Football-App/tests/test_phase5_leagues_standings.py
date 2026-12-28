"""Phase 5 tests: leagues and standings (mocked)."""

from __future__ import annotations

from unittest.mock import Mock

from app.services.sportapi import SportAPIError


def _mock_client(monkeypatch, **methods):
    client = Mock()
    for name, value in methods.items():
        setattr(client, name, Mock(return_value=value))
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client)
    return client


def test_leagues_page_returns_200(client):
    response = client.get("/leagues")
    assert response.status_code == 200
    assert b"Leagues" in response.data
    assert b'id="leagues-root"' in response.data


def test_standings_page_returns_200_for_valid_id(client):
    response = client.get("/standings/24")
    assert response.status_code == 200
    assert b'id="standings-root"' in response.data
    assert b'data-league-id="24"' in response.data
    assert b"Back to leagues" in response.data


def test_standings_page_handles_invalid_id(client):
    response = client.get("/standings/0")
    assert response.status_code == 404
    assert b"Invalid league" in response.data


def test_nav_contains_leagues_link(client):
    response = client.get("/matches")
    assert b'href="/leagues"' in response.data
    assert b"Leagues" in response.data


def test_leagues_and_standings_assets_served(client):
    leagues_js = client.get("/static/js/leagues.js")
    standings_js = client.get("/static/js/standings.js")
    css = client.get("/static/css/standings.css")
    assert leagues_js.status_code == 200
    assert b"/api/leagues" in leagues_js.data
    assert b"textContent" in leagues_js.data
    assert b"innerHTML" not in leagues_js.data
    assert standings_js.status_code == 200
    assert b"/api/standings/" in standings_js.data
    assert b"textContent" in standings_js.data
    assert b"innerHTML" not in standings_js.data
    assert css.status_code == 200


def test_api_leagues_returns_mvp_competitions(app, monkeypatch):
    payload = [
        {"key": "premier_league", "name": "Premier League", "matched": True, "provider_league": {"id": 24, "name": "Premier League", "country": "England", "geo": "GB-ENG"}},
        {"key": "la_liga", "name": "La Liga", "matched": True, "provider_league": {"id": 1, "name": "Spanish La Liga", "country": "Spain", "geo": "ES"}},
        {"key": "serie_a", "name": "Serie A", "matched": True, "provider_league": {"id": 3, "name": "Italian Serie A", "country": "Italy", "geo": "IT"}},
        {"key": "bundesliga", "name": "Bundesliga", "matched": True, "provider_league": {"id": 2, "name": "German Bundesliga", "country": "Germany", "geo": "DE"}},
        {"key": "ligue_1", "name": "Ligue 1", "matched": True, "provider_league": {"id": 9, "name": "French Ligue 1", "country": "France", "geo": "FR"}},
        {"key": "uefa_champions_league", "name": "UEFA Champions League", "matched": True, "provider_league": {"id": 18, "name": "UEFA Champions League", "country": "Europe", "geo": "EU"}},
    ]
    _mock_client(monkeypatch, get_mvp_competitions=payload)
    resp = app.test_client().get("/api/leagues")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert len(body["data"]) == 6
    assert [x["key"] for x in body["data"]] == [
        "premier_league", "la_liga", "serie_a", "bundesliga", "ligue_1", "uefa_champions_league"
    ]


def test_api_leagues_handles_missing_competition(app, monkeypatch):
    payload = [
        {"key": "premier_league", "name": "Premier League", "matched": True, "provider_league": {"id": 24, "name": "Premier League", "country": "England", "geo": "GB-ENG"}},
        {"key": "la_liga", "name": "La Liga", "matched": False, "provider_league": None, "reason": "No confident provider match found.", "candidates": []},
    ]
    _mock_client(monkeypatch, get_mvp_competitions=payload)
    resp = app.test_client().get("/api/leagues")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["data"][1]["matched"] is False
    assert body["data"][1]["provider_league"] is None


def test_api_leagues_provider_error(app, monkeypatch):
    client = Mock()
    client.get_mvp_competitions.side_effect = SportAPIError("Rate limited", status_code=429, code="rate_limited")
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client)
    resp = app.test_client().get("/api/leagues")
    assert resp.status_code == 429
    assert resp.get_json()["error"]["code"] == "rate_limited"


def test_api_standings_normal_table(app, monkeypatch):
    payload = {
        "league": {"id": 24, "name": "Premier League", "slug": "premier-league", "zone": "England", "geo": "GB-ENG"},
        "season": "2026/27",
        "stage": None,
        "format": "league",
        "table": [
            {"position": 1, "team": {"id": 1, "name": "Arsenal", "short_name": "ARS", "slug": "arsenal", "logo": None, "logo_url": None}, "played": 10, "won": 8, "draw": 1, "lost": 1, "goals_for": 20, "goals_against": 5, "goal_difference": 15, "points": 25, "form": [], "group": None},
        ],
        "groups": [],
    }
    _mock_client(monkeypatch, get_standings=payload)
    resp = app.test_client().get("/api/standings/24")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["league"]["name"] == "Premier League"
    assert body["data"]["table"][0]["team"]["name"] == "Arsenal"


def test_api_standings_grouped(app, monkeypatch):
    payload = {
        "league": {"id": 999, "name": "Cup", "slug": "cup", "zone": "Europe", "geo": "EU"},
        "season": "2026",
        "stage": "Group stage",
        "format": "cup",
        "table": [],
        "groups": [
            {"name": "Group A", "data": [{"position": 1, "team": {"name": "Team A"}, "played": 3, "won": 2, "draw": 1, "lost": 0, "goals_for": 5, "goals_against": 1, "goal_difference": 4, "points": 7}]},
            {"name": "Group B", "data": [{"position": 1, "team": {"name": "Team B"}, "played": 3, "won": 1, "draw": 2, "lost": 0, "goals_for": 3, "goals_against": 2, "goal_difference": 1, "points": 5}]},
        ],
    }
    _mock_client(monkeypatch, get_standings=payload)
    resp = app.test_client().get("/api/standings/999")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["format"] == "cup"
    assert len(data["groups"]) == 2
    assert data["groups"][0]["name"] == "Group A"


def test_api_standings_empty(app, monkeypatch):
    payload = {
        "league": {"id": 24, "name": "Premier League", "slug": "premier-league", "zone": "England", "geo": "GB-ENG"},
        "season": "2026/27",
        "stage": None,
        "format": "league",
        "table": [],
        "groups": [],
    }
    _mock_client(monkeypatch, get_standings=payload)
    resp = app.test_client().get("/api/standings/24")
    assert resp.status_code == 200
    assert resp.get_json()["data"]["table"] == []


def test_api_standings_provider_error(app, monkeypatch):
    client = Mock()
    client.get_standings.side_effect = SportAPIError("Not found", status_code=404, code="not_found")
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client)
    resp = app.test_client().get("/api/standings/99999")
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "not_found"


def test_api_standings_missing_optional_fields_safe(app, monkeypatch):
    payload = {
        "league": {"id": 24, "name": "Premier League", "slug": None, "zone": None, "geo": None},
        "season": None,
        "stage": None,
        "format": None,
        "table": [
            {"position": None, "team": {"id": None, "name": "Team X", "short_name": None, "slug": None, "logo": None, "logo_url": None}, "played": None, "won": None, "draw": None, "lost": None, "goals_for": None, "goals_against": None, "goal_difference": None, "points": None, "form": [], "group": None},
        ],
        "groups": [],
    }
    _mock_client(monkeypatch, get_standings=payload)
    resp = app.test_client().get("/api/standings/24")
    assert resp.status_code == 200
    row = resp.get_json()["data"]["table"][0]
    assert row["team"]["name"] == "Team X"
    assert row["points"] is None
