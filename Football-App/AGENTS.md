# AGENTS.md — Football Hub (Football-App)

## Scope

This project is a reduced edition of Football Hub containing only:

- **Matches** (`/matches`): fixtures/results by date, with league, status, and team filters.
- **Leagues** (`/leagues`): the six configured MVP competitions with links to standings.
- **Standings** (`/standings/<league_id>`): league tables from verified provider data.

`/` redirects to `/matches`. There is intentionally no Home page and no Match
Details page: do not add routes, templates, scripts, APIs, or navigation for
match details, events, lineups, or match statistics. The service layer retains
some legacy fixture/events/lineups/stats helpers used only by existing tests;
they are not exposed by any route and must not be wired into pages without
approval.

The application is public, database-free, and authentication-free. Do not add
accounts, favorites, comments, predictions, notifications, admin features, or
unrequested functionality. Keep it small, readable, and maintainable.

## Stack

- Python + Flask app factory (`app/__init__.py`), entry point `wsgi.py`.
- Jinja2 templates, vanilla JavaScript, CSS variables for dark/light themes.
- Provider: SportAPI.ai via the centralized backend client in
  `app/services/sportapi.py`.
- In-process `TTLCache` (`app/services/cache.py`) for fixtures, leagues,
  standings, and team logos; process-local metrics in `app/services/metrics.py`.
- OpenTelemetry (Phase 3, approved): `app/telemetry.py` provides opt-in OTLP/HTTP
  HTTP metrics, error tracking, and Flask + outgoing SportAPI tracing using the
  official OpenTelemetry packages. Telemetry is initialized once per process via
  `create_app()` and stays disabled unless a standard `OTEL_*` endpoint is set.
- Tests: pytest, plus Node-based frontend harnesses in `tests/`.
- Production server (Docker): Gunicorn, pinned in `requirements.txt`.

Do not introduce React, frontend build systems, databases, Redis, queues,
Kubernetes manifests, an observability stack/Collector/agent, or CI workflows
unless explicitly approved. Keep the existing OpenTelemetry integration unless
a change is explicitly requested.

## Routes and APIs

Page routes (`app/routes/pages.py`):

- `GET /` — 302 redirect to `/matches`.
- `GET /matches`
- `GET /leagues`
- `GET /standings/<int:league_id>`

Internal API routes (`app/routes/api.py`):

- `GET /health` — static process health JSON; must never call the provider.
- `GET /api/matches?date=YYYY-MM-DD[&league_id=&status=&team=]`
- `GET /api/leagues`
- `GET /api/standings/<int:league_id>`
- `GET /api/teams/<int:team_id>/logo` — backend logo proxy with validation,
  caching, ETag/304 support, and safe response headers.

Removed routes such as `/match/<id>` and `/api/matches/<id>`, `/events`,
`/lineups`, `/stats` must remain 404.

## SportAPI.ai Integration Rules

Verified endpoints only (see `LOGO_NOTES.md` and `PHASE6_NOTES.md` for historical
verification notes):

- `GET /fixtures/date/{YYYY-MM-DD}`
- `GET /leagues`
- `GET /standings/{league_id}`
- `GET /teams/{id}/logo`

Rules:

- Keep all provider HTTP calls inside `app/services/sportapi.py`; never call
  SportAPI.ai directly from templates or frontend JavaScript.
- Read the key from `SPORTAPI_KEY`; read the base URL from
  `SPORTAPI_BASE_URL` (default `https://sportapi.ai/api`).
- Send the key only in the backend `X-Api-Key` header. Never log, render, or
  return the key, and never put it in HTML, JS, JSON errors, or metrics.
- Always pass explicit request timeouts (`SPORTAPI_TIMEOUT_SECONDS`).
- Handle missing key, timeouts, connection errors, invalid JSON/shapes,
  401/403/404/429/5xx cleanly as normalized JSON errors. Do not fabricate data.
- Treat optional/null fixture/team fields as optional; never crash rendering.
- Preserve Retry-After handling and the shared process-local 429 backoff.
- Cache provider responses through the shared `TTLCache`; keep cache/backoff
  state process-local (each Gunicorn worker has its own state).
- Configuration belongs in `app/config.py`; `CACHE_MAX_ENTRIES` is centralized
  there with the default 1000. Do not read config env vars ad hoc elsewhere.
- The provider requests in tests must always be mocked; never consume real API
  quota in automated tests.

## Security and Configuration

- `.env` is local-only and gitignored; never commit it or copy it into an
  image. `.env.example` must contain placeholders only.
- Required runtime env: `SPORTAPI_KEY` (provider data), `PORT` (default 8000).
  Optional: `FLASK_ENV`, `SPORTAPI_BASE_URL`, `SPORTAPI_TIMEOUT_SECONDS`,
  cache TTLs, `CACHE_MAX_ENTRIES`, and standard `OTEL_*` telemetry settings.
  Never print real secret values or telemetry exporter credentials.
