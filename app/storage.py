"""Standard-library SQLite persistence layer and runtime health server for sensor measurements."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.util
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading
from typing import Any, Literal
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_DB_PATH = "/tmp/measurements.db"
_MAX_REQUEST_BYTES = 1024 * 1024

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor TEXT NOT NULL CHECK (length(trim(sensor)) > 0),
    value REAL NOT NULL CHECK (typeof(value) IN ('integer', 'real'))
)
"""


@dataclass(frozen=True, slots=True)
class Measurement:
    """Immutable domain record representing a persisted sensor measurement."""

    id: int
    sensor: str
    value: float

    def to_dict(self) -> dict[str, int | str | float]:
        return {
            "id": self.id,
            "sensor": self.sensor,
            "value": self.value,
        }


class HealthState(str, Enum):
    """Deterministic lifecycle states for service health evaluation."""

    STARTING = "STARTING"
    HEALTHY = "HEALTHY"
    UNHEALTHY = "UNHEALTHY"
    STOPPED = "STOPPED"


_ALLOWED_HEALTH_TRANSITIONS: dict[HealthState, frozenset[HealthState]] = {
    HealthState.STARTING: frozenset(
        {
            HealthState.STARTING,
            HealthState.HEALTHY,
            HealthState.UNHEALTHY,
            HealthState.STOPPED,
        }
    ),
    HealthState.HEALTHY: frozenset(
        {
            HealthState.HEALTHY,
            HealthState.UNHEALTHY,
            HealthState.STOPPED,
        }
    ),
    HealthState.UNHEALTHY: frozenset(
        {
            HealthState.UNHEALTHY,
            HealthState.HEALTHY,
            HealthState.STOPPED,
        }
    ),
    HealthState.STOPPED: frozenset(),
}


def transition_health_state(current: HealthState, target: HealthState) -> HealthState:
    """Validate and return the next health state according to the transition table."""
    allowed = _ALLOWED_HEALTH_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise ValueError(f"Invalid health state transition: {current.value} -> {target.value}")
    return target


@dataclass(frozen=True, slots=True)
class HealthCheckResult:
    """Impossible-state-guarded result of a storage-backed service health check."""

    status: Literal["ok", "unhealthy"]
    healthy: bool
    state: HealthState
    database: Literal["ok", "error"]
    checked_at: str
    source: str = "sqlite_probe"
    freshness_window_seconds: int = 5
    detail: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.checked_at, str) or not self.checked_at.strip():
            raise ValueError("checked_at timestamp must be a non-empty string")
        if self.freshness_window_seconds <= 0:
            raise ValueError("freshness_window_seconds must be positive")
        if self.healthy:
            if (
                self.status != "ok"
                or self.state != HealthState.HEALTHY
                or self.database != "ok"
                or self.detail is not None
            ):
                raise ValueError(
                    "Healthy result requires status='ok', state=HEALTHY, database='ok', and detail=None"
                )
        else:
            if (
                self.status != "unhealthy"
                or self.state != HealthState.UNHEALTHY
                or self.database != "error"
                or not isinstance(self.detail, str)
                or not self.detail.strip()
            ):
                raise ValueError(
                    "Unhealthy result requires status='unhealthy', state=UNHEALTHY, database='error', and detail"
                )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "healthy": self.healthy,
            "state": self.state.value,
            "database": self.database,
            "checked_at": self.checked_at,
            "source": self.source,
            "freshness_window_seconds": self.freshness_window_seconds,
        }
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


def get_db_path(db_path: str | os.PathLike[str] | None = None) -> str:
    """Resolve the SQLite database path from argument, DB_PATH env var, or default."""
    if db_path is not None:
        explicit = os.fspath(db_path).strip()
        if explicit:
            return explicit

    env_path = os.environ.get("DB_PATH", "").strip()
    if env_path:
        return env_path

    return DEFAULT_DB_PATH


def validate_measurement_input(sensor: Any, value: Any) -> tuple[str, float]:
    """Validate and normalize sensor name and numeric measurement value."""
    if not isinstance(sensor, str) or not sensor.strip():
        raise ValueError("sensor must be a non-empty string")

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a finite number")

    numeric_value = float(value)
    if not math.isfinite(numeric_value):
        raise ValueError("value must be a finite number")

    return sensor.strip(), numeric_value


