"""Tests for OpenTelemetry metrics, tracing, error tracking, and safety."""

from __future__ import annotations

import json

import pytest
import requests
from requests.adapters import HTTPAdapter

from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.metrics.export import (
    InMemoryMetricReader,
    MetricExporter,
    MetricExportResult,
)
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

import app.telemetry as telemetry
from app import create_app
from app.config import TestingConfig
from app.services.metrics import get_metrics, reset_metrics

COLLECTOR_BASE = "https://collector.example.test:4318"


class TelemetryHarness:
    """In-memory test double for the production telemetry exporters."""

    def __init__(self, span_exporter, metric_reader, calls):
        self.span_exporter = span_exporter
        self.metric_reader = metric_reader
        self.calls = calls

    def spans(self):
        return list(self.span_exporter.get_finished_spans())

    def metric_points(self, metric_name):
        data = self.metric_reader.get_metrics_data()
        points = []
        if data is None:
            return points
        for resource_metric in data.resource_metrics:
            for scope_metric in resource_metric.scope_metrics:
                for metric in scope_metric.metrics:
                    if metric.name != metric_name:
                        continue
                    for point in metric.data.data_points:
                        points.append((dict(point.attributes), point))
        return points

    def dump(self):
        """Collect all exported telemetry text for sensitive-data assertions."""
        chunks = []
        for span in self.span_exporter.get_finished_spans():
            chunks.extend([str(span.name), str(span.status.description)])
            for key, value in (span.attributes or {}).items():
                chunks.extend([str(key), str(value)])
            for event in span.events or ():
                chunks.append(str(event.name))
                for key, value in (event.attributes or {}).items():
                    chunks.extend([str(key), str(value)])
        data = self.metric_reader.get_metrics_data()
        if data is not None:
            for resource_metric in data.resource_metrics:
                for key, value in resource_metric.resource.attributes.items():
                    chunks.extend([str(key), str(value)])
                for scope_metric in resource_metric.scope_metrics:
                    chunks.append(str(scope_metric.scope.name))
                    for metric in scope_metric.metrics:
                        chunks.extend([str(metric.name), str(metric.unit), str(metric.description)])
                        for point in metric.data.data_points:
                            for key, value in point.attributes.items():
                                chunks.extend([str(key), str(value)])
                            for attr in ("value", "count", "sum", "min", "max"):
                                if hasattr(point, attr):
                                    chunks.append(str(getattr(point, attr)))
        return "\n".join(chunks)


@pytest.fixture()
def telemetry_harness(monkeypatch):
    span_exporter = InMemorySpanExporter()
    metric_reader = InMemoryMetricReader()
    calls = []

    def make_span_exporter(endpoint):
        calls.append(("traces", endpoint))
        return span_exporter

    def make_metric_reader(endpoint, interval_millis):
        calls.append(("metrics", endpoint, interval_millis))
        return metric_reader

    def make_span_processor(exporter):
        return SimpleSpanProcessor(exporter)

    monkeypatch.setattr(telemetry, "_create_span_exporter", make_span_exporter)
    monkeypatch.setattr(telemetry, "_create_metric_reader", make_metric_reader)
    monkeypatch.setattr(telemetry, "_create_span_processor", make_span_processor)
    return TelemetryHarness(span_exporter, metric_reader, calls)


@pytest.fixture()
def otel_env(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", COLLECTOR_BASE)


def _assert_no_strings(dump, forbidden):
    for value in forbidden:
        assert value not in dump, f"Telemetry leaked sensitive value: {value!r}"


def _request_point_values(metric_points):
    values = {}
    expected_keys = {"http.request.method", "http.route", "http.response.status_code"}
    for attributes, point in metric_points:
        assert set(attributes) == expected_keys
        key = (
            attributes["http.request.method"],
            attributes["http.route"],
            attributes["http.response.status_code"],
        )
        values[key] = values.get(key, 0) + int(point.value)
    return values


def _install_fake_adapter(monkeypatch, *, payload=None, content=None, status_code=200):
    """Intercept outgoing requests without replacing the instrumented Session.send."""
    captured = []
    body = content if content is not None else json.dumps(payload).encode("utf-8")

    def fake_send(adapter, request, **kwargs):
        captured.append(
            {
                "method": request.method,
                "url": request.url,
                "headers": dict(request.headers),
            }
        )
        response = requests.Response()
        response.status_code = status_code
        response.headers["Content-Type"] = "application/json"
        response._content = body
        response.url = request.url
        response.request = request
        return response

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)
    return captured


