# Football Center (Football-App)

A small, public, database-free Flask web application for football fixtures,
competitions, and league tables. The application has exactly three features:

- **Matches** (`/matches`): fixtures and results by date.
- **Leagues** (`/leagues`): the configured competitions.
- **Standings** (`/standings/<league_id>`): league tables.

`/` redirects to `/matches`. Data is provided by SportAPI.ai through a
centralized backend client, with in-process caching and 429 backoff. There are
no user accounts and no database.

## Required software

- Python 3.11 or newer (the container uses Python 3.12).
- Node.js (only needed for the frontend/logo harness tests).
- Git.
- Docker Desktop (or Docker Engine) for container use.
- A SportAPI.ai API key for live football data.

## Local setup on Windows PowerShell

```powershell
cd C:\Users\PC\Desktop\Football-App

# Create and activate a virtual environment
python -m venv venv
.\venv\Scripts\Activate.ps1

# Install runtime and development dependencies
python -m pip install -r requirements-dev.txt

# Create your local environment file from the example
Copy-Item .env.example .env
```

Edit `.env` and replace `your_sportapi_key_here` with your real key. Never
commit `.env` and never paste real keys into commands, logs, or documentation.

## Local application startup

With the virtual environment active:

```powershell
# Flask development server
python -m flask --app wsgi run --port 8000
```

Open <http://localhost:8000/>. The application starts even without
`SPORTAPI_KEY`, but data requests will show a configuration error until a key
is supplied. Local development uses the Flask server; Gunicorn is used inside
the Linux Docker container.

## Running tests

```powershell
cd C:\Users\PC\Desktop\Football-App
.\venv\Scripts\python.exe -m pytest -q
```

The full suite mocks all SportAPI.ai calls; tests do not consume provider
quota. Node is required for the frontend/logo harness tests. Telemetry tests use
in-memory exporters and never require a live collector.

## Observability (OpenTelemetry)

Phase 3 adds official OpenTelemetry integration in `app/telemetry.py`,
initialized through `create_app()`. It covers:

- **HTTP metrics**: request count, duration histogram, method, route template
  (or `unmatched`), status code, and HTTP 5xx error count, plus official Flask
  server metrics and outgoing HTTP client metrics.
- **Error tracking**: HTTP 5xx responses and unhandled application exceptions
  (exception type only), with error status on the server trace.
- **Distributed tracing**: Flask server spans and outgoing SportAPI.ai client
  spans, linked as parent/child. Incoming W3C `traceparent` context is honored
  and propagated to outgoing provider requests.
- The existing process-local custom metrics in `app/services/metrics.py` remain
  unchanged and available alongside OpenTelemetry metrics.

Telemetry is **opt-in and disabled by default**. No collector is bundled or
hardcoded; when configured, the app exports directly over OTLP/HTTP using the
standard OpenTelemetry environment variables. If no endpoint is set, or if
`OTEL_SDK_DISABLED=true`, no provider is initialized and the app runs normally.
If a collector is unreachable or slow, exports fail in the background without
breaking requests.

| Variable | Purpose |
| --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Shared OTLP/HTTP base URL. The app appends `/v1/traces` and `/v1/metrics`. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Optional explicit traces URL; used verbatim. |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | Optional explicit metrics URL; used verbatim. |
| `OTEL_SERVICE_NAME` | Resource service name (default `football-app`). |
| `OTEL_SDK_DISABLED` | `true` disables all telemetry even if endpoints are set. |
| `OTEL_TRACES_EXPORTER` / `OTEL_METRICS_EXPORTER` | Set to `none` to disable an individual signal; `otlp` when configured. |
| `OTEL_METRIC_EXPORT_INTERVAL` | Metric export interval in milliseconds (default `60000`, minimum `100`). |
| `OTEL_EXPORTER_OTLP_HEADERS` | Optional standard OTLP exporter auth headers, supplied at runtime only. |
| `OTEL_EXPORTER_OTLP_TIMEOUT` | Optional standard exporter timeout in seconds. |

