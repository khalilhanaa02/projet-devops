"""Shared pytest fixtures."""

import os
import sys
from pathlib import Path

import pytest

# Ensure the project root is importable when tests are run directly.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app  # noqa: E402
from app.config import Config, TestingConfig  # noqa: E402
from app.services.sportapi import get_shared_cache, reset_backoff_state  # noqa: E402
from app.telemetry import reset_telemetry_for_tests  # noqa: E402


@pytest.fixture(autouse=True)
def clear_shared_cache(monkeypatch):
    """Keep tests isolated from shared module-level provider state."""
    cache = get_shared_cache()
    cache.clear()
    cache.set_max_entries(Config.CACHE_MAX_ENTRIES)
    reset_backoff_state()
    # Do not let a developer's local OTEL_* environment or .env export test data.
    for name in list(os.environ):
        if name.startswith("OTEL_"):
            monkeypatch.delenv(name, raising=False)
    reset_telemetry_for_tests()
    yield
    reset_telemetry_for_tests()
    cache.clear()
    cache.set_max_entries(Config.CACHE_MAX_ENTRIES)
    reset_backoff_state()


@pytest.fixture()
def app(monkeypatch):
    """Create a test application instance with no provider key configured."""
    monkeypatch.delenv("SPORTAPI_KEY", raising=False)
    application = create_app(TestingConfig)
    application.config.update({"TESTING": True})
    yield application


@pytest.fixture()
def client(app):
    """Provide a Flask test client."""
    return app.test_client()