def test_telemetry_disabled_by_default_and_app_works(telemetry_harness):
    app = create_app(TestingConfig)

    assert telemetry.get_telemetry_runtime() is None
    assert app.extensions["football_hub_telemetry"] == {"enabled": False}
    assert telemetry_harness.calls == []
    assert RequestsInstrumentor().is_instrumented_by_opentelemetry is False

    response = app.test_client().get("/health")

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    assert telemetry_harness.spans() == []


def test_telemetry_explicitly_disabled_by_env(monkeypatch, telemetry_harness):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", COLLECTOR_BASE)
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    app = create_app(TestingConfig)

    assert telemetry.get_telemetry_runtime() is None
    assert app.extensions["football_hub_telemetry"] == {"enabled": False}
    assert telemetry_harness.calls == []
    assert app.test_client().get("/health").status_code == 200


def test_create_app_initializes_telemetry_once_across_multiple_app_instances(
    otel_env, telemetry_harness
):
    first_app = create_app(TestingConfig)
    runtime = telemetry.get_telemetry_runtime()

    assert runtime is not None
    assert first_app.extensions["football_hub_telemetry"] == {
        "enabled": True,
        "runtime": runtime,
    }
    assert telemetry_harness.calls == [
        ("traces", f"{COLLECTOR_BASE}/v1/traces"),
        ("metrics", f"{COLLECTOR_BASE}/v1/metrics", 60000),
    ]

    second_app = create_app(TestingConfig)

    assert telemetry.get_telemetry_runtime() is runtime
    assert second_app.extensions["football_hub_telemetry"] == {
        "enabled": True,
        "runtime": runtime,
    }
    assert telemetry.configure_telemetry(first_app) is runtime
    assert len(telemetry_harness.calls) == 2
    assert RequestsInstrumentor().is_instrumented_by_opentelemetry is True

    assert first_app.test_client().get("/health").status_code == 200
    assert second_app.test_client().get("/health").status_code == 200

    server_spans = [span for span in telemetry_harness.spans() if span.kind == SpanKind.SERVER]
    assert [span.name for span in server_spans] == ["GET /health", "GET /health"]
    request_points = telemetry_harness.metric_points("football_hub.http.server.request.count")
    assert _request_point_values(request_points) == {("GET", "/health", 200): 2}


