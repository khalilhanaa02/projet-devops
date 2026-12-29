# Football Center (Football-App) — Complete Technical Documentation

This document explains the full Football Center application: what it does, how it is
structured, how requests flow through the backend, how the frontend renders each
page, how SportAPI.ai is integrated, how caching/metrics/OpenTelemetry work, how
the Docker image is built, and how the test suite verifies everything.

> Scope: This is the reduced Football-App containing exactly three features:
> **Matches**, **Leagues**, and **Standings**. It is public, database-free, and
> authentication-free. There is intentionally no Home page, Match Details page,
> user account system, admin panel, or direct browser-to-provider calls.

---

## 1. Quick Facts

| Item | Value |
| --- | --- |
| Application | Football Center (Football-App) |
| Backend | Python + Flask application factory |
| Production server | Gunicorn (`1 worker`, `4 threads`) |
| Frontend | Jinja2 templates, vanilla JavaScript, CSS variables |
| Data provider | SportAPI.ai through a centralized backend client |
| Storage | In-process `TTLCache` only; no database or Redis |
| Authentication | None (public app) |
| Metrics | Custom in-process metrics + OpenTelemetry HTTP metrics |
| Tracing | OpenTelemetry Flask server spans + outgoing SportAPI spans |
| Telemetry export | Opt-in direct OTLP/HTTP; disabled by default |
| Container | `python:3.12-slim`, non-root `app` user (UID/GID `10001`) |
| Current Docker tag | `football-app:phase3` |
| Test suite | `pytest` + Node-based frontend/logo harnesses |

---

## 2. High-Level Architecture

```text
Browser
  │
  │  GET page routes + static assets
  │  GET internal /api/* JSON routes
  ▼
Flask application (app/__init__.py: create_app)
  ├── Page blueprint (app/routes/pages.py)
  │     ├── /                 → redirect to /matches
  │     ├── /matches          → matches.html (page shell)
  │     ├── /leagues          → leagues.html (page shell)
  │     └── /standings/<id>   → standings.html (page shell)
  │
  ├── API blueprint (app/routes/api.py)
  │     ├── /health
  │     ├── /api/matches
  │     ├── /api/leagues
  │     ├── /api/standings/<league_id>
  │     └── /api/teams/<team_id>/logo
  │
  ├── Service layer (app/services/)
  │     ├── sportapi.py  → provider HTTP client, normalization,
  │     │                  backoff, logo validation
  │     ├── cache.py     → thread-safe TTL cache + single-flight + negative cache
  │     └── metrics.py   → custom in-process provider/cache counters
  │
  ├── Telemetry (app/telemetry.py)
  │     ├── custom HTTP request/error counters + duration histogram
  │     ├── official Flask + requests instrumentation
  │     ├── span sanitizer + resilient exporter wrappers
  │     └── opt-in OTLP/HTTP export (traces + metrics)
  │
  ▼
Flask config (app/config.py)
  ├── environment variables and safe defaults
  ├── cache TTLs and size
  └── OpenTelemetry settings
  │
  ▼
SportAPI.ai provider (external HTTP API)
```

### Core Design Principles

1. **All provider calls stay in the backend.** Frontend JavaScript calls only
   internal `/api/*` routes and never receives the SportAPI key.
2. **The pages are shells; data is loaded via internal JSON APIs.** This keeps
   page HTML small and lets the UI show loading, empty, and error states.
3. **One centralized provider client.** Authentication, timeouts, URL building,
   caching, rate-limit backoff, normalization, and error handling live in
   `app/services/sportapi.py`.
4. **Process-local state is documented.** Cache, backoff, metrics, and
   telemetry providers are process-local. Docker uses one Gunicorn worker so
   they remain consistent.
5. **Sensitive data is never exposed.** API keys, headers, full URLs, raw query
   strings, exception messages, and environment variables are not returned to
   the browser or exported by telemetry.
6. **Telemetry is safe to disable.** The application runs normally when
   OpenTelemetry is disabled or the collector/exporter is unavailable.

---

## 3. Complete Project Structure

```text
Football-App/
├── app/
│   ├── __init__.py                 # Flask app factory
│   ├── config.py                   # Config classes + env/telemetry readers
│   ├── telemetry.py                # OpenTelemetry integration
│   ├── routes/
│   │   ├── __init__.py             # Package marker
│   │   ├── pages.py                # HTML page routes
│   │   └── api.py                  # Internal JSON + health + logo routes
│   ├── services/
│   │   ├── __init__.py             # Package marker
│   │   ├── cache.py                # Thread-safe TTL cache
│   │   ├── metrics.py              # Custom process-local metrics registry
│   │   └── sportapi.py             # SportAPI client, normalization, backoff
│   ├── templates/
│   │   ├── base.html               # Shared layout, nav, theme, footer
│   │   ├── matches.html            # Matches page shell
│   │   ├── leagues.html            # Leagues page shell
│   │   └── standings.html          # Standings page shell
│   └── static/
│       ├── css/
│       │   ├── style.css           # Global styles, layout, theme variables
│       │   ├── matches.css         # Matches/filter/match-card styles
│       │   └── standings.css       # Leagues/standings styles
│       └── js/
│           ├── main.js             # Theme toggle + mobile nav
│           ├── app.js              # Matches UI, filters, polling
│           ├── leagues.js          # Leagues UI
│           └── standings.js        # Standings UI + logo fallback
├── tests/
│   ├── conftest.py                 # Test fixtures + process-state isolation
│   ├── test_app.py                 # App factory/page/config smoke tests
│   ├── test_api_routes.py          # API route behavior
│   ├── test_config.py              # Config + telemetry config tests
│   ├── test_sportapi_service.py    # Provider client/normalization tests
│   ├── test_phase5_leagues_standings.py
│   ├── test_phase6_optimization.py # Cache/coalescing/backoff/metrics tests
│   ├── test_team_logos.py          # Logo proxy/validation/cache tests
│   ├── test_frontend_pages.py      # Page/JS harness checks
│   ├── test_telemetry.py           # OpenTelemetry metrics/traces/security tests
│   ├── frontend_harness.js         # Node frontend behavior harness
│   ├── logo_frontend_harness.js    # Node logo fallback harness
│   └── baseline_js/app.js          # Baseline frontend fixture
├── Dockerfile                      # Production image definition
├── .dockerignore                   # Build context exclusions
├── .gitignore                      # Local-only file exclusions
├── requirements.txt                # Pinned runtime dependencies
├── requirements-dev.txt            # Runtime + pytest
├── wsgi.py                         # WSGI entry point for Gunicorn
├── .env.example                    # Placeholder environment settings
├── README.md                       # Setup/run/Docker/telemetry guide
├── AGENTS.md                       # Project rules and guardrails
├── LOGO_NOTES.md                   # Historical logo verification notes
├── PHASE6_NOTES.md                 # Historical Phase 6 notes
└── PROJECT_DOCUMENTATION.md        # This complete technical guide
```

