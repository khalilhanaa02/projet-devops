"""Team logo proxy tests: official /teams/{id}/logo endpoint, cache, errors, frontend.

All provider calls are mocked; none consume the user's SportAPI.ai quota.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import time
from threading import Event
from unittest.mock import Mock

import pytest
import requests

from app.config import TestingConfig
from app.services.metrics import get_metrics, normalize_endpoint, reset_metrics
from app.services.sportapi import build_client_from_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOGO_HARNESS = PROJECT_ROOT / "tests" / "logo_frontend_harness.js"
FRONTEND_HARNESS = PROJECT_ROOT / "tests" / "frontend_harness.js"
OPTIMIZED_JS = PROJECT_ROOT / "app" / "static" / "js"

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"fake-image-bytes" * 10
SVG_BYTES = b'<?xml version="1.0" encoding="UTF-8"?><svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><circle cx="12" cy="12" r="10"/></svg>'


def _image_response(
    status_code: int = 200,
    content: bytes = PNG_BYTES,
    content_type: str = "image/png",
    headers: dict | None = None,
):
    resp = Mock()
    resp.status_code = status_code
    resp.content = content
    resp.headers = {"Content-Type": content_type}
    if headers:
        resp.headers.update(headers)
    resp.json.return_value = {"error": "provider error"}
    return resp


def _app_with_session(monkeypatch, session, *, api_key="test-secret-key"):
    from app import create_app

    monkeypatch.setenv("SPORTAPI_KEY", api_key)
    app = create_app(TestingConfig)
    app.config.update({"TESTING": True, "SPORTAPI_KEY": api_key})

    client_obj = build_client_from_config(app.config)
    client_obj.session = session
    monkeypatch.setattr("app.routes.api.build_client_from_config", lambda config: client_obj)
    return app, app.test_client()


def _last_call(session):
    return session.get.call_args


# ---------------- Backend proxy ----------------


def test_successful_png_proxy_response_and_headers(monkeypatch):
    reset_metrics()
    session = Mock()
    session.get.return_value = _image_response(
        200, PNG_BYTES, "image/png; charset=binary", {"ETag": '"logo-311"'}
    )
    app, client = _app_with_session(monkeypatch, session)

    response = client.get("/api/teams/311/logo")
    assert response.status_code == 200
    assert response.data == PNG_BYTES
    assert response.headers["Content-Type"].startswith("image/png")
    assert response.headers["Cache-Control"] == "public, max-age=86400"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["ETag"] == '"logo-311"'

    args, kwargs = _last_call(session)
    assert args[0] == "https://sportapi.ai/api/teams/311/logo"
    assert kwargs["headers"]["X-Api-Key"] == "test-secret-key"
    assert "image/png" in kwargs["headers"]["Accept"]
    assert kwargs["timeout"] == app.config["SPORTAPI_TIMEOUT_SECONDS"]
    assert session.get.call_count == 1

    snap = get_metrics().snapshot()
    assert snap["provider_requests_by_endpoint"] == {"/teams/:id/logo": 1}
    assert snap["provider_errors_total"] == 0
    assert "test-secret-key" not in json.dumps(snap)


def test_successful_svg_response_when_confirmed(monkeypatch):
    session = Mock()
    session.get.return_value = _image_response(200, SVG_BYTES, "image/svg+xml")
    _, client = _app_with_session(monkeypatch, session)

    response = client.get("/api/teams/311/logo")
    assert response.status_code == 200
    assert response.data == SVG_BYTES
    assert response.headers["Content-Type"].startswith("image/svg+xml")


def test_invalid_team_ids_make_no_provider_call(monkeypatch):
    session = Mock()
    _, client = _app_with_session(monkeypatch, session)

    zero = client.get("/api/teams/0/logo")
    assert zero.status_code == 400
    assert zero.get_json()["error"]["code"] == "invalid_parameter"
    for path in ("/api/teams/abc/logo", "/api/teams/-5/logo", "/api/teams/1.5/logo"):
        resp = client.get(path)
        assert resp.status_code == 404
        assert resp.get_json()["error"]["code"] == "not_found"
    assert session.get.call_count == 0


def test_missing_api_key_makes_no_provider_call(monkeypatch):
    monkeypatch.delenv("SPORTAPI_KEY", raising=False)
    from app import create_app

    app = create_app(TestingConfig)
    app.config.update({"TESTING": True, "SPORTAPI_KEY": ""})
    session = Mock()
    original = build_client_from_config

    def _patched(config, *args, **kwargs):
        client_obj = original(config, *args, **kwargs)
        client_obj.session = session
        return client_obj

    monkeypatch.setattr("app.routes.api.build_client_from_config", _patched)
    response = app.test_client().get("/api/teams/311/logo")
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "missing_api_key"
    assert response.headers["Cache-Control"] == "no-store"
    assert session.get.call_count == 0


@pytest.mark.parametrize(
    "exc,expected_status,expected_code",
    [
        (requests.Timeout("timed out"), 504, "provider_timeout"),
        (requests.ConnectionError("offline"), 502, "provider_unreachable"),
    ],
)
def test_upstream_network_errors_are_handled_and_not_cached(monkeypatch, exc, expected_status, expected_code):
    session = Mock()
    session.get.side_effect = exc
    _, client = _app_with_session(monkeypatch, session)

    first = client.get("/api/teams/311/logo")
    second = client.get("/api/teams/311/logo")
    for resp in (first, second):
        assert resp.status_code == expected_status
        assert resp.get_json()["error"]["code"] == expected_code
        assert resp.headers["Cache-Control"] == "no-store"
    assert session.get.call_count == 2


@pytest.mark.parametrize(
    "status,expected_status,expected_code",
    [
        (401, 502, "provider_unauthorized"),
        (403, 502, "provider_forbidden"),
        (500, 502, "provider_upstream_error"),
        (502, 502, "provider_upstream_error"),
    ],
)
def test_upstream_http_errors_are_generic_and_not_cached(monkeypatch, status, expected_status, expected_code):
    session = Mock()
    session.get.return_value = _image_response(status, b"upstream error body", "text/html")
    _, client = _app_with_session(monkeypatch, session)

    first = client.get("/api/teams/311/logo")
    second = client.get("/api/teams/311/logo")
    for resp in (first, second):
        assert resp.status_code == expected_status
        assert resp.get_json()["error"]["code"] == expected_code
        assert "test-secret-key" not in resp.get_data(as_text=True)
        assert resp.headers["Cache-Control"] == "no-store"
    assert session.get.call_count == 2


def test_429_backoff_blocks_followup_logo_request(monkeypatch):
    session = Mock()
    session.get.return_value = _image_response(429, b"{}", "application/json", {"Retry-After": "120"})
    _, client = _app_with_session(monkeypatch, session)

    first = client.get("/api/teams/311/logo")
    second = client.get("/api/teams/311/logo")
    assert first.status_code == 429
    assert second.status_code == 429
    assert first.get_json()["error"]["code"] == "rate_limited"
    assert get_metrics().snapshot()["rate_limit_backoff_hits"] == 1
    assert session.get.call_count == 1


def test_429_backoff_persists_across_logo_requests_with_new_clients(app, monkeypatch):
    reset_metrics()
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    app.config.update({"SPORTAPI_KEY": "test-secret-key"})

    session = Mock()
    session.get.side_effect = [
        _image_response(429, b"{}", "application/json", {"Retry-After": "120"}),
        _image_response(200, PNG_BYTES, "image/png"),
    ]
    created_clients = []
    real_build = build_client_from_config

    def build_with_mock_session(config):
        client_obj = real_build(config)
        client_obj.session = session
        created_clients.append(client_obj)
        return client_obj

    monkeypatch.setattr("app.routes.api.build_client_from_config", build_with_mock_session)
    client = app.test_client()

    first = client.get("/api/teams/311/logo")
    assert first.status_code == 429
    assert session.get.call_count == 1

    second = client.get("/api/teams/311/logo")
    assert second.status_code == 429
    assert second.get_json()["error"]["details"]["cached_backoff"] is True
    assert session.get.call_count == 1
    assert len(created_clients) == 2
    assert created_clients[0] is not created_clients[1]

    now[0] += 121
    third = client.get("/api/teams/311/logo")
    assert third.status_code == 200
    assert third.data == PNG_BYTES
    assert session.get.call_count == 2
    assert len(created_clients) == 3


@pytest.mark.parametrize(
    "content,content_type",
    [
        (b"<html>not a logo</html>", "text/html"),
        (PNG_BYTES, "application/json"),
        (b"<html>not a logo</html>", "image/png"),
        (b"", "image/png"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"<svg><script>alert(1)</script></svg>", "image/svg+xml"),
        (b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>', "image/svg+xml"),
        (b"x" * (1024 * 1024 + 1), "image/png"),
    ],
    ids=[
        "html-as-text",
        "png-as-json",
        "html-as-png",
        "empty-as-png",
        "png-header-only",
        "svg-with-script",
        "svg-with-onload",
        "oversized-payload",
    ],
)
def test_invalid_upstream_content_type_or_bytes_rejected(monkeypatch, content, content_type):
    session = Mock()
    session.get.return_value = _image_response(200, content, content_type)
    _, client = _app_with_session(monkeypatch, session)

    first = client.get("/api/teams/311/logo")
    second = client.get("/api/teams/311/logo")
    for resp in (first, second):
        assert resp.status_code == 502
        assert resp.get_json()["error"]["code"] == "invalid_provider_response"
        assert resp.headers["Cache-Control"] == "no-store"
    assert session.get.call_count == 2


def test_cache_hit_etag_revalidation_and_expiration(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.services.cache.time.monotonic", lambda: now[0])
    session = Mock()
    session.get.return_value = _image_response(200, PNG_BYTES, "image/png", {"ETag": '"arsenal-311"'})
    _, client = _app_with_session(monkeypatch, session)

    first = client.get("/api/teams/311/logo")
    second = client.get("/api/teams/311/logo")
    revalidated = client.get("/api/teams/311/logo", headers={"If-None-Match": '"arsenal-311"'})
    assert first.status_code == second.status_code == 200
    assert first.data == second.data == PNG_BYTES
    assert revalidated.status_code == 304
    assert revalidated.headers["ETag"] == '"arsenal-311"'
    assert session.get.call_count == 1

    now[0] += 604801
    third = client.get("/api/teams/311/logo")
    assert third.status_code == 200
    assert third.data == PNG_BYTES
    assert session.get.call_count == 2


def test_missing_404_logo_is_negatively_cached(monkeypatch):
    session = Mock()
    session.get.return_value = _image_response(404, b"not found", "application/json")
    _, client = _app_with_session(monkeypatch, session)

    first = client.get("/api/teams/999999/logo")
    second = client.get("/api/teams/999999/logo")
    other = client.get("/api/teams/311/logo")

    assert first.status_code == second.status_code == 404
    assert first.get_json()["error"]["code"] == "logo_not_found"
    assert first.headers["Cache-Control"] == "no-store"
    assert other.status_code == 404
    assert session.get.call_count == 2  # one 999999 miss + one 311 miss
    assert session.get.call_args_list[0].args[0].endswith("/teams/999999/logo")
    assert session.get.call_args_list[1].args[0].endswith("/teams/311/logo")


def test_concurrent_identical_logo_requests_coalesced(monkeypatch):
    reset_metrics()
    started = Event()
    release = Event()

    def slow_get(url, **kwargs):
        started.set()
        release.wait(timeout=5)
        return _image_response(200, PNG_BYTES, "image/png", {"ETag": '"shared"'})

    session = Mock()
    session.get.side_effect = slow_get
    _, client = _app_with_session(monkeypatch, session)

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(client.get, "/api/teams/311/logo") for _ in range(6)]
        assert started.wait(timeout=5)
        release.set()
        responses = [f.result() for f in futures]

    assert len(responses) == 6
    assert all(r.status_code == 200 and r.data == PNG_BYTES for r in responses)
    assert session.get.call_count == 1
    snap = get_metrics().snapshot()
    assert snap["cache"]["coalesced"] >= 5
    assert snap["provider_requests_by_endpoint"] == {"/teams/:id/logo": 1}


def test_304_without_cached_entry_is_rejected(monkeypatch):
    session = Mock()
    session.get.return_value = _image_response(304, b"", "image/png")
    _, client = _app_with_session(monkeypatch, session)

    response = client.get("/api/teams/311/logo")
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "invalid_provider_response"


def test_normalize_endpoint_hides_team_ids():
    assert normalize_endpoint("/teams/311/logo") == "/teams/:id/logo"


# ---------------- Frontend integration ----------------


def _logo_harness():
    proc = subprocess.run(
        ["node", str(LOGO_HARNESS), str(OPTIMIZED_JS)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def test_frontend_logo_url_generation_and_accessible_alt():
    data = _logo_harness()
    assert data["app_with_id"] == {
        "has_internal_url": True,
        "has_alt": True,
        "has_onerror": True,
        "has_fallback": True,
        "no_external_host": True,
    }
    assert data["app_without_id"] == {"no_image": True, "initials": True, "no_filename_url": True}
    assert data["app_fallback"] == {"img_hidden": True, "fallback_shown": True}
    assert data["standings"]["url"] == "/api/teams/311/logo"
    assert data["standings"]["url_without_id"] is None
    assert data["standings"]["img_count"] == 1
    assert data["standings"]["src"] == "/api/teams/311/logo"
    assert data["standings"]["alt"] == "Arsenal logo"
    assert data["standings"]["lazy"] == "lazy"
    assert data["standings_fallback"] == {"img_count": 0, "fallbacks": ["AR", "UF"]}


def test_frontend_assets_have_no_key_or_direct_provider_urls():
    for path in sorted((PROJECT_ROOT / "app" / "static").rglob("*")):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "SPORTAPI_KEY" not in text, path
            assert "sportapi.ai" not in text, path
            assert "X-Api-Key" not in text, path


def test_phase6_polling_request_counts_unchanged_by_logo_fix():
    """Logos use <img> elements, not additional JSON fetch polling."""
    def harness(scenario):
        proc = subprocess.run(
            ["node", str(FRONTEND_HARNESS), str(OPTIMIZED_JS), scenario],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(proc.stdout)["total"]

    assert harness("matches") == 3
