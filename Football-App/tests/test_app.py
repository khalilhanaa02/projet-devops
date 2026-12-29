"""Foundation tests for the Football Center application."""

from app import create_app
from app.config import TestingConfig


def test_create_app_returns_flask_instance():
    """The application factory should create a configured Flask app."""
    app = create_app(TestingConfig)

    assert app is not None
    assert app.config["TESTING"] is True


def test_root_redirects_to_matches_page(client):
    """There is no home page: the root URL should send visitors to matches."""
    response = client.get("/")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/matches")


def test_matches_page_renders_brand(client):
    """The matches page should render successfully with the shared layout."""
    response = client.get("/matches")

    assert response.status_code == 200
    assert b"Football Center" in response.data
    assert b"Football Hub" not in response.data
    assert b"Matches" in response.data


def test_health_endpoint_returns_ok_json(client):
    """The health endpoint should return a simple healthy JSON response."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {"status": "ok", "service": "football-hub"}


def test_app_starts_without_sportapi_key(monkeypatch):
    """The app must start even when SPORTAPI_KEY is not configured."""
    monkeypatch.delenv("SPORTAPI_KEY", raising=False)

    app = create_app(TestingConfig)
    client = app.test_client()

    health_response = client.get("/health")
    matches_response = client.get("/matches")

    assert app.config["SPORTAPI_KEY"] == ""
    assert health_response.status_code == 200
    assert matches_response.status_code == 200
