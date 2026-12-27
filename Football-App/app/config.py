"""Centralized application configuration."""

import os
from pathlib import Path

# Load .env from the project root when present. Missing files are ignored.
BASE_DIR = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:
    # python-dotenv is recommended but the app should still start without it.
    pass


def _get_port() -> int:
    """Return the configured port, falling back to 8000 for invalid values."""
    raw_value = os.getenv("PORT", "8000")
    try:
        port = int(raw_value)
    except ValueError:
        return 8000
    return port if 1 <= port <= 65535 else 8000


def _get_int(name: str, default: int, *, minimum: int = 1) -> int:
    """Read an integer environment variable with a safe fallback."""
    raw_value = os.getenv(name)
    if raw_value is None or raw_value == "":
        return default
    try:
        value = int(raw_value)
    except ValueError:
        return default
    return value if value >= minimum else default


def _get_bool(name: str, default: bool = False) -> bool:
    """Read a boolean environment variable with a safe fallback."""
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_otlp_endpoint(signal_endpoint: str, base_endpoint: str, signal_path: str) -> str:
    """Resolve a standard OTLP/HTTP signal endpoint without hardcoded hosts.

    A signal-specific endpoint is used verbatim. A shared base endpoint gets
    the standard trailing signal path appended. With no configured endpoint,
    an empty string is returned so telemetry stays disabled.
    """
    if signal_endpoint:
        return signal_endpoint
    if not base_endpoint:
        return ""
    return f"{base_endpoint.rstrip('/')}/{signal_path.lstrip('/')}"


def get_telemetry_config() -> dict[str, object]:
    """Read OpenTelemetry settings from standard environment variables.

    Exporting is opt-in: telemetry is enabled only when an OTLP/HTTP endpoint
    is configured (or a signal-specific exporter is enabled) and the SDK is
    not explicitly disabled. No collector address or credentials are built in.
    """
    sdk_disabled = _get_bool("OTEL_SDK_DISABLED", False)
    base_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    traces_endpoint = _resolve_otlp_endpoint(
        os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "").strip(),
        base_endpoint,
        "v1/traces",
    )
    metrics_endpoint = _resolve_otlp_endpoint(
        os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "").strip(),
        base_endpoint,
        "v1/metrics",
    )

    traces_exporter = os.getenv(
        "OTEL_TRACES_EXPORTER",
        "otlp" if traces_endpoint else "none",
    ).strip().lower() or "none"
    metrics_exporter = os.getenv(
        "OTEL_METRICS_EXPORTER",
        "otlp" if metrics_endpoint else "none",
    ).strip().lower() or "none"

    traces_enabled = not sdk_disabled and traces_exporter == "otlp" and bool(traces_endpoint)
    metrics_enabled = not sdk_disabled and metrics_exporter == "otlp" and bool(metrics_endpoint)

    return {
        "enabled": traces_enabled or metrics_enabled,
        "service_name": os.getenv("OTEL_SERVICE_NAME", "football-app").strip() or "football-app",
        "traces_enabled": traces_enabled,
        "metrics_enabled": metrics_enabled,
        "traces_endpoint": traces_endpoint if traces_enabled else "",
        "metrics_endpoint": metrics_endpoint if metrics_enabled else "",
        "metric_export_interval_millis": _get_int("OTEL_METRIC_EXPORT_INTERVAL", 60000, minimum=100),
    }


class Config:
    """Base configuration shared by all environments."""

    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-in-production")
    SPORTAPI_KEY = os.getenv("SPORTAPI_KEY", "")
    SPORTAPI_BASE_URL = os.getenv("SPORTAPI_BASE_URL", "https://sportapi.ai/api").rstrip("/")
    SPORTAPI_TIMEOUT_SECONDS = _get_int("SPORTAPI_TIMEOUT_SECONDS", 10, minimum=1)
    PORT = _get_port()
    JSON_SORT_KEYS = False

    # Cache TTLs (seconds) - conservative defaults; configurable via env.
    # Fixture-by-date lists choose TTL by content: live / finished / scheduled.
    CACHE_TTL_FIXTURES = _get_int("CACHE_TTL_FIXTURES", 300, minimum=1)
    CACHE_TTL_FIXTURES_LIVE = _get_int("CACHE_TTL_FIXTURES_LIVE", 75, minimum=1)
    CACHE_TTL_FIXTURES_FINISHED = _get_int("CACHE_TTL_FIXTURES_FINISHED", 3600, minimum=1)
    CACHE_TTL_FIXTURES_OTHER_DATES = _get_int("CACHE_TTL_FIXTURES_OTHER_DATES", 1800, minimum=1)
    CACHE_TTL_STANDINGS = _get_int("CACHE_TTL_STANDINGS", 43200, minimum=1)
    CACHE_TTL_LEAGUES = _get_int("CACHE_TTL_LEAGUES", 172800, minimum=1)
    CACHE_TTL_RATE_LIMIT_BACKOFF = _get_int("CACHE_TTL_RATE_LIMIT_BACKOFF", 60, minimum=1)
    # Team logos are fetched from GET /api/teams/{id}/logo via the backend proxy.
    # Successful images are cached for 7 days; missing (404) logos are negatively
    # cached for 6 hours. Transient errors are never cached.
    CACHE_TTL_TEAM_LOGO = _get_int("CACHE_TTL_TEAM_LOGO", 604800, minimum=60)
    CACHE_TTL_TEAM_LOGO_UNAVAILABLE = _get_int("CACHE_TTL_TEAM_LOGO_UNAVAILABLE", 21600, minimum=60)
    # Room for the shared cache to hold logo images alongside fixture/API entries.
    CACHE_MAX_ENTRIES = _get_int("CACHE_MAX_ENTRIES", 1000, minimum=10)


class DevelopmentConfig(Config):
    """Configuration for local development."""

    DEBUG = True


class ProductionConfig(Config):
    """Configuration for production."""

    DEBUG = False


class TestingConfig(Config):
    """Configuration for automated tests."""

    TESTING = True
    DEBUG = False


CONFIG_BY_NAME = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}


def get_config() -> type[Config]:
    """Select a configuration class from the FLASK_ENV environment variable."""
    env_name = os.getenv("FLASK_ENV", "production").strip().lower()
    return CONFIG_BY_NAME.get(env_name, Config)