Local-only files not committed and not copied into Docker images include `.env`
and `.local-metrics.json`. The `venv/` directory is local development only.

---

## 4. Request Lifecycle

### 4.1 Page Request (for example `GET /matches`)

1. Gunicorn receives the request and calls the Flask WSGI app from `wsgi.py`.
2. `wsgi.py` created the app once with `create_app(get_config())`.
3. Flask routes to `pages.matches`, which renders `matches.html` with
   `active_page="matches"`.
4. `base.html` supplies the shared header, navigation, theme toggle, footer, and
   CSS/JS includes.
5. Browser JavaScript (`app.js`) runs `FootballHub.initMatchesPage()` and calls
   internal `/api/*` endpoints for live data.
6. If telemetry is active, the Flask instrumentor creates a sanitized server
   span and records bounded HTTP metrics for the request.

### 4.2 API Data Request (for example `GET /api/matches?date=2026-12-26`)

1. Flask routes to `api.get_matches`.
2. The route validates `date` (`YYYY-MM-DD`), optional `league_id` (integer),
   and optional `status`/`team` strings.
3. `_get_client()` calls `build_client_from_config(current_app.config)`.
4. The client uses the shared process-local `TTLCache` and builds a cache key
   from the provider path and sorted query parameters.
5. `SportAPIClient._request_json` checks for an active process-local 429
   backoff for that cache key.
6. `TTLCache.get_or_compute` either returns a live cached entry or elects one
   leader to compute the value; concurrent identical requests wait on the same
   in-flight computation instead of making duplicate provider calls.
7. The leader calls SportAPI with `X-Api-Key` and `Accept`, using the configured
   timeout. Responses are validated, normalized, and cached with a TTL.
8. The route applies local filters and returns normalized JSON.
9. If telemetry is active, the outgoing SportAPI request creates a client span
   that is a child of the server span; W3C `traceparent` is propagated to the
   provider request. Exported spans are sanitized.

### 4.3 Logo Request (`GET /api/teams/<id>/logo`)

1. Route validates `team_id > 0`.
2. Client requests provider `GET /teams/{id}/logo` with `Accept:
   image/png, image/svg+xml;q=0.9`.
3. Provider bytes are validated:
   - Maximum size: 1 MiB (`MAX_LOGO_BYTES`).
   - PNG: must be a supported image MIME and start with the PNG signature.
   - SVG: must contain an SVG root, no `<script`, and no `on*=` event attributes.
4. Valid images are cached (default 7 days) with ETag support. Missing logos
   return 404 and are negatively cached (default 6 hours). Transient failures
   are not cached.
5. Response includes `Cache-Control`, `ETag` (supporting `If-None-Match` → 304),
   `X-Content-Type-Options: nosniff`, and a sandbox CSP.
6. Errors for logo routes use `Cache-Control: no-store`.

---

## 5. Backend Components

### 5.1 Application Factory — `app/__init__.py`

`create_app(config_class=Config)`:

1. Creates the Flask app.
2. Loads the selected configuration class (`Config`, `DevelopmentConfig`,
   `ProductionConfig`, or `TestingConfig`).
3. Reads `SPORTAPI_KEY` directly from the process environment into
   `app.config["SPORTAPI_KEY"]`, so a missing or empty key is handled safely.
4. Configures the shared cache capacity with `CACHE_MAX_ENTRIES`.
5. Registers `pages_bp` and `api_bp`.
6. Calls `configure_telemetry(app)` once inside the app factory.

`wsgi.py` is the production entry point:

```python
from app import create_app
from app.config import get_config

app = create_app(get_config())
```

### 5.2 Configuration — `app/config.py`

Key helpers:

- `_get_port()` — parses `PORT`, falls back to `8000` for invalid/out-of-range
  values (`1..65535`).
- `_get_int()` — safe integer reader with default/minimum.
- `_get_bool()` — recognizes `1`, `true`, `yes`, `on` (case-insensitive).
- `_resolve_otlp_endpoint()` — appends `/v1/traces` or `/v1/metrics` to a shared
  OTLP base endpoint; signal-specific endpoints are used verbatim.
- `get_telemetry_config()` — returns a dict describing telemetry enablement,
  service name, signal endpoints, and metric export interval.

#### Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `SPORTAPI_KEY` | empty | SportAPI.ai API key; missing key produces a normalized 503 `missing_api_key` error on data routes. |
| `SPORTAPI_BASE_URL` | `https://sportapi.ai/api` | Provider base URL. |
| `SPORTAPI_TIMEOUT_SECONDS` | `10` | Provider HTTP request timeout. |
| `PORT` | `8000` | Application listen port. |
| `FLASK_ENV` | `production` | Selects `development`, `production`, `testing`, or base `Config`. |
| `SECRET_KEY` | local placeholder | Flask secret placeholder; sessions are not currently used. |
| `CACHE_MAX_ENTRIES` | `1000` (minimum `10`) | Shared TTL cache capacity. |
| `CACHE_TTL_FIXTURES` | `300` | Default fixtures TTL. |
| `CACHE_TTL_FIXTURES_LIVE` | `75` | TTL when a date contains live fixtures. |
| `CACHE_TTL_FIXTURES_FINISHED` | `3600` | TTL when all fixtures are finished. |
| `CACHE_TTL_FIXTURES_OTHER_DATES` | `1800` | TTL for non-today dates without live matches. |
| `CACHE_TTL_STANDINGS` | `43200` | Standings TTL. |
| `CACHE_TTL_LEAGUES` | `172800` | Leagues/MVP competition TTL. |
| `CACHE_TTL_RATE_LIMIT_BACKOFF` | `60` | Default 429 backoff seconds. |
| `CACHE_TTL_TEAM_LOGO` | `604800` | Successful logo TTL. |
| `CACHE_TTL_TEAM_LOGO_UNAVAILABLE` | `21600` | Negative-cache TTL for missing logos. |
| `FOOTBALL_HUB_METRICS_FILE` | unset | Optional local JSON metrics snapshot path. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | Shared OTLP/HTTP base endpoint. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | unset | Explicit traces endpoint. |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | unset | Explicit metrics endpoint. |
| `OTEL_SERVICE_NAME` | `football-app` | Resource service name. |
| `OTEL_SDK_DISABLED` | `false` | `true` disables all telemetry. |
| `OTEL_TRACES_EXPORTER` | `none` unless traces endpoint exists | Set `otlp` to enable traces. |
| `OTEL_METRICS_EXPORTER` | `none` unless metrics endpoint exists | Set `otlp` to enable metrics. |
| `OTEL_METRIC_EXPORT_INTERVAL` | `60000` ms (minimum `100`) | Periodic metric export interval. |
| `OTEL_EXPORTER_OTLP_HEADERS` | unset | Optional standard exporter auth headers (runtime only). |
| `OTEL_EXPORTER_OTLP_TIMEOUT` | unset | Optional standard exporter timeout. |

`config.py` loads `.env` from the project root when present using
`python-dotenv`; missing files or missing python-dotenv are ignored safely.
`.env` is never copied into the Docker image.

### 5.3 Page Routes — `app/routes/pages.py`

| Route | Method | Behavior |
| --- | --- | --- |
| `/` | GET | Redirect to `/matches` (no Home page). |
| `/matches` | GET | Renders `matches.html` with `active_page="matches"`. |
| `/leagues` | GET | Renders `leagues.html` with `active_page="leagues"`. |
| `/standings/<int:league_id>` | GET | Renders `standings.html` shell. If `league_id <= 0`, renders invalid-league state with HTTP 404. |

Pages render shells only; they do not call SportAPI during HTML rendering.

### 5.4 API Routes — `app/routes/api.py`

All API responses are JSON. Error responses have this shape:

```json
{
  "success": false,
  "error": {
    "code": "code_name",
    "message": "Human-readable message",
    "details": { "optional": "context" }
  }
}
```

#### `GET /health`

Returns static health JSON and never calls SportAPI:

```json
{"service": "football-hub", "status": "ok"}
```

#### `GET /api/matches`

Query parameters:

- `date` (required): valid calendar date in `YYYY-MM-DD`.
- `league_id` (optional): integer; filters by normalized competition ID.
- `status` (optional): lowercased string; matched against normalized fixture
  `status`.
- `team` (optional): lowercased substring matched against home/away team name
  and short name.

Response:

```json
{
  "success": true,
  "date": "2026-12-26",
  "count": 127,
  "filters": {
    "league_id": null,
    "status": null,
    "team": null
  },
  "data": [ /* normalized fixtures */ ]
}
```

Invalid dates and non-integer `league_id` return HTTP `400` with code
`invalid_parameter`. The frontend also applies status bucket filtering
client-side for Live/Scheduled/Finished display categories.

#### `GET /api/leagues`

Returns the six MVP competition descriptors resolved from the provider league
list. Each entry contains `key`, `name`, `matched`, and either
`provider_league` (`id`, `name`, `country`, `geo`) or `reason` + `candidates`
when no confident match was found. The matcher never invents league IDs.

#### `GET /api/standings/<int:league_id>`

Fetches `/standings/{league_id}` from the provider and returns:

```json
{
  "success": true,
  "data": {
    "league": {"id": 24, "name": "Premier League", "slug": "...", "zone": "...", "geo": "..."},
    "season": "2026/2027",
    "stage": "...",
    "format": "...",
    "table": [ /* normalized rows */ ],
    "groups": []
  }
}
```

#### `GET /api/teams/<int:team_id>/logo`

Returns validated image bytes from the provider proxy. Error behavior:

- Non-positive team ID: `400 invalid_parameter`.
- Missing configured API key: `503 missing_api_key`.
- Provider 404 or unavailable logo: `404` (missing logos may be negatively
  cached server-side), with `Cache-Control: no-store` on errors.
- Unsupported/invalid image: `502 invalid_provider_response`.

#### Error Handlers

- `SportAPIError` is converted to its normalized JSON payload/status.
- Unknown `/api/*` routes return JSON `404 not_found`; non-API 404s remain
  Flask's normal 404 behavior.
- Malformed `/api/*` request errors return JSON `400 bad_request`.

### 5.5 SportAPI Service — `app/services/sportapi.py`

This is the single place allowed to call SportAPI.ai.

#### Provider Endpoints Used

| Feature | Provider endpoint |
| --- | --- |
| Fixtures by date | `GET /fixtures/date/{YYYY-MM-DD}` |
| Single fixture | `GET /fixtures/{id}` |
| Fixture events | `GET /fixtures/{id}/events` |
| Fixture lineups | `GET /fixtures/{id}/lineups` |
| Fixture stats | `GET /fixtures/{id}/stats` |
| Leagues | `GET /leagues` |
| Standings | `GET /standings/{league_id}` |
| Team logo | `GET /teams/{id}/logo` |

