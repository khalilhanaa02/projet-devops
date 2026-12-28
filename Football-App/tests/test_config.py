"""Tests for centralized application configuration and shared cache capacity."""

import pytest

from app import create_app
from app.config import Config, TestingConfig, _get_bool, _get_int, get_telemetry_config
from app.services.sportapi import (
    build_client_from_config,
    configure_shared_cache,
    get_shared_cache,
)


def test_cache_max_entries_defaults_to_1000(monkeypatch):
    monkeypatch.delenv("CACHE_MAX_ENTRIES", raising=False)

    assert _get_int("CACHE_MAX_ENTRIES", 1000, minimum=10) == 1000
    assert Config.CACHE_MAX_ENTRIES == 1000
    assert get_shared_cache().max_entries == Config.CACHE_MAX_ENTRIES


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("not-a-number", 1000),
        ("5", 1000),
        ("0", 1000),
        ("-20", 1000),
        ("250", 250),
    ],
)
def test_get_int_handles_invalid_cache_max_entries(monkeypatch, raw, expected):
    monkeypatch.setenv("CACHE_MAX_ENTRIES", raw)

    assert _get_int("CACHE_MAX_ENTRIES", 1000, minimum=10) == expected


class _SmallCacheConfig(TestingConfig):
    CACHE_MAX_ENTRIES = 37


def test_create_app_applies_cache_max_entries_from_config():
    app = create_app(_SmallCacheConfig)

    assert app.config["CACHE_MAX_ENTRIES"] == 37
    assert get_shared_cache().max_entries == 37


def test_build_client_from_config_applies_cache_max_entries(app):
    configured = dict(app.config)
    configured["CACHE_MAX_ENTRIES"] = 25

    build_client_from_config(configured)

    assert get_shared_cache().max_entries == 25


@pytest.mark.parametrize("value", ["bad", 0, -5, None])
def test_build_client_from_config_falls_back_for_invalid_cache_max_entries(app, value):
    configured = dict(app.config)
    configured["CACHE_MAX_ENTRIES"] = value

    build_client_from_config(configured)

    assert get_shared_cache().max_entries == Config.CACHE_MAX_ENTRIES


def test_configure_shared_cache_clamps_to_safe_capacity():
    configure_shared_cache(12)

    assert get_shared_cache().max_entries == 12


def test_get_bool_handles_common_values(monkeypatch):
    monkeypatch.setenv("OTEL_SDK_DISABLED", "TRUE")
    assert _get_bool("OTEL_SDK_DISABLED") is True
    monkeypatch.setenv("OTEL_SDK_DISABLED", "0")
    assert _get_bool("OTEL_SDK_DISABLED") is False
    monkeypatch.delenv("OTEL_SDK_DISABLED")
    assert _get_bool("OTEL_SDK_DISABLED") is False


def test_telemetry_config_disabled_without_endpoint():
    settings = get_telemetry_config()

    assert settings["enabled"] is False
    assert settings["traces_enabled"] is False
    assert settings["metrics_enabled"] is False
    assert settings["traces_endpoint"] == ""
    assert settings["metrics_endpoint"] == ""
    assert settings["service_name"] == "football-app"
    assert settings["metric_export_interval_millis"] == 60000


def test_telemetry_config_does_not_assume_local_collector(monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "otlp")
    monkeypatch.setenv("OTEL_METRICS_EXPORTER", "otlp")

    settings = get_telemetry_config()

    assert settings["enabled"] is False
    assert settings["traces_enabled"] is False
    assert settings["metrics_enabled"] is False


def test_telemetry_config_appends_standard_signal_paths(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.example.test:4318/")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "football-hub-test")
    monkeypatch.setenv("OTEL_METRIC_EXPORT_INTERVAL", "15000")

    settings = get_telemetry_config()

    assert settings == {
        "enabled": True,
        "service_name": "football-hub-test",
        "traces_enabled": True,
        "metrics_enabled": True,
        "traces_endpoint": "https://collector.example.test:4318/v1/traces",
        "metrics_endpoint": "https://collector.example.test:4318/v1/metrics",
        "metric_export_interval_millis": 15000,
    }


def test_telemetry_config_uses_signal_specific_endpoints_verbatim(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://base.example.test:4318")
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "https://traces.example.test/custom/traces",
    )
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
        "https://metrics.example.test/custom/metrics",
    )

    settings = get_telemetry_config()

    assert settings["traces_endpoint"] == "https://traces.example.test/custom/traces"
    assert settings["metrics_endpoint"] == "https://metrics.example.test/custom/metrics"
    assert settings["enabled"] is True


def test_telemetry_config_respects_sdk_disabled(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.example.test:4318")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    settings = get_telemetry_config()

    assert settings["enabled"] is False
    assert settings["traces_enabled"] is False
    assert settings["metrics_enabled"] is False
    assert settings["traces_endpoint"] == ""
    assert settings["metrics_endpoint"] == ""


def test_telemetry_config_allows_disabling_individual_signals(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.example.test:4318")
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "none")

    settings = get_telemetry_config()
    assert settings["enabled"] is True
    assert settings["traces_enabled"] is False
    assert settings["metrics_enabled"] is True

    monkeypatch.setenv("OTEL_METRICS_EXPORTER", "none")
    settings = get_telemetry_config()
    assert settings["enabled"] is False
    assert settings["traces_enabled"] is False
    assert settings["metrics_enabled"] is False


@pytest.mark.parametrize("raw", ["bad", "0", "99", ""])
def test_telemetry_config_validates_metric_interval(monkeypatch, raw):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.example.test:4318")
    monkeypatch.setenv("OTEL_METRIC_EXPORT_INTERVAL", raw)

    assert get_telemetry_config()["metric_export_interval_millis"] == 60000


def test_telemetry_config_blank_service_name_falls_back(monkeypatch):
    monkeypatch.setenv("OTEL_SERVICE_NAME", "   ")

    assert get_telemetry_config()["service_name"] == "football-app"