def test_http_metrics_record_method_route_status_and_duration(
    otel_env, telemetry_harness, monkeypatch
):
    app = create_app(TestingConfig)
    monkeypatch.setattr(app.logger, "disabled", True)

    @app.get("/service-unavailable")
    def unavailable():
        return {"success": False}, 503

    client = app.test_client()
    assert client.get("/health").status_code == 200
    assert client.get("/api/matches?date=bad&token=SECRET_QUERY").status_code == 400
    assert client.get("/unknown/SECRET_PATH?q=SECRET_QUERY").status_code == 404
    assert client.get("/service-unavailable").status_code == 503

    request_points = telemetry_harness.metric_points(
        "football_hub.http.server.request.count"
    )
    assert _request_point_values(request_points) == {
        ("GET", "/health", 200): 1,
        ("GET", "/api/matches", 400): 1,
        ("GET", "unmatched", 404): 1,
        ("GET", "/service-unavailable", 503): 1,
    }

    duration_points = telemetry_harness.metric_points(
        "football_hub.http.server.request.duration"
    )
    assert len(duration_points) == 4
    for attributes, point in duration_points:
        assert set(attributes) == {
            "http.request.method",
            "http.route",
            "http.response.status_code",
        }
        assert int(point.count) == 1
        assert point.sum >= 0

    error_points = telemetry_harness.metric_points(
        "football_hub.http.server.error.count"
    )
    assert len(error_points) == 1
    error_attributes, error_point = error_points[0]
    assert error_attributes == {
        "http.request.method": "GET",
        "http.route": "/service-unavailable",
        "http.response.status_code": 503,
    }
    assert int(error_point.value) == 1
    assert telemetry_harness.metric_points("football_hub.http.server.exception.count") == []

    # The official Flask instrumentation metric is also exported with safe labels.
    automatic_points = telemetry_harness.metric_points("http.server.request.duration")
    assert automatic_points
    allowed_auto_keys = {
        "http.request.method",
        "http.response.status_code",
        "http.route",
        "network.protocol.version",
        "url.scheme",
        "error.type",
    }
    for attributes, _point in automatic_points:
        assert set(attributes) <= allowed_auto_keys
        if "error.type" in attributes:
            assert attributes["error.type"] == str(attributes["http.response.status_code"])

    spans = telemetry_harness.spans()
    unmatched_span = next(span for span in spans if span.name == "GET unmatched")
    assert unmatched_span.attributes["http.response.status_code"] == 404

    dump = telemetry_harness.dump()
    _assert_no_strings(
        dump,
        [
            "SECRET_QUERY",
            "SECRET_PATH",
            "https://",
            "http://",
            "?q=",
            "?token=",
        ],
    )


def test_unhandled_exception_records_error_metrics_and_sanitized_span(
    otel_env, telemetry_harness, monkeypatch
):
    app = create_app(TestingConfig)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    monkeypatch.setattr(app.logger, "disabled", True)

    @app.get("/boom/<int:item_id>")
    def boom(item_id):
        raise RuntimeError("sensitive exception detail token=SECRET_EXCEPTION")

    client = app.test_client()
    response = client.get(
        "/boom/42?token=SECRET_QUERY&api_key=SECRET_API",
        headers={
            "Authorization": "Bearer SECRET_AUTH",
            "X-Api-Key": "SECRET_HEADER",
        },
    )

    assert response.status_code == 500
    assert _request_point_values(
        telemetry_harness.metric_points("football_hub.http.server.request.count")
    ) == {("GET", "/boom/<int:item_id>", 500): 1}

    error_points = telemetry_harness.metric_points(
        "football_hub.http.server.error.count"
    )
    assert len(error_points) == 1
    error_attributes, error_point = error_points[0]
    assert error_attributes == {
        "http.request.method": "GET",
        "http.route": "/boom/<int:item_id>",
        "http.response.status_code": 500,
    }
    assert int(error_point.value) == 1

    exception_points = telemetry_harness.metric_points(
        "football_hub.http.server.exception.count"
    )
    assert len(exception_points) == 1
    exception_attributes, exception_point = exception_points[0]
    assert exception_attributes == {
        "exception.type": "RuntimeError",
        "http.request.method": "GET",
        "http.route": "/boom/<int:item_id>",
    }
    assert int(exception_point.value) == 1

    spans = telemetry_harness.spans()
    assert len(spans) == 1
    span = spans[0]
    assert span.name == "GET /boom/<int:item_id>"
    assert span.kind == SpanKind.SERVER
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description is None
    assert span.attributes["http.route"] == "/boom/<int:item_id>"
    assert span.attributes["http.response.status_code"] == 500
    assert span.attributes["exception.type"] == "RuntimeError"
    for forbidden_key in (
        "exception.message",
        "exception.stacktrace",
        "http.target",
        "http.url",
        "url.full",
        "url.path",
        "url.query",
        "server.address",
        "http.request.header.x-api-key",
        "http.request.header.authorization",
    ):
        assert forbidden_key not in span.attributes
    exception_events = [event for event in span.events if event.name == "exception"]
    assert len(exception_events) >= 1
    for event in exception_events:
        assert set(event.attributes) <= {"exception.type", "exception.escaped"}

    dump = telemetry_harness.dump()
    _assert_no_strings(
        dump,
        [
            "sensitive exception detail",
            "SECRET_EXCEPTION",
            "SECRET_QUERY",
            "SECRET_API",
            "SECRET_AUTH",
            "SECRET_HEADER",
            "https://",
            "http://",
        ],
    )