The reduced UI uses fixtures by date, leagues, standings, and team logos. The
legacy fixture/events/lineups/stats helper methods remain in the service layer
for existing tests but are not exposed by any route.

#### Authentication and Request Construction

- `base_url` defaults to `https://sportapi.ai/api/` after normalization.
- Every request sends `X-Api-Key: <SPORTAPI_KEY>` only from the backend.
- `Accept` is `application/json` for data calls or an image accept header for
  logos.
- Timeouts are explicit (`SPORTAPI_TIMEOUT_SECONDS`).
- URLs use `urljoin(base_url, path.lstrip("/"))` and never accept user-supplied
  full URLs.
- IPv4 is preferred for outgoing provider connections via
  `urllib3_connection.allowed_gai_family = lambda: socket.AF_INET`, avoiding
  long IPv6 fallback waits on machines with broken IPv6 routes.

#### Normalization

`normalize_fixture()` maps provider fields into a stable internal shape:
fixture ID/date/kickoff/status/minute/stage, competition ID/name/geo/zone,
home/away teams (ID, name, short name, logo info), score fields (home/away,
halftime, penalties), winner/result, and venue name/city. Missing or invalid
values become `None`/cleaned text instead of crashing. Logo URLs are exposed as
`logo_url` only when they are absolute `http://` or `https://` URLs.

`normalize_standings()` maps league metadata, season/stage/format, and table
rows with position, team info, played/won/drawn/lost, goals for/against,
goal difference, points, form, and group. `flatten_leagues()` flattens grouped
provider league responses. `normalize_lineups()`, `normalize_stats()`, and
`normalize_event()` exist for the legacy service methods.

#### Six MVP Competitions

`MVP_COMPETITIONS` defines exactly these targets:

1. Premier League (England)
2. La Liga (Spain)
3. Serie A (Italy)
4. Bundesliga (Germany)
5. Ligue 1 (France)
6. UEFA Champions League (Europe)

`match_mvp_competitions()` scores provider league names against aliases and
country/geo hints, adds domestic/international hints, penalizes obvious
variants such as second divisions/women/youth/reserves, and only marks a match
when the best candidate has a confident score (`>= 100`) and is strictly better
than the runner-up. Otherwise it returns `matched: false` with candidate
diagnostics. This avoids guessing IDs from an unverified provider list.

#### Caching and TTL Strategy

Every provider request uses a cache key derived from the path and sorted query
parameters. `get_fixtures_by_date()` uses a dynamic TTL resolver:

- Any live fixture on the date → `CACHE_TTL_FIXTURES_LIVE` (default 75s).
- All fixtures finished and non-empty → `CACHE_TTL_FIXTURES_FINISHED` (default
  3600s).
- Other non-today dates → `CACHE_TTL_FIXTURES_OTHER_DATES` (default 1800s).
- Today with no live/finished rule matching → `CACHE_TTL_FIXTURES` (default
  300s).

Other TTLs: standings 12h default, leagues 48h default, successful logo 7 days,
missing logo 6h. A provider `304 Not Modified` reuses a cached entry when
available. Cache capacity is bounded and configurable (`CACHE_MAX_ENTRIES`,
default 1000, safe minimum 10).

#### Rate Limit / Backoff

- HTTP `429` responses parse `Retry-After` as a number when possible; invalid
  values fall back to the configured default (60s). Values are clamped to
  `1..3600` seconds.
- Backoff state is shared process-wide via a thread-safe `_BackoffState` keyed
  by base URL + cache key. It is stored outside client instances because a new
  `SportAPIClient` is constructed per request.
- Calls during active backoff do not hit the provider; they increment the
  `rate_limit_backoff_hits` custom metric and return normalized HTTP `429`
  `rate_limited` with optional `retry_after` details.
- `reset_backoff_state()` clears this state for tests.

#### Provider Error Mapping

`SportAPIError` normalizes failures:

| Condition | Application status/code |
| --- | --- |
| Missing API key | `503 missing_api_key` |
| Provider timeout | `504 provider_timeout` |
| Provider unreachable/network error | `502 provider_unreachable` |
| Invalid JSON/shape | `502 invalid_provider_response` |
| Provider payload `success: false` | `502 provider_error` |
| Provider 401 | `502 provider_unauthorized` |
| Provider 403 | `502 provider_forbidden` |
| Provider 404 | `404 not_found` |
| Provider 429 / local backoff | `429 rate_limited` |
| Provider 5xx | `502 provider_upstream_error` |
| Other provider error | `502 provider_error` |

Error responses never include the API key. Details only include bounded context
such as provider status and `retry_after`.

#### Logo Validation

`_validated_logo_mime()` accepts:

- PNG only when MIME is `image/png` and the bytes start with the PNG signature
  and contain more than the signature.
- SVG only when MIME is `image/svg+xml` (or served as that type), content is
  valid UTF-8, contains an SVG root, has no `<script`, and has no `on*=` event
  attributes.
- All other content types, empty content, oversized content (> 1 MiB), or
  invalid signatures raise `invalid_provider_response`.

### 5.6 TTL Cache — `app/services/cache.py`

`TTLCache` is a thread-safe, bounded, in-memory cache with:

- Per-entry expiration (`time.monotonic()`), optional ETag, negative-cache flag.
- Hit/miss/negative-hit/set/expired counters and `hit_ratio` metric.
- `get()` / `get_entry()` / `peek()` (`peek()` does not change hit/miss stats).
- `set()` storing values with minimum 1-second TTL.
- `get_or_compute()` single-flight request coalescing: one caller computes a
  value while concurrent callers for the same key wait on an `Event` and receive
  the same result or propagated exception. Errors never corrupt cached data.
- `set_max_entries()` runtime-safe capacity update.
- `_store()` pruning expired entries first, then evicting the oldest inserted
  entry when the cache is at capacity.
- `delete()`, `clear()`, `size()`, and `metrics()`.

### 5.7 Custom Metrics — `app/services/metrics.py`