def _connect(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    resolved = get_db_path(db_path)
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(resolved)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_CREATE_TABLE_SQL)


def init_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """Initialize the SQLite database and measurements table. Returns resolved path."""
    resolved = get_db_path(db_path)
    with closing(_connect(resolved)) as conn:
        with conn:
            _ensure_schema(conn)
    return resolved


def insert_measurement(
    sensor: str,
    value: int | float,
    db_path: str | os.PathLike[str] | None = None,
) -> dict[str, int | str | float]:
    """Validate and persist a single sensor measurement, returning the stored record."""
    normalized_sensor, normalized_value = validate_measurement_input(sensor, value)
    with closing(_connect(db_path)) as conn:
        with conn:
            _ensure_schema(conn)
            cursor = conn.execute(
                "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                (normalized_sensor, normalized_value),
            )
            row_id = cursor.lastrowid
            if row_id is None:
                raise RuntimeError("Failed to retrieve inserted measurement id")

    record = Measurement(id=int(row_id), sensor=normalized_sensor, value=normalized_value)
    return record.to_dict()


def list_measurements(
    db_path: str | os.PathLike[str] | None = None,
) -> list[dict[str, int | str | float]]:
    """Return all persisted measurements ordered by ascending id."""
    with closing(_connect(db_path)) as conn:
        with conn:
            _ensure_schema(conn)
        rows = conn.execute(
            "SELECT id, sensor, value FROM measurements ORDER BY id ASC"
        ).fetchall()

    return [
        Measurement(
            id=int(row["id"]),
            sensor=str(row["sensor"]),
            value=float(row["value"]),
        ).to_dict()
        for row in rows
    ]


def _utc_now_iso(clock: Callable[[], datetime] | None = None) -> str:
    current = clock() if clock is not None else datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat()


def check_storage_health(
    db_path: str | os.PathLike[str] | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
) -> HealthCheckResult:
    """Execute a live SQLite readiness query and return a validated HealthCheckResult."""
    checked_at = _utc_now_iso(clock)
    try:
        with closing(_connect(db_path)) as conn:
            with conn:
                _ensure_schema(conn)
            row = conn.execute("SELECT 1 AS ok").fetchone()
            if row is None or int(row["ok"]) != 1:
                raise sqlite3.OperationalError("SQLite readiness probe returned unexpected row")
    except (sqlite3.Error, OSError, ValueError) as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        return HealthCheckResult(
            status="unhealthy",
            healthy=False,
            state=HealthState.UNHEALTHY,
            database="error",
            checked_at=checked_at,
            detail=detail,
        )

    return HealthCheckResult(
        status="ok",
        healthy=True,
        state=HealthState.HEALTHY,
        database="ok",
        checked_at=checked_at,
    )


