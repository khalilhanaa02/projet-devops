"""Tests for frontend pages and assets."""


def test_matches_page_returns_200(client):
    response = client.get("/matches")

    assert response.status_code == 200
    assert b"Matches" in response.data
    assert b'match-date' in response.data
    assert b'filter-league' in response.data
    assert b'filter-team' in response.data


def test_nav_has_no_home_link(client):
    response = client.get("/matches")

    assert response.status_code == 200
    html = response.data
    assert b">Home</a>" not in html
    assert b'href="/matches"' in html
    assert b'href="/leagues"' in html


def test_frontend_assets_are_served(client):
    js = client.get("/static/js/app.js")
    css = client.get("/static/css/matches.css")

    assert js.status_code == 200
    assert b"FootballHub" in js.data
    assert b"/api/matches" in js.data
    assert css.status_code == 200
    assert b".match-card" in css.data


def test_matches_page_uses_internal_api_contract(client):
    """The matches page should load the JS that calls internal API routes only."""
    response = client.get("/matches")

    assert response.status_code == 200
    assert b'/static/js/app.js' in response.data
    # No direct provider calls in rendered page.
    assert b"sportapi.ai" not in response.data.lower()


def test_home_and_match_detail_pages_are_not_available(client):
    """This edition intentionally omits the home and match detail pages."""
    match_page = client.get("/match/123")
    assert match_page.status_code == 404

    match_api = client.get("/api/matches/123")
    assert match_api.status_code == 404

    removed_js = client.get("/static/js/match.js")
    assert removed_js.status_code == 404


def test_match_cards_do_not_link_to_match_details(client):
    js = client.get("/static/js/app.js").data
    assert b"/match/" not in js
    assert b"View match details" not in js


def test_matches_js_uses_internal_api_and_safe_dom(client):
    js = client.get("/static/js/app.js")
    assert js.status_code == 200
    body = js.data
    assert b"/api/matches" in body
    assert b"fetchJson" in body
    assert b"sportapi.ai" not in body.lower()


def test_api_empty_state_contract(app, monkeypatch):
    """Frontend relies on this shape when there are no matches."""
    from app.services.sportapi import build_client_from_config

    class FakeClient:
        def get_fixtures_by_date(self, date_str, ttl_seconds, **kwargs):
            return []

    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: FakeClient())
    test_client = app.test_client()

    response = test_client.get("/api/matches?date=2026-10-10")

    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["data"] == []
    assert body["count"] == 0


def test_api_error_contract_for_missing_key(app, monkeypatch):
    """Frontend expects a clean JSON error when provider key is missing."""
    from app.services.sportapi import SportAPIError

    class FakeClient:
        def get_fixtures_by_date(self, date_str, ttl_seconds, **kwargs):
            raise SportAPIError("SportAPI key is not configured.", status_code=503, code="missing_api_key")

    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: FakeClient())
    test_client = app.test_client()

    response = test_client.get("/api/matches?date=2026-10-10")

    assert response.status_code == 503
    body = response.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "missing_api_key"