This remains a lightweight, process-local registry focused on provider/cache
behavior. It never records credentials, headers, or full provider responses.

`MetricsRegistry` tracks:

- `provider_requests_total`
- `provider_requests_by_endpoint` — endpoint labels normalized by
  `normalize_endpoint()` so dates/IDs do not create unbounded labels
  (`/fixtures/date/:date`, `/fixtures/:id`, `/teams/:id/logo`,
  `/standings/:id`)
- `provider_errors_total` and `provider_errors_by_code`
- duration total/average/max seconds
- `rate_limit_backoff_hits`
- cache metrics from bound `TTLCache`

`FOOTBALL_HUB_METRICS_FILE` optionally writes an atomic local JSON snapshot
(tmp file + `os.replace`) for development monitoring. That file is excluded from
Docker builds and git. The module also supports running directly:

```powershell
.\venv\Scripts\python.exe -m app.services.metrics
.\venv\Scripts\python.exe -m app.services.metrics --json
.\venv\Scripts\python.exe -m app.services.metrics --file .local-metrics.json
```

### 5.8 OpenTelemetry — `app/telemetry.py`

#### Lifecycle

- `configure_telemetry(app)` is called by `create_app()`.
- If telemetry is disabled (no endpoint or `OTEL_SDK_DISABLED=true`), no
  providers are created and app extension
  `app.extensions["football_hub_telemetry"]` is `{"enabled": False}`.
- When enabled, a process-wide `TelemetryRuntime` is created once under a lock:
  `TracerProvider`, `MeterProvider`, custom instruments, and OTLP/HTTP
  exporters. Multiple Flask app instances share the same runtime but each app
  gets Flask instrumentation once.
- `RequestsInstrumentor` is enabled once per process.
- `atexit` registers `shutdown_telemetry()` to flush and shut down providers.
- `reset_telemetry_for_tests()` shuts down providers and uninstruments requests
  for test isolation.
- Telemetry initialization/instrumentation failures are caught; the app logs
  only the exception type and continues with telemetry disabled.

#### Instrumentation and Signals

- `FlaskInstrumentor.instrument_app(...)` creates server spans and official
  Flask HTTP metrics (`http.server.active_requests`,
  `http.server.request.duration`).
- `RequestsInstrumentor` creates outgoing client spans and official HTTP client
  metrics (`http.client.request.duration`).
- Custom HTTP metrics:
  - `football_hub.http.server.request.count` — counter
  - `football_hub.http.server.request.duration` — histogram in seconds
  - `football_hub.http.server.error.count` — HTTP 5xx counter
  - `football_hub.http.server.exception.count` — unhandled exception counter
- Custom metric attributes are bounded to `http.request.method`, `http.route`
  (route template or `unmatched`), `http.response.status_code`, and
  `exception.type` for exceptions.
- W3C trace context only is propagated using
  `TraceContextTextMapPropagator`; incoming `traceparent` becomes the server
  span parent, and outgoing SportAPI requests receive an updated `traceparent`
  header. Baggage is not propagated.
- Stable HTTP semantic conventions are forced with
  `OTEL_SEMCONV_STABILITY_OPT_IN=http`.

#### Span Sanitization

A sanitizing span exporter proxy is applied before export:

- Span names:
  - Server: `METHOD /route-template`, `METHOD unmatched`, or `HTTP unmatched`
    for unknown/nonstandard methods.
  - Client: HTTP method only (e.g. `GET`).
- Always dropped attributes include request/response headers, user agents, full
  URLs (`http.url`, `url.full`), raw paths/targets/queries/fragments
  (`http.target`, `url.path`, `url.query`, `url.fragment`), original raw method
  (`http.method_original` / `http.request.method_original`), exception
  messages/stacktraces, and client/server network addresses/ports as listed in
  `_ALWAYS_DROPPED_ATTRIBUTES`.
- Server spans additionally drop `server.address` / `server.port` (which can
  come from untrusted Host headers). Client spans may retain the configured
  provider host (`server.address`) but never full URLs or paths.
- Any attribute whose key matches sensitive patterns (authorization, API key,
  cookie, token, secret, password, credential, session) is dropped.
- Span status preserves the status code but clears free-form descriptions.
- Exception events retain bounded attributes such as `exception.type` and
  `exception.escaped` but drop messages and stacktraces.

#### Exporter Resilience

- `_ResilientSpanExporter` and `_ResilientMetricExporter` wrap exporters,
  catch exporter failures, log only exception type, and return failure results
  instead of raising into request handling.
- Export HTTP calls run inside `suppress_http_instrumentation()` so exporting
  telemetry cannot recursively create outgoing spans.
- When the collector is unreachable, requests still succeed; OTel may log
  export-failure warnings in the background.
- Export is opt-in direct OTLP/HTTP. No Collector, backend stack, credentials,
  or endpoint is hardcoded in the application.

---

## 6. Frontend

### 6.1 Templates

- **`base.html`**: shared HTML shell with skip link, brand/header, responsive
  mobile nav toggle, Matches/Leagues primary navigation, dark/light theme
  toggle, main content block, footer, global CSS (`style.css`, `matches.css`,
  `standings.css`), and `main.js` + `app.js` scripts. Google Fonts are loaded
  from `fonts.googleapis.com` / `fonts.gstatic.com`.
- **`matches.html`**: date controls (previous/next/today/date input), summary
  live region, league/status/team filters, clear-filters action, results
  container with initial loading state, and `FootballHub.initMatchesPage()`.
- **`leagues.html`**: `leagues-root` loading container, `<noscript>` message,
  and `leagues.js`.
- **`standings.html`**: back-to-leagues link, dynamic title/lead, invalid
  league error card (when `league_id <= 0`), loading shell with
  `data-league-id`, `<noscript>` message, and `standings.js` when valid.

### 6.2 JavaScript Behavior

#### `main.js`

- Theme toggle persisted in `localStorage` under `football-hub-theme`; falls
  back to `prefers-color-scheme: dark` and then light.