def evaluate_http_health(
    url: str = "http://127.0.0.1:8000/health",
    timeout: float = 3.0,
) -> tuple[bool, str]:
    """Probe an HTTP health endpoint and require HTTP 200 with a healthy JSON payload."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/json"},
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            status_code = int(response.status)
            raw_body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        error_body = ""
        try:
            error_body = exc.read().decode("utf-8", errors="replace").strip()
        except OSError:
            error_body = ""
        suffix = f" ({error_body})" if error_body else ""
        return False, f"UNHEALTHY: GET {url} returned HTTP {exc.code}{suffix}"
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        return False, f"UNHEALTHY: GET {url} unreachable: {exc}"

    if status_code != 200:
        return False, f"UNHEALTHY: GET {url} returned HTTP {status_code}"

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        return False, f"UNHEALTHY: GET {url} returned invalid JSON: {exc}"

    if not isinstance(payload, dict):
        return False, f"UNHEALTHY: GET {url} returned non-object JSON payload"

    status_field = payload.get("status")
    healthy_field = payload.get("healthy")
    is_healthy_payload = (
        status_field in ("ok", "healthy", "up", "UP") and healthy_field is not False
    ) or (
        healthy_field is True and status_field not in ("unhealthy", "error", "down", "DOWN")
    )
    if not is_healthy_payload:
        return False, f"UNHEALTHY: GET {url} reported degraded payload: {raw_body.strip()}"

    return True, f"HEALTHY: GET {url} returned HTTP 200 ({status_field or 'healthy'})"


class _AppHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server carrying scoped SQLite configuration and clock dependency."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        db_path: str,
        clock: Callable[[], datetime] | None = None,
        quiet: bool = False,
    ) -> None:
        self.db_path = db_path
        self.clock = clock
        self.quiet = quiet
        self.health_state = HealthState.STARTING
        self._state_lock = threading.Lock()
        super().__init__(server_address, handler_cls)

    def record_health_state(self, next_state: HealthState) -> HealthState:
        with self._state_lock:
            if self.health_state != HealthState.STOPPED:
                self.health_state = transition_health_state(self.health_state, next_state)
            return self.health_state


class _AppRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler exposing /health and /measurements endpoints."""

    server: _AppHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        if not self.server.quiet:
            super().log_message(fmt, *args)

    def _send_json(self, status_code: int, payload: Any, *, head_only: bool = False) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            if not head_only:
                self.wfile.write(encoded)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _handle_get_or_head(self, *, head_only: bool) -> None:
        route = urllib.parse.urlsplit(self.path).path
        if route == "/health":
            result = check_storage_health(self.server.db_path, clock=self.server.clock)
            self.server.record_health_state(result.state)
            status_code = 200 if result.healthy else 503
            self._send_json(status_code, result.to_dict(), head_only=head_only)
            return

        if route in ("/measurements", "/api/measurements"):
            try:
                records = list_measurements(self.server.db_path)
            except (sqlite3.Error, OSError) as exc:
                self._send_json(
                    503,
                    {"status": "error", "detail": str(exc)},
                    head_only=head_only,
                )
                return
            self._send_json(200, records, head_only=head_only)
            return

        self._send_json(404, {"detail": "Not Found"}, head_only=head_only)

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle_get_or_head(head_only=True)

    def do_GET(self) -> None:  # noqa: N802
        self._handle_get_or_head(head_only=False)

    def do_POST(self) -> None:  # noqa: N802
        route = urllib.parse.urlsplit(self.path).path
        if route not in ("/measurements", "/api/measurements"):
            self._send_json(404, {"detail": "Not Found"})
            return

        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_json(400, {"detail": "Missing Content-Length header"})
            return
        try:
            content_length = int(raw_length)
        except ValueError:
            self._send_json(400, {"detail": "Invalid Content-Length header"})
            return
        if content_length < 0:
            self._send_json(400, {"detail": "Negative Content-Length header"})
            return
        if content_length > _MAX_REQUEST_BYTES:
            self._send_json(413, {"detail": "Request payload too large"})
            return

        raw_body = self.rfile.read(content_length).decode("utf-8", errors="replace")
        try:
            body = json.loads(raw_body)
        except json.JSONDecodeError:
            self._send_json(400, {"detail": "Invalid JSON body"})
            return
        if not isinstance(body, dict):
            self._send_json(400, {"detail": "Request body must be a JSON object"})
            return

        try:
            created = insert_measurement(
                body.get("sensor"),  # type: ignore[arg-type]
                body.get("value"),  # type: ignore[arg-type]
                db_path=self.server.db_path,
            )
        except ValueError as exc:
            self._send_json(422, {"detail": str(exc)})
            return
        except (sqlite3.Error, OSError) as exc:
            self._send_json(503, {"detail": str(exc)})
            return

        self._send_json(201, created)


def create_http_server(
    host: str = "0.0.0.0",
    port: int = 8000,
    db_path: str | os.PathLike[str] | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
    quiet: bool = False,
) -> _AppHTTPServer:
    """Create a bound HTTP server backed by SQLite storage."""
    resolved_db_path = get_db_path(db_path)
    try:
        init_db(resolved_db_path)
    except (sqlite3.Error, OSError) as exc:
        if not quiet:
            print(
                f"WARNING: Initial SQLite setup failed for {resolved_db_path}: {exc}",
                file=sys.stderr,
            )
    return _AppHTTPServer(
        (host, port),
        _AppRequestHandler,
        db_path=resolved_db_path,
        clock=clock,
        quiet=quiet,
    )