def test_propagated_unhandled_exception_is_still_recorded(
    otel_env, telemetry_harness, monkeypatch
):
    app = create_app(TestingConfig)
    monkeypatch.setattr(app.logger, "disabled", True)

    @app.get("/explode")
    def explode():
        raise ValueError("sensitive propagated detail")

    client = app.test_client()
    with pytest.raises(ValueError):
        client.get("/explode?token=SECRET_QUERY")

    assert _request_point_values(
        telemetry_harness.metric_points("football_hub.http.server.request.count")
    ) == {("GET", "/explode", 500): 1}

    exception_points = telemetry_harness.metric_points(
        "football_hub.http.server.exception.count"
    )
    assert len(exception_points) == 1
    assert exception_points[0][0] == {
        "exception.type": "ValueError",
        "http.request.method": "GET",
        "http.route": "/explode",
    }

    spans = telemetry_harness.spans()
    assert len(spans) == 1
    assert spans[0].name == "GET /explode"
    assert spans[0].status.status_code == StatusCode.ERROR
    _assert_no_strings(
        telemetry_harness.dump(),
        ["sensitive propagated detail", "SECRET_QUERY", "https://", "http://"],
    )


def test_outgoing_sportapi_request_is_traced_and_sanitized(
    otel_env, telemetry_harness, monkeypatch
):
    app = create_app(TestingConfig)
    provider_key = "provider-key-SECRET-123"
    app.config.update(
        {
            "SPORTAPI_KEY": provider_key,
            "SPORTAPI_BASE_URL": "https://sportapi.test/api",
        }
    )
    reset_metrics()
    captured = _install_fake_adapter(
        monkeypatch,
        payload={"league": {"id": 24, "name": "Premier League"}, "table": []},
    )

    trace_id = "0123456789abcdef0123456789abcdef"
    parent_id = "0123456789abcdef"
    response = app.test_client().get(
        "/api/standings/24?date=2026-12-26&token=SECRET_QUERY&team=SECRET_TEAM",
        headers={
            "traceparent": f"00-{trace_id}-{parent_id}-01",
            "X-Api-Key": "SECRET_REQUEST_HEADER",
            "Authorization": "Bearer SECRET_AUTH",
        },
    )

    assert response.status_code == 200
    assert len(captured) == 1
    outgoing = captured[0]
    assert outgoing["method"] == "GET"
    assert outgoing["url"] == "https://sportapi.test/api/standings/24"
    assert outgoing["headers"]["X-Api-Key"] == provider_key
    traceparent_parts = outgoing["headers"]["traceparent"].split("-")
    assert traceparent_parts[0] == "00"
    assert traceparent_parts[1] == trace_id
    assert traceparent_parts[3] == "01"

    spans = telemetry_harness.spans()
    server_span = next(span for span in spans if span.kind == SpanKind.SERVER)
    client_span = next(span for span in spans if span.kind == SpanKind.CLIENT)

    assert server_span.name == "GET /api/standings/<int:league_id>"
    assert format(server_span.context.trace_id, "032x") == trace_id
    assert server_span.parent is not None
    assert format(server_span.parent.span_id, "016x") == parent_id
    assert client_span.name == "GET"
    assert client_span.context.trace_id == server_span.context.trace_id
    assert client_span.parent is not None
    assert client_span.parent.span_id == server_span.context.span_id
    assert traceparent_parts[2] == format(client_span.context.span_id, "016x")
    assert client_span.attributes["http.request.method"] == "GET"
    assert client_span.attributes["http.response.status_code"] == 200
    assert client_span.attributes["server.address"] == "sportapi.test"

    forbidden_keys = {
        "http.url",
        "url.full",
        "url.path",
        "url.query",
        "http.target",
        "http.host",
        "http.user_agent",
        "user_agent.original",
        "http.request.method_original",
    }
    for span in (server_span, client_span):
        assert not (set(span.attributes) & forbidden_keys)
        assert not any(
            key.lower().startswith("http.request.header.")
            or key.lower().startswith("http.response.header.")
            for key in span.attributes
        )
    assert "server.address" not in server_span.attributes

    dump = telemetry_harness.dump()
    _assert_no_strings(
        dump,
        [
            provider_key,
            "SECRET_QUERY",
            "SECRET_TEAM",
            "SECRET_REQUEST_HEADER",
            "SECRET_AUTH",
            "https://sportapi.test",
            "sportapi.test/api/standings/24",
            "/api/standings/24",
            "2026-12-26",
            "X-Api-Key",
        ],
    )
    # Existing custom application metrics remain available alongside OTel.
    assert get_metrics().snapshot()["provider_requests_total"] >= 1