- Telemetry is opt-in and must stay disabled when no OTLP endpoint is configured
  or `OTEL_SDK_DISABLED=true`; the app must keep serving requests when the
  collector/exporter is unavailable. Do not hardcode collector addresses or
  credentials.
- Never export API keys, auth/cookie/request/response headers, full URLs, raw
  query strings/paths, environment variables, actor/client addresses, arbitrary
  user input, or exception messages/stacktraces to metrics, traces, or logs.
  Metrics labels must be bounded (HTTP method, route template or `unmatched`,
  status code) using the stable HTTP semantic conventions.
- The app must start without `SPORTAPI_KEY`; data pages show a friendly
  configuration error and `/health` still succeeds.
- `get_config()` defaults to production (`DEBUG=False`). Do not run with debug
  enabled in production/containers.
- Serve team logos only through the backend proxy, validate content type/bytes,
  and keep restrictive security headers.
- Use Jinja auto-escaping and safe DOM rendering (`textContent`/escaping); do
  not mark untrusted provider content as safe HTML.
- Validate user-supplied dates, IDs, and query params before use.
- Do not hardcode secrets or use the default `SECRET_KEY` for real sessions
  (sessions are not currently used).

## Frontend and UX Rules

- Keep the shared layout, responsive design, dark/light theme toggle, and
  Matches/Leagues navigation.
- No UI redesigns or new features unless explicitly requested.
- Match cards are non-clickable (no match detail links).
- Every data-driven page must have loading, empty, and error states.
- Use internal `/api/*` routes only; avoid polling when not needed and preserve
  existing polling/visibility cleanup behavior.
- Show team logos via `/api/teams/<id>/logo`, with initials fallback when a logo
  is missing or fails.
- Keep accessibility basics: semantic HTML, labels, keyboard focus, live regions.

## Testing Expectations

Run the full suite before claiming completion:

```powershell
cd C:\Users\PC\Desktop\Football-App
.\venv\Scripts\python.exe -m pytest -q
```

- Node is required for the frontend/logo harness tests; keep mocks deterministic
  and never call the live provider.
- Add or update regression tests for every bug fix or behavior change.
- Do not weaken, skip, or delete existing tests just to get a pass. If a test
  must change, explain why and preserve its intent.
- Report the exact command run and actual result (passed/failed/skipped counts).
- Keep config tests covering invalid values and centralized wiring.
- Keep telemetry tests deterministic with in-memory exporters and mocked
  provider requests; never depend on a live collector or consume API quota.

## Docker Rules

The Docker image is maintained from Phase 2 (extended with runtime OTel
dependencies in Phase 3):
- Base image: small maintained Python (prefer `python:3.12-slim`).
- Install pinned `requirements.txt`; keep test-only dependencies out of the
  runtime image if practical.
- Run with Gunicorn (not Flask dev server), bound to `0.0.0.0`, honoring
  `PORT` (default 8000).
- Run as a non-root user.
- Add a `HEALTHCHECK` using `/health` (it must not depend on the provider).
- Pass `SPORTAPI_KEY` at runtime via environment/secret; never bake `.env` in.
  Telemetry is disabled by default in the image; optional OTLP settings are
  supplied at runtime through standard `OTEL_*` environment variables.
- Keep `.env`, `.env.*` (except `.env.example` if desired), `venv/`, `.git`,
  caches, tests, local metrics files (`.local-metrics.json`), and local docs
  excluded via `.dockerignore`.
- Prefer one Gunicorn worker (or explicitly document/accept per-worker cache
  duplication) because cache/backoff are in-process.
- Do not add a Collector or observability stack to the image/Compose unless
  explicitly approved. The app exports OTLP/HTTP directly to a configured
  endpoint.
- Verify provider calls, logos, `/health`, and the three pages inside the
  running container using mocked or minimal real requests without printing
  secrets.
- Always test image build/run commands locally and document them in README.

## Phase Discipline and Workflow

- Work in small, verifiable phases. Stop after each phase and wait for approval
  before starting the next.
- Inspect existing files before editing. Never modify
  `C:\Users\PC\Desktop\Football-Live`; work only in `Football-App`.
- Do not refactor unrelated code or preserve/expand dead functionality without
  a concrete need.
- If a change is optional or risky, prefer leaving working behavior intact and
  report the tradeoff.
- After each phase report: files changed, what now works, exact tests/commands
  run and results, remaining blockers/decisions, and the next recommended step.
- Do not claim tests pass unless they were actually run. Do not hide failures.
- Do not create AWS resources or deployment infrastructure unless explicitly
  requested.
