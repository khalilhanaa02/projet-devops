"""Internal JSON and operational routes."""

from __future__ import annotations

from datetime import datetime

from flask import Blueprint, current_app, jsonify, make_response, request

from app.services.sportapi import SportAPIError, build_client_from_config

api_bp = Blueprint("api", __name__)


def _error_response(code: str, message: str, status_code: int, details: dict | None = None):
    payload = {"success": False, "error": {"code": code, "message": message}}
    if details:
        payload["error"]["details"] = details
    return jsonify(payload), status_code


@api_bp.app_errorhandler(SportAPIError)
def handle_sportapi_error(error: SportAPIError):
    """Return normalized provider/config errors as JSON."""
    return jsonify(error.to_dict()), error.status_code


@api_bp.app_errorhandler(404)
def handle_not_found(error):
    """Return JSON 404 for unknown API routes."""
    if request.path.startswith("/api/"):
        return _error_response("not_found", "The requested resource was not found.", 404)
    return error


@api_bp.app_errorhandler(400)
def handle_bad_request(error):
    """Return JSON 400 for malformed API requests."""
    if request.path.startswith("/api/"):
        return _error_response("bad_request", "The request was invalid.", 400)
    return error


@api_bp.get("/health")
def health():
    """Report basic application health without calling external services."""
    return jsonify({"status": "ok", "service": "football-hub"})


def _get_client():
    return build_client_from_config(current_app.config)


def _parse_date(value: str | None) -> str:
    if not value:
        raise ValueError("Missing date parameter.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Date must be a valid calendar date in YYYY-MM-DD format.") from exc
    return parsed.date().isoformat()


def _parse_optional_int(name: str, raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer.") from exc


@api_bp.get("/api/matches")
def get_matches():
    """Return fixtures for a date with optional local filters."""
    date_raw = request.args.get("date")
    try:
        date_str = _parse_date(date_raw)
    except ValueError as exc:
        return _error_response("invalid_parameter", str(exc), 400, {"parameter": "date"})

    try:
        league_id = _parse_optional_int("league_id", request.args.get("league_id"))
    except ValueError as exc:
        return _error_response("invalid_parameter", str(exc), 400, {"parameter": "league_id"})

    status_filter = (request.args.get("status") or "").strip().lower() or None
    team_filter = (request.args.get("team") or "").strip().lower() or None

    client = _get_client()
    fixtures = client.get_fixtures_by_date(
        date_str,
        ttl_seconds=int(current_app.config.get("CACHE_TTL_FIXTURES", 300)),
        ttl_live=int(current_app.config.get("CACHE_TTL_FIXTURES_LIVE", 75)),
        ttl_finished=int(current_app.config.get("CACHE_TTL_FIXTURES_FINISHED", 3600)),
        ttl_other_dates=int(current_app.config.get("CACHE_TTL_FIXTURES_OTHER_DATES", 1800)),
    )

    filtered = fixtures
    if league_id is not None:
        filtered = [f for f in filtered if (f.get("competition") or {}).get("id") == league_id]
    if status_filter:
        filtered = [f for f in filtered if (f.get("status") or "").strip().lower() == status_filter]
    if team_filter:
        def _team_matches(fixture: dict) -> bool:
            home = (fixture.get("home_team") or {}).get("name") or ""
            away = (fixture.get("away_team") or {}).get("name") or ""
            home_short = (fixture.get("home_team") or {}).get("short_name") or ""
            away_short = (fixture.get("away_team") or {}).get("short_name") or ""
            haystack = " ".join([home, away, home_short, away_short]).lower()
            return team_filter in haystack

        filtered = [f for f in filtered if _team_matches(f)]

    return jsonify(
        {
            "success": True,
            "date": date_str,
            "count": len(filtered),
            "filters": {
                "league_id": league_id,
                "status": request.args.get("status") or None,
                "team": request.args.get("team") or None,
            },
            "data": filtered,
        }
    )


@api_bp.get("/api/leagues")
def get_leagues():
    """Return MVP competitions resolved from the provider league list."""
    client = _get_client()
    competitions = client.get_mvp_competitions(
        ttl_seconds=int(current_app.config.get("CACHE_TTL_LEAGUES", 172800)),
    )
    return jsonify({"success": True, "data": competitions})


@api_bp.get("/api/standings/<int:league_id>")
def get_standings(league_id: int):
    """Return normalized standings for a league."""
    client = _get_client()
    standings = client.get_standings(
        league_id,
        ttl_seconds=int(current_app.config.get("CACHE_TTL_STANDINGS", 43200)),
    )
    return jsonify({"success": True, "data": standings})


@api_bp.get("/api/teams/<int:team_id>/logo")
def get_team_logo(team_id: int):
    """Proxy the official team logo image with backend-only provider authentication."""
    if team_id <= 0:
        return _error_response(
            "invalid_parameter",
            "Team ID must be a positive integer.",
            400,
            {"parameter": "team_id"},
        )
    client = _get_client()
    ttl = int(current_app.config.get("CACHE_TTL_TEAM_LOGO", 604800))
    negative_ttl = int(current_app.config.get("CACHE_TTL_TEAM_LOGO_UNAVAILABLE", 21600))
    content, content_type, etag = client.get_team_logo(
        team_id,
        ttl_seconds=ttl,
        negative_ttl_seconds=negative_ttl,
    )

    headers = {
        "Cache-Control": f"public, max-age={min(ttl, 86400)}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    }
    if etag:
        headers["ETag"] = etag
        if request.headers.get("If-None-Match") == etag:
            return "", 304, headers

    response = make_response(content)
    response.headers["Content-Type"] = content_type
    for key, value in headers.items():
        response.headers[key] = value
    return response


@api_bp.after_request
def _no_store_logo_errors(response):
    """Prevent browsers from caching transient logo proxy errors."""
    if response.status_code >= 400 and "/api/teams/" in request.path and request.path.endswith("/logo"):
        response.headers["Cache-Control"] = "no-store"
    return response