def test_sensitive_outgoing_url_query_and_headers_are_excluded(
    otel_env, telemetry_harness, monkeypatch
):
    app = create_app(TestingConfig)
    _install_fake_adapter(monkeypatch, payload={"ok": True})

    @app.get("/outgoing-sensitive")
    def outgoing_sensitive():
        response = requests.get(
            "https://user:pass@sportapi.test/api/search"
            "?token=SECRET_QUERY&q=SECRET_Q",
            headers={
                "Authorization": "Bearer SECRET_AUTH",
                "X-Api-Key": "SECRET_KEY",
            },
            timeout=2,
        )
        return {"ok": response.status_code}

    response = app.test_client().get("/outgoing-sensitive")

    assert response.status_code == 200
    client_span = next(
        span for span in telemetry_harness.spans() if span.kind == SpanKind.CLIENT
    )
    assert client_span.name == "GET"
    assert client_span.attributes["http.request.method"] == "GET"
    assert client_span.attributes["server.address"] == "sportapi.test"
    for key in (
        "http.url",
        "url.full",
        "url.path",
        "url.query",
        "http.target",
        "http.user_agent",
        "user_agent.original",
    ):
        assert key not in client_span.attributes
    assert not any("header" in key.lower() for key in client_span.attributes)

    _assert_no_strings(
        telemetry_harness.dump(),
        [
            "SECRET_QUERY",
            "SECRET_Q",
            "SECRET_AUTH",
            "SECRET_KEY",
            "user:pass",
            "https://user:pass",
            "/api/search",
            "token=",
        ],
    )


def test_arbitrary_request_method_is_bounded_and_sanitized(
    otel_env, telemetry_harness
):
    app = create_app(TestingConfig)
    response = app.test_client().open(
        "/health?token=SECRET_QUERY",
        method="SECRET-METHOD",
        headers={"X-Api-Key": "SECRET_HEADER"},
    )

    assert response.status_code == 405
    assert _request_point_values(
        telemetry_harness.metric_points("football_hub.http.server.request.count")
    ) == {("OTHER", "unmatched", 405): 1}
    spans = telemetry_harness.spans()
    assert len(spans) == 1
    assert spans[0].name == "HTTP unmatched"
    assert spans[0].attributes["http.request.method"] == "_OTHER"
    dump = telemetry_harness.dump()
    _assert_no_strings(
        dump,
        ["SECRET-METHOD", "SECRET_QUERY", "SECRET_HEADER", "https://", "http://"],
    )


