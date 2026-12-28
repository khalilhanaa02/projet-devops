"""Centralized SportAPI.ai client, normalization, and domain helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import socket
from threading import Lock
import time
from typing import Any
from urllib.parse import urljoin

import requests
import urllib3.util.connection as urllib3_connection

from app.config import Config
from app.services.cache import TTLCache
from app.services.metrics import get_metrics

# Prefer IPv4 for provider calls. On machines with a broken or blackholed IPv6
# route, urllib3 can wait tens of seconds per new connection before falling
# back to IPv4, causing API calls and team logo images to time out.
urllib3_connection.allowed_gai_family = lambda: socket.AF_INET


class _BackoffState:
    """Thread-safe, process-local Retry-After backoff shared by client instances.

    The application creates a new SportAPIClient per request, so backoff must
    live outside the client instance. Like the in-process TTLCache, this state
    is shared by requests within one Python process (Gunicorn worker), and it
    never stores or shares mutable HTTP session state.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._expires_at: dict[str, float] = {}
        self._details: dict[str, dict[str, Any]] = {}

    def get_active(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            expires_at = self._expires_at.get(key)
            if expires_at is None:
                return None
            if expires_at <= time.monotonic():
                self._expires_at.pop(key, None)
                self._details.pop(key, None)
                return None
            return dict(self._details.get(key, {}))

    def set(self, key: str, retry_after: str | None, default_seconds: int) -> None:
        seconds = default_seconds
        if retry_after:
            try:
                seconds = int(float(retry_after))
            except (TypeError, ValueError, OverflowError):
                seconds = default_seconds
        seconds = max(1, min(seconds, 3600))
        details: dict[str, Any] = {"status": 429, "cached_backoff": True}
        if retry_after:
            details["retry_after"] = retry_after
        with self._lock:
            self._expires_at[key] = time.monotonic() + seconds
            self._details[key] = details

    def clear(self) -> None:
        with self._lock:
            self._expires_at.clear()
            self._details.clear()


_shared_backoff = _BackoffState()


def reset_backoff_state() -> None:
    """Clear process-local 429 backoff state (used by tests and explicit resets)."""
    _shared_backoff.clear()


class SportAPIError(Exception):
    """Normalized error for provider or configuration failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        code: str = "provider_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "success": False,
            "error": {"code": self.code, "message": self.message},
        }
        if self.details:
            payload["error"]["details"] = self.details
        return payload


# The six MVP competitions requested by the product spec.
MVP_COMPETITIONS = [
    {
        "key": "premier_league",
        "name": "Premier League",
        "country": "England",
        "aliases": {"premier league", "english premier league"},
        "geo_hints": {"gb-eng", "england"},
    },
    {
        "key": "la_liga",
        "name": "La Liga",
        "country": "Spain",
        "aliases": {"la liga", "spanish la liga", "laliga", "primera division", "primera división"},
        "geo_hints": {"es", "spain"},
    },
    {
        "key": "serie_a",
        "name": "Serie A",
        "country": "Italy",
        "aliases": {"serie a", "italian serie a"},
        "geo_hints": {"it", "italy"},
    },
    {
        "key": "bundesliga",
        "name": "Bundesliga",
        "country": "Germany",
        "aliases": {"bundesliga", "german bundesliga", "1. bundesliga"},
        "geo_hints": {"de", "germany"},
    },
    {
        "key": "ligue_1",
        "name": "Ligue 1",
        "country": "France",
        "aliases": {"ligue 1", "french ligue 1", "ligue 1 uber eats"},
        "geo_hints": {"fr", "france"},
    },
    {
        "key": "uefa_champions_league",
        "name": "UEFA Champions League",
        "country": "Europe",
        "aliases": {"uefa champions league", "champions league"},
        "geo_hints": {"eu", "europe", "intl"},
    },
]

LIVE_STATUSES = {"live", "ht", "1h", "2h", "et", "p", "pen", "aet", "pens"}
FINISHED_STATUSES = {"ft", "aet", "pens", "finished", "ended", "completed"}

MAX_LOGO_BYTES = 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SVG_EVENT_ATTR = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    return value or None


def _normalize_name(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _safe_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_valid_http_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    value = value.strip()
    return value.startswith("http://") or value.startswith("https://")


def _validated_logo_mime(content_type: str | None, content: Any) -> str:
    """Return a confirmed image MIME type; reject arbitrary upstream content."""
    base_type = (content_type or "").split(";", 1)[0].strip().lower()
    if not isinstance(content, bytes) or not content or len(content) > MAX_LOGO_BYTES:
        raise SportAPIError(
            "The football data provider returned an unusable logo image.",
            status_code=502,
            code="invalid_provider_response",
        )
    if base_type == "image/png":
        if content.startswith(PNG_SIGNATURE) and len(content) > len(PNG_SIGNATURE):
            return "image/png"
    elif base_type == "image/svg+xml":
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        stripped = text.lstrip()
        has_svg_root = (
            (stripped.startswith("<svg") or stripped.startswith("<?xml"))
            and "<svg" in stripped
            and ("</svg>" in stripped or stripped.rstrip().endswith("/>"))
        )
        if has_svg_root and "<script" not in stripped.lower() and not _SVG_EVENT_ATTR.search(stripped):
            return "image/svg+xml"
    raise SportAPIError(
        "The football data provider returned an unsupported logo image.",
        status_code=502,
        code="invalid_provider_response",
    )


def _parse_utc_datetime(value: Any) -> str | None:
    """Return an ISO-8601 UTC string when the value can be parsed safely."""
    text = _clean_text(value)
    if not text:
        return None
    # SportAPI uses ISO-8601 UTC like 2026-10-10T11:30:00Z
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        # Do not silently assume timezone for naive values.
        return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_status(value: Any) -> str | None:
    text = _clean_text(value)
    return text


def _status_is_live(status: str | None) -> bool:
    if not status:
        return False
    return status.strip().lower() in LIVE_STATUSES


def _status_is_finished(status: str | None) -> bool:
    if not status:
        return False
    return status.strip().lower() in FINISHED_STATUSES


def normalize_fixture(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a fixture record from SportAPI into a stable internal shape."""
    raw = raw if isinstance(raw, dict) else {}
    home_logo_raw = _clean_text(raw.get("home_logo"))
    away_logo_raw = _clean_text(raw.get("away_logo"))
    kickoff_utc = _parse_utc_datetime(raw.get("kickoff_utc"))

    return {
        "id": _safe_int(raw.get("id")),
        "date": _clean_text(raw.get("date")),
        "datetime_local": _clean_text(raw.get("datetime")),  # provider local (CET/CEST per docs)
        "kickoff_utc": kickoff_utc,
        "status": _normalize_status(raw.get("status")),
        "minute": _clean_text(raw.get("minute")),
        "stage": _clean_text(raw.get("stage")),
        "competition": {
            "id": _safe_int(raw.get("league_id")),
            "name": _clean_text(raw.get("league_name")),
            "geo": _clean_text(raw.get("league_geo")),
            "zone": _clean_text(raw.get("league_zone")),
        },
        "home_team": {
            "id": _safe_int(raw.get("home_id")),
            "name": _clean_text(raw.get("home_team")),
            "short_name": _clean_text(raw.get("home_short")),
            # Logo URL is only exposed when it's already a valid absolute URL.
            "logo_url": home_logo_raw if _is_valid_http_url(home_logo_raw) else None,
            "logo": home_logo_raw,
        },
        "away_team": {
            "id": _safe_int(raw.get("away_id")),
            "name": _clean_text(raw.get("away_team")),
            "short_name": _clean_text(raw.get("away_short")),
            "logo_url": away_logo_raw if _is_valid_http_url(away_logo_raw) else None,
            "logo": away_logo_raw,
        },
        "score": {
            "home": _safe_int(raw.get("home_score")),
            "away": _safe_int(raw.get("away_score")),
            "halftime_home": _safe_int(raw.get("ht_home")),
            "halftime_away": _safe_int(raw.get("ht_away")),
            "penalty_home": _safe_int(raw.get("penalty_home")),
            "penalty_away": _safe_int(raw.get("penalty_away")),
        },
        "winner": _clean_text(raw.get("winner")),
        "result": _safe_int(raw.get("result")),
        "venue": {
            "name": _clean_text(raw.get("home_stadium")),
            "city": _clean_text(raw.get("home_city")),
        },
    }


def normalize_event(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a fixture event record."""
    raw = raw if isinstance(raw, dict) else {}
    return {
        "id": _safe_int(raw.get("id")),
        "type": _clean_text(raw.get("event_type")),
        "team_side": _clean_text(raw.get("team_side")),
        "player_name": _clean_text(raw.get("player_name")),
        "minute": _clean_text(raw.get("minute")),
        "extra_info": _clean_text(raw.get("extra_info")),
    }


def normalize_lineup_player(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a player entry from a lineup."""
    raw = raw if isinstance(raw, dict) else {}
    return {
        "name": _clean_text(raw.get("name")),
        "position": _clean_text(raw.get("position")),
        "shirt_number": _safe_int(raw.get("shirt")),
        "is_captain": bool(raw.get("is_captain")) if raw.get("is_captain") is not None else None,
        "minutes_played": _safe_int(raw.get("mins_played")),
    }


def normalize_lineups(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize lineups payload into a stable shape."""
    payload = payload if isinstance(payload, dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    available = payload.get("available")
    if not isinstance(available, bool):
        # If provider omits available, infer from presence of team data.
        available = bool(data)

    def _team(side: str) -> dict[str, Any]:
        team = data.get(side) if isinstance(data.get(side), dict) else {}
        starters = team.get("starters") if isinstance(team.get("starters"), list) else []
        subs = team.get("subs") if isinstance(team.get("subs"), list) else []
        return {
            "starters": [normalize_lineup_player(p) for p in starters if isinstance(p, dict)],
            "subs": [normalize_lineup_player(p) for p in subs if isinstance(p, dict)],
        }

    return {
        "fixture_id": _safe_int(payload.get("fixture_id")),
        "available": available,
        "home": _team("home"),
        "away": _team("away"),
    }


def normalize_stats(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize fixture stats payload without inventing missing values."""
    payload = payload if isinstance(payload, dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    available = payload.get("available")
    if not isinstance(available, bool):
        available = bool(data)

    def _team(side: str) -> dict[str, Any] | None:
        team = data.get(side)
        if not isinstance(team, dict):
            return None
        # Preserve provider keys/values as-is, but ensure it's a plain dict.
        return dict(team)

    return {
        "fixture_id": _safe_int(payload.get("fixture_id")),
        "available": available,
        "home": _team("home"),
        "away": _team("away"),
    }


def normalize_standings(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize standings response."""
    payload = payload if isinstance(payload, dict) else {}
    league = payload.get("league") if isinstance(payload.get("league"), dict) else {}
    rows = payload.get("data") if isinstance(payload.get("data"), list) else []
    groups = payload.get("groups") if isinstance(payload.get("groups"), list) else []

    def _team(row_team: Any) -> dict[str, Any] | None:
        if not isinstance(row_team, dict):
            return None
        logo = _clean_text(row_team.get("logo"))
        return {
            "id": _safe_int(row_team.get("id")),
            "name": _clean_text(row_team.get("name")),
            "short_name": _clean_text(row_team.get("short_name")),
            "slug": _clean_text(row_team.get("slug")),
            "logo": logo,
            "logo_url": logo if _is_valid_http_url(logo) else None,
        }

    def _row(raw: Any) -> dict[str, Any]:
        raw = raw if isinstance(raw, dict) else {}
        return {
            "position": _safe_int(raw.get("position")),
            "team": _team(raw.get("team")),
            "played": _safe_int(raw.get("played")),
            "won": _safe_int(raw.get("won")),
            "draw": _safe_int(raw.get("draw")),
            "lost": _safe_int(raw.get("lost")),
            "goals_for": _safe_int(raw.get("goals_for")),
            "goals_against": _safe_int(raw.get("goals_against")),
            "goal_difference": _safe_int(raw.get("goal_difference")),
            "points": _safe_int(raw.get("points")),
            "form": raw.get("form") if isinstance(raw.get("form"), list) else [],
            "group": _clean_text(raw.get("group")),
        }

    return {
        "league": {
            "id": _safe_int(league.get("id")),
            "name": _clean_text(league.get("name")),
            "slug": _clean_text(league.get("slug")),
            "zone": _clean_text(league.get("zone")),
            "geo": _clean_text(league.get("geo")),
        },
        "season": _clean_text(payload.get("season")),
        "stage": _clean_text(payload.get("stage")),
        "format": _clean_text(payload.get("format")),
        "table": [_row(r) for r in rows],
        "groups": groups,
    }

def flatten_leagues(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten the grouped /leagues response into a league list."""
    payload = payload if isinstance(payload, dict) else {}
    groups = payload.get("data") if isinstance(payload.get("data"), list) else []
    leagues: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        country = _clean_text(group.get("country"))
        group_geo = _clean_text(group.get("geo"))
        items = group.get("leagues") if isinstance(group.get("leagues"), list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            leagues.append(
                {
                    "id": _safe_int(item.get("id")),
                    "name": _clean_text(item.get("name")),
                    "geo": _clean_text(item.get("geo")) or group_geo,
                    "country": country,
                    "domestic": item.get("domestic"),
                    "has_standings": bool(item.get("has_standings")),
                    "has_fixtures": bool(item.get("has_fixtures")),
                }
            )
    return leagues


def match_mvp_competitions(leagues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Match the six MVP competitions to provider leagues without guessing IDs."""
    results: list[dict[str, Any]] = []
    for target in MVP_COMPETITIONS:
        candidates: list[tuple[int, dict[str, Any]]] = []
        for league in leagues:
            name = _normalize_name(league.get("name") or "")
            if not name:
                continue
            score = 0
            if name in target["aliases"]:
                score += 100
            else:
                # Allow close contains match, but only once to avoid over-scoring
                # names that contain multiple aliases (e.g. "Spanish La Liga 2").
                for alias in target["aliases"]:
                    if name == alias:
                        score = max(score, 100)
                    elif alias in name or name in alias:
                        score = max(score, 60)
            if score == 0:
                continue

            # Penalize obvious non-target variants (second divisions / women's).
            disqualifiers = (" 2", " ii", " women", " femenina", " u21", " u-21", " youth", " reserve")
            if any(token in f" {name}" for token in disqualifiers):
                # Only penalize when the target itself is not that variant.
                target_is_variant = any(any(token in f" {alias}" for token in disqualifiers) for alias in target["aliases"])
                if not target_is_variant:
                    score -= 40

            country = _normalize_name(league.get("country") or "")
            geo = _normalize_name(league.get("geo") or "")
            if country in target["geo_hints"] or geo in target["geo_hints"]:
                score += 20
            # Prefer domestic league entries for domestic competitions.
            if target["key"] != "uefa_champions_league" and league.get("domestic") == 1:
                score += 5
            if target["key"] == "uefa_champions_league" and league.get("domestic") == 0:
                score += 5
            # Prefer exact top-flight names over similarly named variants.
            if name in target["aliases"]:
                score += 10
            candidates.append((score, league))

        candidates.sort(key=lambda item: (item[0], -(item[1].get("id") or 0)), reverse=True)
        best = candidates[0] if candidates else None
        second = candidates[1] if len(candidates) > 1 else None
        confident = bool(best and best[0] >= 100 and (not second or best[0] > second[0]))

        if confident:
            league = best[1]
            results.append(
                {
                    "key": target["key"],
                    "name": target["name"],
                    "matched": True,
                    "provider_league": {
                        "id": league.get("id"),
                        "name": league.get("name"),
                        "country": league.get("country"),
                        "geo": league.get("geo"),
                    },
                }
            )
        else:
            results.append(
                {
                    "key": target["key"],
                    "name": target["name"],
                    "matched": False,
                    "provider_league": None,
                    "reason": "No confident provider match found.",
                    "candidates": [
                        {
                            "score": score,
                            "id": league.get("id"),
                            "name": league.get("name"),
                            "country": league.get("country"),
                            "geo": league.get("geo"),
                        }
                        for score, league in candidates[:3]
                    ],
                }
            )
    return results


class SportAPIClient:
    """HTTP client for SportAPI.ai."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_seconds: int = 10,
        cache: TTLCache | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.api_key = api_key or ""
        self.timeout_seconds = timeout_seconds
        self.cache = cache or TTLCache()
        self.session = session or requests.Session()
        get_metrics().bind_cache(self.cache)
        self.backoff_default_seconds = 60

    def _backoff_key(self, cache_key: str) -> str:
        return f"{self.base_url.rstrip('/')}|{cache_key}"

    def _build_url(self, path: str) -> str:
        return urljoin(self.base_url, path.lstrip("/"))

    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        return {"X-Api-Key": self.api_key, "Accept": accept}

    def _cache_key(self, path: str, params: dict[str, Any] | None = None) -> str:
        if not params:
            return path
        parts = [f"{k}={params[k]}" for k in sorted(params)]
        return f"{path}?{'&'.join(parts)}"

    def _check_backoff(self, cache_key: str) -> None:
        """Block repeated calls while a provider Retry-After backoff is active."""
        details = _shared_backoff.get_active(self._backoff_key(cache_key))
        if details is None:
            return
        get_metrics().record_backoff_hit()
        retry_after = details.get("retry_after")
        message = "The football data provider rate limit was reached."
        if retry_after:
            message += f" Retry after {retry_after} seconds."
        raise SportAPIError(message, status_code=429, code="rate_limited", details=details)

    def _set_backoff(self, cache_key: str, retry_after: str | None, default_seconds: int) -> None:
        """Apply a bounded local backoff after HTTP 429 (respecting Retry-After)."""
        _shared_backoff.set(self._backoff_key(cache_key), retry_after, default_seconds)

    @staticmethod
    def _payload_unavailable(path: str, payload: dict[str, Any]) -> bool:
        """Identify documented unavailable optional-data responses."""
        if path.endswith("/lineups") or path.endswith("/stats"):
            return payload.get("available") is False
        return False

    def _fixture_date_ttl(
        self,
        payload: dict[str, Any],
        date_str: str,
        *,
        ttl_seconds: int,
        ttl_live: int,
        ttl_finished: int,
        ttl_other_dates: int,
    ) -> int:
        """Pick a TTL appropriate for the live/finished/scheduled mix on a date."""
        data = payload.get("data")
        fixtures = [normalize_fixture(item) for item in data if isinstance(item, dict)] if isinstance(data, list) else []
        statuses = [f.get("status") for f in fixtures]
        if any(_status_is_live(s) for s in statuses):
            return ttl_live
        if fixtures and all(_status_is_finished(s) for s in statuses):
            return ttl_finished
        today_utc = datetime.now(timezone.utc).date().isoformat()
        if date_str != today_utc:
            return ttl_other_dates
        return ttl_seconds

    def _cached_fixture_status(self, match_id: int) -> str | None:
        """Read fixture status from cache without generating cache metrics or requests."""
        cached = self.cache.peek(self._cache_key(f"/fixtures/{match_id}"))
        if cached is None or not isinstance(cached.value, dict):
            return None
        fixture = cached.value.get("fixture")
        if not isinstance(fixture, dict):
            return None
        return normalize_fixture(fixture).get("status")

    def _request_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        ttl_seconds: int,
        ttl_resolver: Any = None,
        negative_ttl_seconds: int | None = None,
    ) -> Any:
        if not self.api_key:
            raise SportAPIError(
                "SportAPI key is not configured.",
                status_code=503,
                code="missing_api_key",
            )

        cache_key = self._cache_key(path, params)
        self._check_backoff(cache_key)

        def compute() -> tuple[dict[str, Any], int, bool, str | None]:
            url = self._build_url(path)
            headers = self._headers()
            started = time.monotonic()
            error_code: str | None = None
            try:
                try:
                    response = self.session.get(url, headers=headers, params=params, timeout=self.timeout_seconds)
                except requests.Timeout as exc:
                    error_code = "provider_timeout"
                    raise SportAPIError(
                        "The football data provider timed out.",
                        status_code=504,
                        code="provider_timeout",
                    ) from exc
                except requests.RequestException as exc:
                    error_code = "provider_unreachable"
                    raise SportAPIError(
                        "The football data provider could not be reached.",
                        status_code=502,
                        code="provider_unreachable",
                    ) from exc

                if response.status_code == 304:
                    cached_entry = self.cache.peek(cache_key)
                    if cached_entry is not None:
                        return cached_entry.value, max(1, int(ttl_seconds)), cached_entry.negative, cached_entry.etag

                if response.status_code >= 400:
                    retry_after = _clean_text(response.headers.get("Retry-After"))
                    if response.status_code == 429:
                        self._set_backoff(cache_key, retry_after, self.backoff_default_seconds)
                    try:
                        self._raise_http_error(response)
                    except SportAPIError as exc:
                        error_code = exc.code
                        raise

                try:
                    payload = response.json()
                except ValueError as exc:
                    error_code = "invalid_provider_response"
                    raise SportAPIError(
                        "The football data provider returned invalid JSON.",
                        status_code=502,
                        code="invalid_provider_response",
                    ) from exc

                if not isinstance(payload, dict):
                    error_code = "invalid_provider_response"
                    raise SportAPIError(
                        "The football data provider returned an unexpected response shape.",
                        status_code=502,
                        code="invalid_provider_response",
                    )

                if payload.get("success") is False:
                    error_code = "provider_error"
                    message = _clean_text(payload.get("error")) or "The football data provider reported an error."
                    raise SportAPIError(message, status_code=502, code="provider_error")

                resolved_ttl = int(ttl_resolver(payload)) if ttl_resolver else int(ttl_seconds)
                negative = bool(negative_ttl_seconds and self._payload_unavailable(path, payload))
                if negative:
                    resolved_ttl = int(negative_ttl_seconds)
                etag = _clean_text(response.headers.get("ETag"))
                return payload, resolved_ttl, negative, etag
            finally:
                get_metrics().record_provider_request(path, time.monotonic() - started, error_code=error_code)

        value, _entry = self.cache.get_or_compute(cache_key, compute)
        return value

    def _raise_http_error(self, response: requests.Response) -> None:
        status = response.status_code
        retry_after = _clean_text(response.headers.get("Retry-After"))
        details: dict[str, Any] = {"status": status}
        if retry_after:
            details["retry_after"] = retry_after

        # Try to extract provider message without leaking secrets.
        provider_message = None
        try:
            body = response.json()
            if isinstance(body, dict):
                provider_message = _clean_text(body.get("error")) or _clean_text(body.get("message"))
        except ValueError:
            provider_message = None

        if status == 401:
            raise SportAPIError("The football data provider rejected the API key.", status_code=502, code="provider_unauthorized", details=details)
        if status == 403:
            raise SportAPIError("The football data provider denied access to this resource.", status_code=502, code="provider_forbidden", details=details)
        if status == 404:
            raise SportAPIError("The requested football data was not found.", status_code=404, code="not_found", details=details)
        if status == 429:
            message = "The football data provider rate limit was reached."
            if retry_after:
                message = f"{message} Retry after {retry_after} seconds."
            raise SportAPIError(message, status_code=429, code="rate_limited", details=details)
        if 500 <= status <= 599:
            raise SportAPIError("The football data provider is temporarily unavailable.", status_code=502, code="provider_upstream_error", details=details)

        raise SportAPIError(
            provider_message or "The football data provider returned an unexpected error.",
            status_code=502,
            code="provider_error",
            details=details,
        )

    # ---- High-level data methods ----

    def get_fixtures_by_date(
        self,
        date_str: str,
        *,
        ttl_seconds: int,
        ttl_live: int | None = None,
        ttl_finished: int | None = None,
        ttl_other_dates: int | None = None,
    ) -> list[dict[str, Any]]:
        ttl_resolver = None
        if ttl_live is not None and ttl_finished is not None and ttl_other_dates is not None:
            ttl_resolver = lambda payload: self._fixture_date_ttl(
                payload,
                date_str,
                ttl_seconds=ttl_seconds,
                ttl_live=ttl_live,
                ttl_finished=ttl_finished,
                ttl_other_dates=ttl_other_dates,
            )
        payload = self._request_json(f"/fixtures/date/{date_str}", ttl_seconds=ttl_seconds, ttl_resolver=ttl_resolver)
        data = payload.get("data")
        if not isinstance(data, list):
            raise SportAPIError(
                "The football data provider returned an unexpected fixtures response.",
                status_code=502,
                code="invalid_provider_response",
            )
        return [normalize_fixture(item) for item in data if isinstance(item, dict)]

    def get_fixture(self, match_id: int, *, ttl_live: int, ttl_finished: int, ttl_default: int) -> dict[str, Any]:
        def _ttl(payload: dict[str, Any]) -> int:
            fixture = payload.get("fixture")
            status = normalize_fixture(fixture).get("status") if isinstance(fixture, dict) else None
            if _status_is_live(status):
                return ttl_live
            if _status_is_finished(status):
                return ttl_finished
            return ttl_default

        payload = self._request_json(f"/fixtures/{match_id}", ttl_seconds=ttl_default, ttl_resolver=_ttl)
        fixture_payload = payload.get("fixture")
        if not isinstance(fixture_payload, dict):
            raise SportAPIError(
                "The football data provider returned an unexpected match response.",
                status_code=502,
                code="invalid_provider_response",
            )
        return normalize_fixture(fixture_payload)

    def get_fixture_events(self, match_id: int, *, ttl_live: int, ttl_finished: int, ttl_default: int) -> dict[str, Any]:
        def _ttl(_payload: dict[str, Any]) -> int:
            status = self._cached_fixture_status(match_id)
            if _status_is_live(status):
                return ttl_live
            if _status_is_finished(status):
                return ttl_finished
            return ttl_default

        payload = self._request_json(f"/fixtures/{match_id}/events", ttl_seconds=ttl_default, ttl_resolver=_ttl)
        return self._normalize_events_payload(payload, match_id)

    def _normalize_events_payload(self, payload: dict[str, Any], match_id: int) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise SportAPIError(
                "The football data provider returned an unexpected events response.",
                status_code=502,
                code="invalid_provider_response",
            )
        data = payload.get("data")
        if data is None:
            data = []
        if not isinstance(data, list):
            raise SportAPIError(
                "The football data provider returned an unexpected events response.",
                status_code=502,
                code="invalid_provider_response",
            )
        return {
            "fixture_id": _safe_int(payload.get("fixture_id")) or match_id,
            "events": [normalize_event(item) for item in data if isinstance(item, dict)],
        }

    def get_fixture_lineups(
        self,
        match_id: int,
        *,
        ttl_seconds: int,
        ttl_unavailable: int | None = None,
    ) -> dict[str, Any]:
        payload = self._request_json(
            f"/fixtures/{match_id}/lineups",
            ttl_seconds=ttl_seconds,
            negative_ttl_seconds=ttl_unavailable,
        )
        if not isinstance(payload, dict):
            raise SportAPIError(
                "The football data provider returned an unexpected lineups response.",
                status_code=502,
                code="invalid_provider_response",
            )
        normalized = normalize_lineups(payload)
        if normalized.get("fixture_id") is None:
            normalized["fixture_id"] = match_id
        return normalized

    def get_fixture_stats(
        self,
        match_id: int,
        *,
        ttl_seconds: int,
        ttl_finished: int | None = None,
        ttl_unavailable: int | None = None,
    ) -> dict[str, Any]:
        def _ttl(_payload: dict[str, Any]) -> int:
            status = self._cached_fixture_status(match_id)
            return int(ttl_finished) if (ttl_finished and _status_is_finished(status)) else int(ttl_seconds)

        payload = self._request_json(
            f"/fixtures/{match_id}/stats",
            ttl_seconds=ttl_seconds,
            ttl_resolver=_ttl if ttl_finished else None,
            negative_ttl_seconds=ttl_unavailable,
        )
        if not isinstance(payload, dict):
            raise SportAPIError(
                "The football data provider returned an unexpected stats response.",
                status_code=502,
                code="invalid_provider_response",
            )
        normalized = normalize_stats(payload)
        if normalized.get("fixture_id") is None:
            normalized["fixture_id"] = match_id
        return normalized

    def get_standings(self, league_id: int, *, ttl_seconds: int) -> dict[str, Any]:
        payload = self._request_json(f"/standings/{league_id}", ttl_seconds=ttl_seconds)
        if not isinstance(payload, dict) or not isinstance(payload.get("league"), dict):
            raise SportAPIError(
                "The football data provider returned an unexpected standings response.",
                status_code=502,
                code="invalid_provider_response",
            )
        return normalize_standings(payload)

    def get_leagues(self, *, ttl_seconds: int) -> list[dict[str, Any]]:
        payload = self._request_json("/leagues", ttl_seconds=ttl_seconds)
        return flatten_leagues(payload)

    def get_mvp_competitions(self, *, ttl_seconds: int) -> list[dict[str, Any]]:
        leagues = self.get_leagues(ttl_seconds=ttl_seconds)
        return match_mvp_competitions(leagues)

    def get_team_logo(
        self,
        team_id: int,
        *,
        ttl_seconds: int,
        negative_ttl_seconds: int | None = None,
    ) -> tuple[bytes, str, str | None]:
        """Fetch, validate, and cache a team logo from GET /teams/{id}/logo."""
        if not isinstance(team_id, int) or isinstance(team_id, bool) or team_id <= 0:
            raise SportAPIError("Team ID must be a positive integer.", status_code=400, code="invalid_parameter")
        if not self.api_key:
            raise SportAPIError(
                "SportAPI key is not configured.",
                status_code=503,
                code="missing_api_key",
            )

        path = f"/teams/{team_id}/logo"
        cache_key = self._cache_key(path)
        self._check_backoff(cache_key)

        def compute() -> tuple[tuple[bytes, str] | None, int, bool, str | None]:
            url = self._build_url(path)
            headers = self._headers(accept="image/png, image/svg+xml;q=0.9")
            started = time.monotonic()
            error_code: str | None = None
            try:
                try:
                    response = self.session.get(url, headers=headers, timeout=self.timeout_seconds)
                except requests.Timeout as exc:
                    error_code = "provider_timeout"
                    raise SportAPIError(
                        "The football data provider timed out.",
                        status_code=504,
                        code="provider_timeout",
                    ) from exc
                except requests.RequestException as exc:
                    error_code = "provider_unreachable"
                    raise SportAPIError(
                        "The football data provider could not be reached.",
                        status_code=502,
                        code="provider_unreachable",
                    ) from exc

                if response.status_code == 304:
                    cached_entry = self.cache.peek(cache_key)
                    if cached_entry is not None and cached_entry.value is not None:
                        return cached_entry.value, max(1, int(ttl_seconds)), cached_entry.negative, cached_entry.etag
                    error_code = "invalid_provider_response"
                    raise SportAPIError(
                        "The football data provider returned an unexpected logo response.",
                        status_code=502,
                        code="invalid_provider_response",
                    )

                if response.status_code == 404:
                    # Negative cache missing logos without caching any transient failure.
                    error_code = "not_found"
                    return None, max(1, int(negative_ttl_seconds or 3600)), True, None

                if response.status_code >= 400:
                    retry_after = _clean_text(response.headers.get("Retry-After"))
                    if response.status_code == 429:
                        self._set_backoff(cache_key, retry_after, self.backoff_default_seconds)
                    try:
                        self._raise_http_error(response)
                    except SportAPIError as exc:
                        error_code = exc.code
                        raise

                try:
                    mime = _validated_logo_mime(response.headers.get("Content-Type"), response.content)
                except SportAPIError as exc:
                    error_code = exc.code
                    raise
                etag = _clean_text(response.headers.get("ETag"))
                return (response.content, mime), max(1, int(ttl_seconds)), False, etag
            finally:
                get_metrics().record_provider_request(path, time.monotonic() - started, error_code=error_code)

        value, entry = self.cache.get_or_compute(cache_key, compute)
        if value is None:
            raise SportAPIError("The requested team logo is not available.", status_code=404, code="logo_not_found")
        return value[0], value[1], entry.etag


def _resolve_cache_max_entries(value: Any) -> int:
    """Validate a cache capacity using the same minimum as centralized config."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return Config.CACHE_MAX_ENTRIES
    return parsed if parsed >= 10 else Config.CACHE_MAX_ENTRIES


_client_cache = TTLCache(max_entries=Config.CACHE_MAX_ENTRIES)


def get_shared_cache() -> TTLCache:
    """Return the shared in-process cache instance."""
    return _client_cache


def configure_shared_cache(max_entries: Any = None) -> TTLCache:
    """Apply the configured cache capacity to the shared in-process cache."""
    if max_entries is not None:
        _client_cache.set_max_entries(_resolve_cache_max_entries(max_entries))
    return _client_cache


def build_client_from_config(config: dict[str, Any], *, cache: TTLCache | None = None) -> SportAPIClient:
    """Build a SportAPI client from Flask config values."""
    if cache is None:
        configure_shared_cache(config.get("CACHE_MAX_ENTRIES", Config.CACHE_MAX_ENTRIES))
    shared_cache = cache or _client_cache
    get_metrics().bind_cache(shared_cache)
    client = SportAPIClient(
        base_url=str(config.get("SPORTAPI_BASE_URL", "https://sportapi.ai/api")),
        api_key=str(config.get("SPORTAPI_KEY", "") or ""),
        timeout_seconds=int(config.get("SPORTAPI_TIMEOUT_SECONDS", 10)),
        cache=shared_cache,
    )
    client.backoff_default_seconds = int(config.get("CACHE_TTL_RATE_LIMIT_BACKOFF", 60))
    return client