- Updates `html[data-theme]`, `aria-pressed`, and `aria-label`.
- Mobile nav toggle updates `aria-expanded`/label, closes on nav link click, and
  resets when resizing above 800px.

#### `app.js` (Matches)

- Exposes `window.FootballHub.initMatchesPage`.
- Uses only internal API routes (`/api/matches`, `/api/leagues`).
- Date defaults to `?date=YYYY-MM-DD` if valid, otherwise today; date changes
  sync back to the URL with `history.replaceState`.
- Date navigation buttons, date input, "Today", league filter, status filter,
  team search (350ms debounce + Enter), and clear filters.
- League options come from matched competitions in `/api/leagues`; if that
  request fails, the league filter stays optional and the page continues.
- Matches are grouped by competition and sorted by kickoff time; status
  buckets Live/Scheduled/Finished are filtered client-side.
- Client-side local data cache for 5 minutes keyed by `date|league_id|team`.
- Duplicate in-flight fetches are deduplicated by URL/key.
- Single-timer poller:
  - Only polls today; other dates are static.
  - Live matches: refresh every 60 seconds.
  - No live matches: discovery refresh every 10 minutes.
  - Pauses when the tab is hidden; resumes with a guarded refresh after 20+
    seconds hidden; cleans up listeners on pagehide/beforeunload.
- Rendering uses `escapeHtml()` for dynamic values; team logos use the backend
  proxy `/api/teams/<id>/logo` with an initials fallback on load error.
- Loading, empty, error, and retry states are rendered for the match list.

#### `leagues.js` (Leagues)

- Loads `/api/leagues` and renders cards for the six MVP competitions.
- Deduplicates by `key`; matched competitions become links to
  `/standings/<provider_league.id>` with "Standings available"; unmatched
  competitions render disabled "Unavailable" cards with explanatory text.
- Uses safe DOM construction (`textContent`) and friendly error states for
  missing key/503, rate limiting/429, network errors, and generic failures,
  with a "Try again" button.

#### `standings.js` (Standings)

- Reads `data-league-id` from `standings-root` and requests
  `/api/standings/<id>`.
- Renders league header metadata (competition, country/zone, season, stage,
  format).
- Prefers grouped tables when provider `groups` contain rows; otherwise renders
  `table` rows. Empty data shows "No standings available".
- Table columns: `#`, Team, P, W, D, L, GF, GA, GD, Pts.
- Team logos use `/api/teams/<id>/logo` and fall back to initials on error or
  missing ID.
- Uses safe DOM APIs/`textContent`, friendly loading/empty/error states, and a
  retry action.

### 6.3 CSS and UX

- `style.css` defines CSS variables for light (`:root`) and dark
  (`html[data-theme="dark"]`) themes, shared layout/header/footer, buttons,
  inputs, state cards, responsive breakpoints (`1120px`, `980px`, `800px`,
  `700px`, `460px`), and `prefers-reduced-motion` support.
- `matches.css` styles filters, match cards, scores, statuses, team logos,
  spinners, and responsive match grids.
- `standings.css` styles league cards, standings header/table, team logos,
  badges, and responsive table overflow.
- Accessibility basics include skip link, semantic headings/landmarks, labeled
  inputs, `aria-live` regions, keyboard-accessible buttons, and reduced-motion
  handling.

---

## 7. Data Shapes

### Normalized Fixture (excerpt)

```json
{
  "id": 12345,
  "date": "2026-12-26",
  "datetime_local": "2026-12-26 15:00:00",
  "kickoff_utc": "2026-12-26T14:00:00Z",
  "status": "scheduled",
  "minute": null,
  "stage": null,
  "competition": {
    "id": 24,
    "name": "Premier League",
    "geo": "gb-eng",
    "zone": "Europe"
  },
  "home_team": {
    "id": 10,
    "name": "Example Home",
    "short_name": "Home",
    "logo_url": "https://provider.example/logo.png",
    "logo": "https://provider.example/logo.png"
  },
  "away_team": {
    "id": 11,
    "name": "Example Away",
    "short_name": "Away",
    "logo_url": null,
    "logo": null
  },
  "score": {
    "home": null,
    "away": null,
    "halftime_home": null,
    "halftime_away": null,
    "penalty_home": null,
    "penalty_away": null
  },
  "winner": null,
  "result": null,
  "venue": {"name": null, "city": null}
}
```

### Normalized Standings Row (excerpt)

```json
{
  "position": 1,
  "team": {
    "id": 10,
    "name": "Example Team",
    "short_name": "Example",
    "slug": "example-team",
    "logo": "https://provider.example/logo.png",
    "logo_url": "https://provider.example/logo.png"
  },
  "played": 18,
  "won": 12,
  "draw": 4,
  "lost": 2,
  "goals_for": 38,
  "goals_against": 17,
  "goal_difference": 21,
  "points": 40,
  "form": ["W", "D", "W"],
  "group": null
}
```

### MVP Competition Entry

```json
{
  "key": "premier_league",
  "name": "Premier League",
  "matched": true,
  "provider_league": {
    "id": 24,
    "name": "Premier League",
    "country": "England",
    "geo": "gb-eng"
  }
}
```

Unmatched entries contain `"matched": false`, `"provider_league": null`, a
`reason`, and up to three candidate descriptors.

---

## 8. Security and Privacy

- `.env` is gitignored and excluded from Docker build context. Only placeholder
  values belong in `.env.example`.
- `SPORTAPI_KEY` is read from the runtime environment, sent only as the backend
  `X-Api-Key` header, and never returned to pages, JSON errors, logs, metrics,
  or traces.
- All provider calls are server-side; frontend JavaScript uses internal `/api/*`
  routes only.
- User inputs are validated: date format/calendar validity, integer IDs,
  positive team IDs, safe query parameter handling. Responses never construct
  provider URLs from arbitrary user input.