def test_sanitize_span_attributes_removes_sensitive_and_high_cardinality_data():
    attributes = {
        "http.request.method": "GET",
        "http.route": "/api/matches",
        "http.response.status_code": 200,
        "http.request.header.x-api-key": "SECRET_API_KEY",
        "http.request.header.authorization": "Bearer SECRET_AUTH",
        "http.response.header.set-cookie": "session=SECRET_SESSION",
        "http.user_agent": "secret-user-agent",
        "user_agent.original": "secret-user-agent",
        "http.url": "https://user:pass@sportapi.test/api/matches?token=SECRET_QUERY",
        "url.full": "https://user:pass@sportapi.test/api/matches?token=SECRET_QUERY",
        "url.path": "/api/matches",
        "url.query": "token=SECRET_QUERY",
        "url.fragment": "fragment",
        "http.target": "/api/matches?token=SECRET_QUERY",
        "server.address": "evil-host.example",
        "client.address": "203.0.113.9",
        "http.request.method_original": "SECRET-METHOD",
        "exception.message": "SECRET_EXCEPTION_MESSAGE",
        "exception.stacktrace": "SECRET_STACKTRACE",
        "exception.type": "RuntimeError",
        "custom.secret": "SECRET_CUSTOM",
        "custom.safe": "ok",
    }

    sanitized = telemetry.sanitize_span_attributes(attributes, is_server=True)

    assert sanitized == {
        "http.request.method": "GET",
        "http.route": "/api/matches",
        "http.response.status_code": 200,
        "exception.type": "RuntimeError",
        "custom.safe": "ok",
    }
    # Client spans may retain the configured provider host, but never full URLs.
    assert telemetry.sanitize_span_attributes(
        {"server.address": "sportapi.test", "url.full": "https://sportapi.test/x"},
        is_server=False,
    ) == {"server.address": "sportapi.test"}


def test_telemetry_initialization_failure_does_not_break_app(
    otel_env, telemetry_harness, monkeypatch, caplog
):
    def fail_exporter(endpoint):
        raise RuntimeError("cannot initialize with SECRET_ENDPOINT")

    monkeypatch.setattr(telemetry, "_create_span_exporter", fail_exporter)

    with caplog.at_level("WARNING", logger="app.telemetry"):
        app = create_app(TestingConfig)

    assert telemetry.get_telemetry_runtime() is None
    assert app.extensions["football_hub_telemetry"] == {"enabled": False}
    assert app.test_client().get("/health").status_code == 200
    assert "OpenTelemetry initialization failed (RuntimeError)" in caplog.text
    assert "SECRET_ENDPOINT" not in caplog.text


def test_unavailable_collector_does_not_break_application(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:1")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TIMEOUT", "0.05")
    monkeypatch.setenv("OTEL_METRIC_EXPORT_INTERVAL", "60000")

    app = create_app(TestingConfig)
    runtime = telemetry.get_telemetry_runtime()

    assert runtime is not None
    client = app.test_client()
    for _ in range(3):
        assert client.get("/health").status_code == 200
    # Exporter failures must not escape or take down the process.
    runtime.force_flush(200)


def test_resilient_exporters_swallow_exporter_exceptions():
    class FailingSpanExporter(SpanExporter):
        def export(self, spans):
            raise RuntimeError("collector unavailable")

        def force_flush(self, timeout_millis=30000):
            raise RuntimeError("collector unavailable")

        def shutdown(self):
            raise RuntimeError("collector unavailable")

    class FailingMetricExporter(MetricExporter):
        def export(self, metrics_data, timeout_millis=10000, **kwargs):
            raise RuntimeError("collector unavailable")

        def force_flush(self, timeout_millis=10000):
            raise RuntimeError("collector unavailable")

        def shutdown(self, timeout_millis=30000, **kwargs):
            raise RuntimeError("collector unavailable")

    span_exporter = telemetry._ResilientSpanExporter(FailingSpanExporter())
    metric_exporter = telemetry._ResilientMetricExporter(FailingMetricExporter())

    assert span_exporter.export([]) == SpanExportResult.FAILURE
    assert span_exporter.force_flush() is False
    span_exporter.shutdown()
    assert metric_exporter.export(None) == MetricExportResult.FAILURE
    assert metric_exporter.force_flush() is False
    metric_exporter.shutdown()