Sensitive and high-cardinality data is excluded from exported telemetry: no
API keys, auth/request/response headers, environment variables, full URLs, raw
query strings or paths, client addresses/ports, arbitrary user input, or
exception messages/stacktraces. Server span names use the matched route
template or a bounded `unmatched` label; outgoing spans use the HTTP method
only.

Example local run with telemetry (use your own collector URL):

```powershell
$env:OTEL_EXPORTER_OTLP_ENDPOINT = "https://your-otel-collector.example.com:4318"
$env:OTEL_SERVICE_NAME = "football-app"
.\venv\Scripts\python.exe -m flask --app wsgi run --port 8000
```

Remove the `OTEL_*` variables (or set `OTEL_SDK_DISABLED=true`) to disable
telemetry again.

## Docker image build

The image installs only `requirements.txt` (runtime dependencies, including
Flask, Gunicorn, python-dotenv, requests, and the OpenTelemetry SDK/exporter and
Flask/requests instrumentation packages). Development dependencies such as
pytest are in `requirements-dev.txt`.

```powershell
cd C:\Users\PC\Desktop\Football-App
docker build -t football-app:phase3 .
```

`.dockerignore` excludes `.env`, `.env.*` (except `.env.example`), `.git`,
`venv/`, caches, tests, and local files from the build context. The Dockerfile
copies only `requirements.txt`, `app/`, and `wsgi.py`; `.env` is never copied
into the image.

## Docker container run

Start the container with production settings, port 8000, and the API key
injected at runtime from your local `.env` file. Telemetry stays disabled
unless you also pass `OTEL_*` variables at runtime (for example through
`--env-file` or `-e`):

```powershell
docker run -d --name football-app `
  -p 8000:8000 `
  --env-file .env `
  -e FLASK_ENV=production `
  football-app:phase3
```

To enable telemetry for the container against your own OTLP/HTTP endpoint:

```powershell
docker run -d --name football-app `
  -p 8000:8000 `
  --env-file .env `
  -e FLASK_ENV=production `
  -e OTEL_EXPORTER_OTLP_ENDPOINT=https://your-otel-collector.example.com:4318 `
  -e OTEL_SERVICE_NAME=football-app `
  football-app:phase3
```

`--env-file .env` supplies environment variables to the container process at
runtime only; it does not copy the file into the image, does not expose the key
in command-line arguments or shell history, and Docker does not print the
values. The explicit `-e FLASK_ENV=production` overrides any development value
in the local `.env` file.

If secure runtime injection is managed by a secrets manager or orchestrator,
provide `SPORTAPI_KEY` there in the same way. Never put a real key in the
Dockerfile, source code, image layers, or documentation.

## Port configuration

The container listens on `PORT`, defaulting to 8000, and exposes port 8000.
To use a different host port:

```powershell
docker run -d --name football-app -p 8080:8000 --env-file .env -e FLASK_ENV=production football-app:phase3
```

To change the port inside the container as well:

```powershell
docker run -d --name football-app -p 8080:9000 --env-file .env -e FLASK_ENV=production -e PORT=9000 football-app:phase3
```

## Health check verification

The image defines a Docker `HEALTHCHECK` that calls the internal `/health`
endpoint with Python's standard library every 30 seconds. `/health` does not
call SportAPI.ai.

```powershell
# Docker health status (wait for "healthy" after startup)
docker inspect --format '{{.State.Health.Status}}' football-app

# Direct endpoint check from the host
Invoke-RestMethod http://localhost:8000/health
```

Expected response:

```json
{"service": "football-hub", "status": "ok"}
```

## Container stop and removal

```powershell
docker stop football-app
docker rm football-app
```

To remove the built image as well:

```powershell
docker rmi football-app:phase3
```