- Dynamic HTML in `app.js` is escaped with `escapeHtml()`; `leagues.js` and
  `standings.js` use DOM APIs and `textContent`. Team logos load through the
  backend proxy rather than raw provider URLs.
- Logo responses are validated by MIME/signature/content rules, capped at 1 MiB,
  and served with `X-Content-Type-Options: nosniff`, a sandbox CSP, and cache
  headers. Transient errors are `no-store`.
- Telemetry sanitizes spans and uses bounded metrics labels; API keys, headers,
  URLs, raw paths/queries, exception messages/stacktraces, environment values,
  and arbitrary user input are not exported.
- OpenTelemetry exporter headers (if configured with `OTEL_EXPORTER_OTLP_HEADERS`)
  are runtime-only and never hardcoded.
- Docker runs as non-root user `app` (UID/GID `10001`); `.dockerignore` excludes
  `.env`, `.env.*` except `.env.example`, tests, dev requirements, markdown
  docs, caches, and `.local-metrics.json`.

---

## 9. Docker and Deployment

### 9.1 Dockerfile

- Base image: `python:3.12-slim`.
- Environment: `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`,
  `PIP_NO_CACHE_DIR=1`, `PORT=8000`, `FLASK_ENV=production`.
- Creates non-root group/user `app` with UID/GID `10001`.
- Copies only `requirements.txt`, `app/`, and `wsgi.py` into `/app`; files are
  owned by `app:app`.
- Installs runtime dependencies only (`pip install --no-cache-dir
  --disable-pip-version-check -r requirements.txt`).
- Runs as `USER app`.
- Exposes port `8000`.
- Healthcheck: Python standard-library `urllib.request` call to
  `http://127.0.0.1:${PORT}/health` every 30s, timeout 5s, start period 10s, 3
  retries.
- Command:

```sh
exec gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 \
  --access-logfile - --error-logfile - wsgi:app
```

One Gunicorn worker keeps the process-local cache, backoff, custom metrics, and
telemetry runtime consistent; four threads handle concurrent requests safely.

### 9.2 Build and Run

```powershell
cd C:\Users\PC\Desktop\Football-App

# Build current Phase 3 image
docker build -t football-app:phase3 .

# Run with runtime environment only (telemetry disabled by default)
docker run -d --name football-app-phase3 `
  -p 8001:8000 `
  --env-file .env `
  -e FLASK_ENV=production `
  football-app:phase3
```

On this machine, normal Docker builds hit transient PyPI metadata timeouts and
the successful build command was:

```powershell
docker build --network=host -t football-app:phase3 .
```

To enable telemetry inside the container, pass standard OTel variables at
runtime, for example:

```powershell
docker run -d --name football-app-phase3 `
  -p 8001:8000 `
  --env-file .env `
  -e FLASK_ENV=production `
  -e OTEL_EXPORTER_OTLP_ENDPOINT=https://your-otel-collector.example.com:4318 `
  -e OTEL_SERVICE_NAME=football-app `
  football-app:phase3
```

Never pass or bake real credentials into the Dockerfile or image.

### 9.3 Verified Phase 3 Container Results

Last verified on 2026-12-27:

- Image: `football-app:phase3`, ID `8e24cc2c624c785b5d2d12d3b8b42865316bac3474d93b760552a68cc0255a7c`,
  ~208 MB.
- Phase 2 container `football-app` (`football-app:phase2`) remains running and
  healthy on port `8000`.
- Phase 3 container `football-app-phase3` runs healthy on port `8001` mapped to
  container port `8000`.
- Non-root user confirmed: `app`, UID/GID `10001`.
- `/health`, `/matches`, `/leagues`, `/standings/24`, all 3 CSS files, and all
  4 JS files returned HTTP `200`.
- Real SportAPI checks succeeded: `/api/leagues` returned 6 competitions,
  `/api/matches?date=2026-12-26` returned 127 fixtures, and
  `/api/standings/24` returned 20 rows for Premier League.
- Telemetry default in container process: `{"enabled": False}`.
- API key was absent from image env, image history, container logs, page/API
  responses, and `/app` `.env*` files.
- A temporary container with an unreachable OTLP endpoint stayed running and
  returned `200` for repeated `/health` and `/matches` requests; export failure
  was logged without traceback or key leakage.

---

## 10. Testing

### Command

```powershell
cd C:\Users\PC\Desktop\Football-App
$env:PYTHONDONTWRITEBYTECODE='1'
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Latest result: **`148 passed`**.

### Test Distribution by File

| File | Tests | Focus |
| --- | ---: | --- |
| `tests/test_app.py` | 5 | App factory, page redirects/rendering smoke checks |
| `tests/test_api_routes.py` | 10 | API validation, filtering, response/error shapes, health |
| `tests/test_config.py` | 25 | Config parsing, cache capacity, telemetry env/endpoints/validation |
| `tests/test_sportapi_service.py` | 19 | Provider requests, normalization, error mapping, missing key |
| `tests/test_phase5_leagues_standings.py` | 13 | MVP competition matching, leagues/standings behavior |
| `tests/test_phase6_optimization.py` | 26 | Cache, coalescing, TTL, backoff, custom metrics |
| `tests/test_team_logos.py` | 28 | Logo fetch/validation/cache/ETag and frontend harness |
| `tests/test_frontend_pages.py` | 9 | Page shells, JS/Node harnesses, UI regressions |
| `tests/test_telemetry.py` | 13 | OTel init idempotency, metrics, errors, SportAPI tracing, sanitization, disabled/unavailable modes |

### Test Isolation (`tests/conftest.py`)

An autouse fixture resets process-local state before and after every test:

- Clears shared `TTLCache` and restores `CACHE_MAX_ENTRIES`.
- Resets shared 429 backoff state.
- Removes `OTEL_*` environment variables for the test (restored by monkeypatch).
- Calls `reset_telemetry_for_tests()` to shut down providers, uninstrument
  requests, and prevent cross-test leakage.

Provider HTTP calls in tests are mocked; tests never consume real SportAPI
quota. Node-based harness tests (`frontend_harness.js`,
`logo_frontend_harness.js`) exercise frontend behavior with deterministic
fixtures.

### Telemetry Test Coverage Highlights

- Disabled by default; explicit `OTEL_SDK_DISABLED`; individual signal disable.
- Single initialization across multiple Flask app instances.
- Request count/duration/method/route/status metrics and 5xx error counters.
- Unhandled exceptions including propagated exceptions; sanitized error spans.
- Outgoing SportAPI client span parent/child linkage and W3C `traceparent`
  extraction/injection.
- Exclusion of query strings, secrets, headers, full URLs, paths, exception
  messages, and arbitrary request methods.
- Endpoint path resolution and signal-specific endpoint preservation.
- Init failure resilience, unavailable collector resilience, resilient wrapper
  exporters, and existing custom metrics preservation.

---

## 11. Local Development and Troubleshooting

### Setup

```powershell
cd C:\Users\PC\Desktop\Football-App
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Edit `.env` locally and set `SPORTAPI_KEY`. Never commit `.env` or paste real
keys into logs/docs.

