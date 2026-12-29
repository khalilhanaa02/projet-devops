"""OpenTelemetry integration for Football Center (HTTP metrics, traces, errors).

Telemetry is opt-in via standard OpenTelemetry environment variables (see
``app.config.get_telemetry_config``). The application continues to run normally
when telemetry is disabled or when the OTLP/HTTP endpoint is unavailable.

Security notes:
- Only low-cardinality HTTP attributes are recorded in metrics: method, route
  template (or ``unmatched``), and status code. Query strings, raw URLs, user
  input, headers, and environment variables are never used as metric labels.
- All exported spans pass through a sanitizer that removes headers, sensitive
  keys, URL paths/query/fragment components, client IPs, and exception messages.
- Span names are reduced to a known HTTP method plus the matched route template
  (or a bounded fallback) so arbitrary request paths never leave the process.
"""

from __future__ import annotations

import atexit
from dataclasses import dataclass
import logging
import os
import re
from threading import Lock
import time
from typing import Any, Mapping, Sequence

# Force the stable HTTP semantic conventions so auto-instrumentation does not
# emit legacy high-cardinality labels such as Host headers or full URLs.
os.environ["OTEL_SEMCONV_STABILITY_OPT_IN"] = "http"

from flask import Flask, g, got_request_exception, has_request_context, request  # noqa: E402
from opentelemetry import propagate, trace  # noqa: E402
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter  # noqa: E402
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: E402
from opentelemetry.instrumentation.flask import FlaskInstrumentor  # noqa: E402
from opentelemetry.instrumentation.requests import (  # noqa: E402
    RequestsInstrumentor,
    suppress_http_instrumentation,
)
from opentelemetry.sdk.metrics import MeterProvider  # noqa: E402
from opentelemetry.sdk.metrics.export import (  # noqa: E402
    MetricExporter,
    MetricExportResult,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.resources import Resource  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import (  # noqa: E402
    BatchSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import SpanKind, Status, StatusCode  # noqa: E402
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator  # noqa: E402

from app.config import get_telemetry_config  # noqa: E402

_logger = logging.getLogger(__name__)

_KNOWN_METHODS = {
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "HEAD",
    "OPTIONS",
    "CONNECT",
    "TRACE",
}
_SENSITIVE_KEY_PATTERN = re.compile(
    r"(authorization|api[-_]?key|apikey|cookie|token|secret|password|passwd|credential|session)",
    re.IGNORECASE,
)
# Never export full URLs, raw paths/query strings, headers, user agents, client
# network identity, or the original (unsanitized) HTTP method.
_ALWAYS_DROPPED_ATTRIBUTES = frozenset(
    {
        "http.request.header",
        "http.response.header",
        "http.user_agent",
        "user_agent.original",
        "http.url",
        "url.full",
        "http.target",
        "url.path",
        "url.query",
        "url.fragment",
        "http.request.method_original",
        "http.method_original",
        "exception.message",
        "exception.stacktrace",
        "http.host",
        "net.host.name",
        "net.host.port",
        "net.peer.name",
        "net.peer.ip",
        "net.peer.port",
        "http.client_ip",
        "client.address",
        "client.port",
        "net.sock.peer.addr",
        "net.sock.host.addr",
        "net.sock.peer.port",
        "network.peer.address",
        "network.peer.port",
        "network.local.address",
        "network.local.port",
    }
)
# On server spans, server.address/server.port come from the request Host header
# (arbitrary client input). On client spans they identify the configured
# provider host and are safe to retain.
_SERVER_DROPPED_ATTRIBUTES = frozenset({"server.address", "server.port"})


class _SanitizedEvent:
    """Read-only proxy for a span event with sanitized attributes."""

    def __init__(self, event: Any, attributes: dict[str, Any]) -> None:
        self._event = event
        self.name = event.name
        self.timestamp = event.timestamp
        self.attributes = attributes

    def __getattr__(self, item: str) -> Any:
        return getattr(self._event, item)


class _SanitizedLink:
    """Read-only proxy for a span link with sanitized attributes."""

    def __init__(self, link: Any) -> None:
        self._link = link
        self.context = link.context
        self.attributes = _sanitize_attributes(link.attributes or {})

    def __getattr__(self, item: str) -> Any:
        return getattr(self._link, item)


class _SanitizedSpan:
    """Read-only proxy that hides sensitive fields before span export."""

    def __init__(self, span: Any) -> None:
        self._span = span
        attributes = span.attributes or {}
        is_server = getattr(span, "kind", None) == SpanKind.SERVER
        self.name = _sanitize_span_name(span, attributes)
        self.attributes = _sanitize_attributes(attributes, is_server=is_server)
        self.events = tuple(
            _SanitizedEvent(
                event,
                _sanitize_event_attributes(event.attributes or {}, is_server=is_server),
            )
            for event in (span.events or ())
        )
        self.links = tuple(_SanitizedLink(link) for link in (getattr(span, "links", None) or ()))
        status = getattr(span, "status", None)
        # Preserve status code but not free-form descriptions that could carry
        # exception text or request data.
        self.status = Status(status.status_code) if status is not None else status

    def __getattr__(self, item: str) -> Any:
        return getattr(self._span, item)


def _sanitize_span_name(span: Any, attributes: Mapping[str, Any]) -> str:
    """Return a bounded, low-cardinality span name without raw request paths."""
    kind = getattr(span, "kind", None)
    method = _sanitize_method(
        attributes.get("http.request.method") or attributes.get("http.method")
    )
    route = attributes.get("http.route")
    if kind == SpanKind.SERVER:
        if route:
            return f"{method} {route}" if method != "OTHER" else str(route)
        return f"{method} unmatched" if method != "OTHER" else "HTTP unmatched"
    if kind == SpanKind.CLIENT:
        return method if method != "OTHER" else "HTTP"
    if "http.request.method" in attributes or "http.method" in attributes:
        return method if method != "OTHER" else "HTTP"
    return str(getattr(span, "name", "") or "")


def _sanitize_attributes(
    attributes: Mapping[str, Any], *, is_server: bool = False
) -> dict[str, Any]:
    """Strip headers, sensitive keys, URLs/paths, network IDs, and raw methods."""
    sanitized: dict[str, Any] = {}
    for key, value in attributes.items():
        key_text = str(key)
        lower = key_text.lower()
        if lower.startswith("http.request.header.") or lower.startswith("http.response.header."):
            continue
        if lower in _ALWAYS_DROPPED_ATTRIBUTES:
            continue
        if is_server and lower in _SERVER_DROPPED_ATTRIBUTES:
            continue
        if _SENSITIVE_KEY_PATTERN.search(lower):
            continue
        sanitized[key_text] = value
    return sanitized


def _sanitize_event_attributes(
    attributes: Mapping[str, Any], *, is_server: bool = False
) -> dict[str, Any]:
    sanitized = _sanitize_attributes(attributes, is_server=is_server)
    # Exception type is useful; messages and stack traces may contain
    # request/provider details, so they are not exported.
    sanitized.pop("exception.message", None)
    sanitized.pop("exception.stacktrace", None)
    return sanitized


def sanitize_span_attributes(
    attributes: Mapping[str, Any], *, is_server: bool = False
) -> dict[str, Any]:
    """Public helper for verifying attribute sanitization in tests."""
    return _sanitize_attributes(attributes, is_server=is_server)


class SanitizingSpanExporter(SpanExporter):
    """Wrap a span exporter and sanitize every span before export."""

    def __init__(self, delegate: SpanExporter) -> None:
        self._delegate = delegate

    def export(self, spans: Sequence[Any]) -> SpanExportResult:
        return self._delegate.export([_SanitizedSpan(span) for span in spans])

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._delegate.force_flush(timeout_millis)

    def shutdown(self) -> None:
        self._delegate.shutdown()


class _ResilientSpanExporter(SpanExporter):
    """Prevent exporter/collector failures from affecting the application.

    Exporter HTTP calls are made with requests instrumentation suppressed so
    telemetry export cannot recursively create spans for its own transport.
    """

    def __init__(self, delegate: SpanExporter) -> None:
        self._delegate = delegate

    def export(self, spans: Sequence[Any]) -> SpanExportResult:
        try:
            with suppress_http_instrumentation():
                return self._delegate.export(spans)
        except Exception as exc:  # pragma: no cover - exercised with failing exporters
            _logger.warning("OpenTelemetry span export failed (%s).", type(exc).__name__)
            return SpanExportResult.FAILURE

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            with suppress_http_instrumentation():
                return self._delegate.force_flush(timeout_millis)
        except Exception:
            return False

    def shutdown(self) -> None:
        try:
            with suppress_http_instrumentation():
                self._delegate.shutdown()
        except Exception:
            pass


class _ResilientMetricExporter(MetricExporter):
    """Prevent metrics exporter failures from affecting the application."""

    def __init__(self, delegate: MetricExporter) -> None:
        super().__init__(
            preferred_temporality=getattr(delegate, "_preferred_temporality", None),
            preferred_aggregation=getattr(delegate, "_preferred_aggregation", None),
        )
        self._delegate = delegate

    def export(
        self, metrics_data: Any, timeout_millis: float = 10000, **kwargs: Any
    ) -> MetricExportResult:
        try:
            with suppress_http_instrumentation():
                return self._delegate.export(metrics_data, timeout_millis=timeout_millis, **kwargs)
        except Exception as exc:  # pragma: no cover - exercised with failing exporters
            _logger.warning("OpenTelemetry metric export failed (%s).", type(exc).__name__)
            return MetricExportResult.FAILURE

    def force_flush(self, timeout_millis: float = 10000) -> bool:
        try:
            with suppress_http_instrumentation():
                return self._delegate.force_flush(timeout_millis)
        except Exception:
            return False

    def shutdown(self, timeout_millis: float = 30000, **kwargs: Any) -> None:
        try:
            with suppress_http_instrumentation():
                self._delegate.shutdown(timeout_millis=timeout_millis, **kwargs)
        except Exception:
            pass


def _create_span_exporter(endpoint: str) -> SpanExporter:
    """Create the production OTLP/HTTP span exporter (factory for tests)."""
    return OTLPSpanExporter(endpoint=endpoint)


def _create_metric_reader(endpoint: str, interval_millis: int) -> PeriodicExportingMetricReader:
    """Create the production OTLP/HTTP metric reader (factory for tests)."""
    exporter = _ResilientMetricExporter(OTLPMetricExporter(endpoint=endpoint))
    return PeriodicExportingMetricReader(
        exporter,
        export_interval_millis=interval_millis,
    )


def _create_span_processor(exporter: SpanExporter) -> BatchSpanProcessor:
    """Create the production batch span processor (factory for tests)."""
    return BatchSpanProcessor(exporter)


@dataclass
class TelemetryRuntime:
    """Process-wide OpenTelemetry providers and application instruments."""

    settings: dict[str, object]
    tracer_provider: TracerProvider
    meter_provider: MeterProvider
    _request_count: Any
    _request_duration: Any
    _error_count: Any
    _exception_count: Any
    _shutdown_lock: Lock
    _shutdown_complete: bool = False

    def record_http_request(
        self, method: str, route: str, status_code: int, duration_seconds: float
    ) -> None:
        attributes = {
            "http.request.method": _sanitize_method(method),
            "http.route": route,
            "http.response.status_code": int(status_code),
        }
        self._request_count.add(1, attributes)
        self._request_duration.record(max(0.0, float(duration_seconds)), attributes)
        if 500 <= int(status_code) <= 599:
            self._error_count.add(1, attributes)

    def record_exception(self, exception: BaseException, method: str, route: str) -> None:
        attributes = {
            "exception.type": type(exception).__name__,
            "http.request.method": _sanitize_method(method),
            "http.route": route,
        }
        self._exception_count.add(1, attributes)

    def force_flush(self, timeout_millis: int = 5000) -> bool:
        flushed = True
        try:
            flushed = bool(self.tracer_provider.force_flush(timeout_millis)) and flushed
        except Exception:
            flushed = False
        try:
            flushed = bool(self.meter_provider.force_flush(timeout_millis)) and flushed
        except Exception:
            flushed = False
        return flushed

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_complete:
                return
            self._shutdown_complete = True
        try:
            self.tracer_provider.shutdown()
        except Exception:
            pass
        try:
            self.meter_provider.shutdown()
        except Exception:
            pass


def _sanitize_method(method: str | None) -> str:
    upper = (method or "").strip().upper()
    return upper if upper in _KNOWN_METHODS else "OTHER"


def _request_route_label() -> str:
    """Return the Flask route template or a bounded fallback label."""
    rule = getattr(request, "url_rule", None)
    if rule is None or not getattr(rule, "rule", None):
        return "unmatched"
    return str(rule.rule)


def _build_runtime(settings: dict[str, object]) -> TelemetryRuntime:
    resource = Resource({"service.name": str(settings.get("service_name") or "football-app")})
    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None
    try:
        tracer_provider = TracerProvider(resource=resource, shutdown_on_exit=False)
        if settings.get("traces_enabled"):
            span_exporter = _create_span_exporter(str(settings["traces_endpoint"]))
            sanitized_exporter = _ResilientSpanExporter(SanitizingSpanExporter(span_exporter))
            tracer_provider.add_span_processor(_create_span_processor(sanitized_exporter))

        metric_readers = []
        if settings.get("metrics_enabled"):
            metric_readers.append(
                _create_metric_reader(
                    str(settings["metrics_endpoint"]),
                    int(settings.get("metric_export_interval_millis", 60000)),
                )
            )
        meter_provider = MeterProvider(
            metric_readers=metric_readers,
            resource=resource,
            shutdown_on_exit=False,
        )

        meter = meter_provider.get_meter("football_hub.telemetry")
        request_count = meter.create_counter(
            "football_hub.http.server.request.count",
            unit="{request}",
            description="Number of inbound HTTP requests.",
        )
        request_duration = meter.create_histogram(
            "football_hub.http.server.request.duration",
            unit="s",
            description="Duration of inbound HTTP requests.",
        )
        error_count = meter.create_counter(
            "football_hub.http.server.error.count",
            unit="{error}",
            description="Number of inbound HTTP 5xx responses.",
        )
        exception_count = meter.create_counter(
            "football_hub.http.server.exception.count",
            unit="{exception}",
            description="Number of unhandled application exceptions.",
        )
        return TelemetryRuntime(
            settings=settings,
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
            _request_count=request_count,
            _request_duration=request_duration,
            _error_count=error_count,
            _exception_count=exception_count,
            _shutdown_lock=Lock(),
        )
    except Exception:
        if tracer_provider is not None:
            try:
                tracer_provider.shutdown()
            except Exception:
                pass
        if meter_provider is not None:
            try:
                meter_provider.shutdown()
            except Exception:
                pass
        raise


_state_lock = Lock()
_runtime: TelemetryRuntime | None = None
_atexit_registered = False


def get_telemetry_runtime() -> TelemetryRuntime | None:
    """Return the active telemetry runtime, or None when disabled/uninitialized."""
    return _runtime


def _register_app(app: Flask, runtime: TelemetryRuntime) -> None:
    FlaskInstrumentor.instrument_app(
        app,
        tracer_provider=runtime.tracer_provider,
        meter_provider=runtime.meter_provider,
        enable_commenter=False,
    )

    def _record_http_once(status_code: int) -> None:
        if "football_hub_http_recorded" in g:
            return
        start = getattr(g, "football_hub_request_start", None)
        duration = time.perf_counter() - start if start is not None else 0.0
        runtime.record_http_request(
            request.method,
            _request_route_label(),
            status_code,
            duration,
        )
        g.football_hub_http_recorded = True

    def _record_exception_once(exception: BaseException) -> None:
        if "football_hub_exception_recorded" in g:
            return
        runtime.record_exception(exception, request.method, _request_route_label())
        g.football_hub_exception_recorded = True

    @app.before_request
    def _start_request_timer() -> None:
        g.football_hub_request_start = time.perf_counter()

    @app.after_request
    def _record_response_metrics(response: Any) -> Any:
        _record_http_once(response.status_code)
        span = trace.get_current_span()
        if span is not None and span.is_recording():
            route = _request_route_label()
            if route != "unmatched":
                span.set_attribute("http.route", route)
            span.set_attribute("http.response.status_code", int(response.status_code))
            if response.status_code >= 500:
                span.set_status(Status(StatusCode.ERROR))
        return response

    def _on_request_exception(sender: Flask, exception: BaseException, **extra: Any) -> None:
        if not has_request_context():
            return
        _record_exception_once(exception)
        span = trace.get_current_span()
        if span is not None and span.is_recording():
            route = _request_route_label()
            span.set_status(Status(StatusCode.ERROR))
            span.set_attribute("exception.type", type(exception).__name__)
            if route != "unmatched":
                span.set_attribute("http.route", route)

    def _on_teardown_request(exception: BaseException | None) -> None:
        # If Flask re-raises an unhandled exception (e.g. TESTING or a custom
        # error handler), after_request never runs; record a bounded 500.
        if exception is None or not has_request_context():
            return
        _record_exception_once(exception)
        _record_http_once(500)

    got_request_exception.connect(_on_request_exception, sender=app, weak=False)
    app.teardown_request(_on_teardown_request)


def configure_telemetry(
    app: Flask, settings: dict[str, object] | None = None
) -> TelemetryRuntime | None:
    """Configure OpenTelemetry for a Flask app using process-wide state once."""
    global _runtime, _atexit_registered
    # Re-assert before instrumentation initializes its semantic-convention mode.
    os.environ["OTEL_SEMCONV_STABILITY_OPT_IN"] = "http"
    if getattr(app, "_football_hub_telemetry_configured", False):
        return _runtime

    resolved = dict(settings) if settings is not None else get_telemetry_config()
    if not resolved.get("enabled"):
        app._football_hub_telemetry_configured = True
        app.extensions["football_hub_telemetry"] = {"enabled": False}
        return None

    with _state_lock:
        if _runtime is None:
            try:
                _runtime = _build_runtime(resolved)
            except Exception as exc:
                # Do not include exception text/details: endpoint config or
                # environment values must never leak into logs.
                _logger.warning(
                    "OpenTelemetry initialization failed (%s); continuing without telemetry.",
                    type(exc).__name__,
                )
                app._football_hub_telemetry_configured = True
                app.extensions["football_hub_telemetry"] = {"enabled": False}
                return None

            # Preserve W3C trace context only (no baggage propagation).
            propagate.set_global_textmap(TraceContextTextMapPropagator())
            requests_instrumentor = RequestsInstrumentor()
            if not requests_instrumentor.is_instrumented_by_opentelemetry:
                requests_instrumentor.instrument(
                    tracer_provider=_runtime.tracer_provider,
                    meter_provider=_runtime.meter_provider,
                )
            if not _atexit_registered:
                atexit.register(shutdown_telemetry)
                _atexit_registered = True

    runtime = _runtime
    app._football_hub_telemetry_configured = True
    app.extensions["football_hub_telemetry"] = {"enabled": True, "runtime": runtime}
    try:
        _register_app(app, runtime)
    except Exception as exc:
        _logger.warning(
            "OpenTelemetry Flask instrumentation failed (%s); continuing without instrumentation.",
            type(exc).__name__,
        )
        app._football_hub_telemetry_configured = True
        app.extensions["football_hub_telemetry"] = {"enabled": False}
        return None
    return runtime


def shutdown_telemetry() -> None:
    """Flush and shut down active telemetry providers (idempotent)."""
    global _runtime
    with _state_lock:
        runtime = _runtime
        _runtime = None
    if runtime is not None:
        runtime.shutdown()


def reset_telemetry_for_tests() -> None:
    """Reset process-wide telemetry state between tests."""
    shutdown_telemetry()
    try:
        instrumentor = RequestsInstrumentor()
        if instrumentor.is_instrumented_by_opentelemetry:
            instrumentor.uninstrument()
    except Exception:
        pass