def serve_http(
    host: str = "0.0.0.0",
    port: int = 8000,
    db_path: str | os.PathLike[str] | None = None,
) -> None:
    """Run the HTTP server until SIGTERM or SIGINT triggers clean teardown."""
    httpd = create_http_server(host=host, port=port, db_path=db_path)

    def _handle_shutdown(signum: int, _frame: Any) -> None:
        _ = signum
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _handle_shutdown)
        signal.signal(signal.SIGINT, _handle_shutdown)

    try:
        httpd.serve_forever(poll_interval=0.2)
    finally:
        httpd.record_health_state(HealthState.STOPPED)
        httpd.server_close()


def run_entrypoint() -> None:
    """Container entrypoint launching app.main when available or the storage HTTP server."""
    host = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = int(os.environ.get("PORT", "8000").strip() or "8000")

    if importlib.util.find_spec("app.main") is not None:
        module = importlib.import_module("app.main")
        asgi_or_wsgi = getattr(module, "app", None)
        if asgi_or_wsgi is not None:
            if hasattr(asgi_or_wsgi, "wsgi_app"):
                url_map = getattr(asgi_or_wsgi, "url_map", None)
                has_health = bool(
                    url_map is not None
                    and any(getattr(rule, "rule", None) == "/health" for rule in url_map.iter_rules())
                )
                if not has_health and hasattr(asgi_or_wsgi, "add_url_rule"):
                    def _flask_health() -> tuple[dict[str, Any], int]:
                        res = check_storage_health()
                        return res.to_dict(), (200 if res.healthy else 503)

                    asgi_or_wsgi.add_url_rule(
                        "/health",
                        "storage_health",
                        _flask_health,
                        methods=["GET"],
                    )
                asgi_or_wsgi.run(host=host, port=port)
                return

            if importlib.util.find_spec("uvicorn") is not None:
                routes = getattr(asgi_or_wsgi, "routes", None)
                if routes is not None and hasattr(asgi_or_wsgi, "add_api_route"):
                    has_health = any(getattr(r, "path", None) == "/health" for r in routes)
                    if not has_health:
                        responses_mod = importlib.import_module("fastapi.responses")
                        json_response_cls = getattr(responses_mod, "JSONResponse")

                        def _fastapi_health() -> Any:
                            res = check_storage_health()
                            return json_response_cls(
                                content=res.to_dict(),
                                status_code=200 if res.healthy else 503,
                            )

                        asgi_or_wsgi.add_api_route("/health", _fastapi_health, methods=["GET"])
                uvicorn = importlib.import_module("uvicorn")
                uvicorn.run(asgi_or_wsgi, host=host, port=port)
                return

        for fn_name in ("serve", "run", "main"):
            fn = getattr(module, fn_name, None)
            if callable(fn):
                fn()
                return

    serve_http(host=host, port=port)


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Storage service and healthcheck runner")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--healthcheck", action="store_true", help="Probe HTTP /health endpoint")
    mode.add_argument("--serve", action="store_true", help="Run stdlib HTTP service")
    mode.add_argument("--entrypoint", action="store_true", help="Run container entrypoint")
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8000/health",
        help="Target healthcheck URL",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=3.0,
        help="Healthcheck HTTP timeout in seconds",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("HOST", "0.0.0.0"),
        help="Bind host for --serve",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="Bind port for --serve",
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="Explicit SQLite database file path",
    )
    args = parser.parse_args(argv)

    if args.healthcheck:
        ok, message = evaluate_http_health(url=args.url, timeout=args.timeout)
        if ok:
            print(message, file=sys.stdout)
            return 0
        print(message, file=sys.stderr)
        return 1

    if args.entrypoint:
        run_entrypoint()
        return 0

    serve_http(host=args.host, port=args.port, db_path=args.db_path)
    return 0


__all__ = [
    "DEFAULT_DB_PATH",
    "HealthCheckResult",
    "HealthState",
    "Measurement",
    "check_storage_health",
    "create_http_server",
    "evaluate_http_health",
    "get_db_path",
    "init_db",
    "insert_measurement",
    "list_measurements",
    "run_entrypoint",
    "serve_http",
    "transition_health_state",
    "validate_measurement_input",
]


if __name__ == "__main__":
    raise SystemExit(_main())