### Run Locally

```powershell
# Flask development server
.\venv\Scripts\python.exe -m flask --app wsgi run --port 8000

# Optional local metrics snapshot
$env:FOOTBALL_HUB_METRICS_FILE = ".local-metrics.json"
```

Open <http://localhost:8000/>. Without `SPORTAPI_KEY`, pages still render and
`/health` succeeds, but data API calls return normalized `503 missing_api_key`
errors and the UI shows a friendly configuration message.

### Common Behaviors

- **Provider returns 429:** client enters shared local backoff and returns
  `429 rate_limited`; UI shows "Too many requests".
- **Provider unavailable/timeout:** API returns `502`/`504` normalized errors;
  UI shows temporary-unavailable/error state with retry.
- **Missing logo:** logo route returns `404` and negative-caches the miss;
  frontend shows team initials fallback.
- **Telemetry endpoint unreachable:** app continues normally; OTel may log
  background export-failure warnings. Set `OTEL_SDK_DISABLED=true` or unset all
  `OTEL_*` endpoints to fully disable export.

---

## 12. Project Phases and Built/Changed Files

### Phase 1 — Pre-Docker Fixes

- Shared thread-safe `_BackoffState` for 429 backoff across per-request clients.
- Centralized `Config.CACHE_MAX_ENTRIES` (default 1000) with safe fallback.
- `.dockerignore` excludes local metrics and secrets.
- `AGENTS.md` rewritten with scope/security/testing rules.
- Legacy service helpers retained untouched and unexposed.

### Phase 2 — Docker Containerization

- Added `Dockerfile`, `requirements-dev.txt`, `README.md`.
- Runtime-only `requirements.txt`; tests/dev tooling kept out of image.
- Non-root `app` UID/GID `10001`, Gunicorn 1 worker/4 threads, stdlib
  `/health` healthcheck, runtime `.env` injection.
- Built and verified `football-app:phase2`.

### Phase 3 — OpenTelemetry Observability

Created:

- `app/telemetry.py` — OTel runtime, metrics, tracing, sanitizer, resilience.
- `tests/test_telemetry.py` — 13 telemetry tests.

Modified:

- `app/__init__.py` — calls `configure_telemetry(app)` in `create_app()`.
- `app/config.py` — `_get_bool`, `_resolve_otlp_endpoint`,
  `get_telemetry_config`.
- `requirements.txt` — pinned `opentelemetry-api/sdk/exporter-otlp-proto-http`
  `1.46.2`, `opentelemetry-instrumentation-flask/requests` `0.67b2`.
- `tests/conftest.py` — telemetry reset and `OTEL_*` test isolation.
- `tests/test_config.py` — telemetry configuration tests.
- `.env.example` — commented standard `OTEL_*` placeholders.
- `README.md` — observability documentation and `phase3` Docker tag.
- `AGENTS.md` — updated approved stack, telemetry security rules, Docker rules.

Unchanged by Phase 3:

- `app/services/metrics.py` (custom metrics preserved).
- `Dockerfile` (Phase 2 file reused; new OTel deps installed via
  `requirements.txt`).

Earlier Phase 1/2 working-tree changes also present in the repo:

- Modified: `.dockerignore`, `app/services/cache.py`,
  `app/services/sportapi.py`, `tests/test_api_routes.py`,
  `tests/test_team_logos.py`.
- Untracked/new: `Dockerfile`, `README.md`, `requirements-dev.txt`,
  `tests/test_config.py`.

---

## 13. Limitations and Operational Notes

- No database, Redis, queues, user accounts, authentication, or persistence.
  Cache/backoff/metrics/telemetry state lives in one Python process.
- Docker intentionally uses one Gunicorn worker. Increasing `--workers` would
  create separate in-process caches/backoff/metrics/telemetry providers per
  worker.
- Telemetry has no persistent retry queue; if the collector is down or the
  process exits without flushing, telemetry batches may be dropped. The app
  intentionally prioritizes serving traffic over telemetry delivery.
- OpenTelemetry instrumentation uses stable HTTP semantic conventions and
  sanitized spans; automatic OTel metric attributes are constrained by stable
  semconv and regression-tested, while custom app metrics use explicit bounded
  labels.
- No Collector, Prometheus, Grafana, Jaeger, or cloud observability stack is
  bundled; configure any OTLP/HTTP-compatible endpoint externally if desired.
- Logo SVG validation rejects scripts and event attributes but is intentionally
  lightweight; it is not a full HTML/SVG sanitizer. Response CSP sandbox and
  MIME validation reduce risk, and only trusted provider bytes are fetched
  server-side.
- The legacy fixture/events/lineups/stats service methods remain for existing
  tests only; they are not exposed by any route and must not be wired into the
  reduced UI without explicit approval.
- Historical provider/logo verification notes are in `LOGO_NOTES.md` and
  `PHASE6_NOTES.md`.
