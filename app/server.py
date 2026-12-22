"""Stdlib HTTP API server for recording and retrieving sensor measurements."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import urlsplit

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8000
DEFAULT_DB_PATH = "/tmp/measurements.db"

LOGGER = logging.getLogger(__name__)


class ValidationError(ValueError):
    """Raised when an incoming measurement payload violates the API contract."""


@dataclass(frozen=True, slots=True)
class MeasurementInput:
    """Validated input payload for creating a sensor measurement."""

    sensor: str
    value: float


@dataclass(frozen=True, slots=True)
class Measurement:
    """Persisted sensor measurement record."""

    id: int
    sensor: str
    value: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sensor": self.sensor,
            "value": self.value,
        }


def resolve_db_path(db_path: str | None = None) -> str:
    """Resolve SQLite database path from explicit argument, DB_PATH env, or default."""
    if db_path is not None and db_path.strip():
        return db_path.strip()
    env_path = os.environ.get("DB_PATH", "").strip()
    if env_path:
        return env_path
    return DEFAULT_DB_PATH


def validate_measurement_payload(payload: Any) -> MeasurementInput:
    """Validate decoded JSON payload for POST /measurements."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object")

    if "sensor" not in payload:
        raise ValidationError("Missing required field: 'sensor'")
    if "value" not in payload:
        raise ValidationError("Missing required field: 'value'")

    sensor = payload["sensor"]
    if not isinstance(sensor, str) or not sensor.strip():
        raise ValidationError("Field 'sensor' must be a non-empty string")

    value = payload["value"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError("Field 'value' must be a finite number")

    numeric_value = float(value)
    if not math.isfinite(numeric_value):
        raise ValidationError("Field 'value' must be a finite number")

    return MeasurementInput(sensor=sensor.strip(), value=numeric_value)


class MeasurementStore:
    """SQLite persistence boundary for sensor measurements."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        if self.db_path != ":memory:":
            parent = Path(self.db_path).parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS measurements (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        sensor TEXT NOT NULL,
                        value REAL NOT NULL
                    )
                    """
                )

    def insert(self, measurement: MeasurementInput) -> Measurement:
        with contextlib.closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                    (measurement.sensor, measurement.value),
                )
                row_id = int(cursor.lastrowid)
        return Measurement(id=row_id, sensor=measurement.sensor, value=measurement.value)

    def list_all(self) -> list[Measurement]:
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, sensor, value FROM measurements ORDER BY id ASC"
            ).fetchall()
        return [
            Measurement(id=int(row["id"]), sensor=str(row["sensor"]), value=float(row["value"]))
            for row in rows
        ]


class MeasurementsHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying the SQLite MeasurementStore."""

    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], store: MeasurementStore) -> None:
        self.store = store
        super().__init__(server_address, MeasurementsRequestHandler)


class MeasurementsRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler for /health and /measurements endpoints."""

    server: MeasurementsHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.address_string(), format % args)

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Any:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValidationError("Missing Content-Length header")
        try:
            content_length = int(raw_length)
        except ValueError as exc:
            raise ValidationError("Invalid Content-Length header") from exc
        if content_length < 0:
            raise ValidationError("Invalid Content-Length header")

        raw_body = self.rfile.read(content_length)
        try:
            decoded = raw_body.decode("utf-8")
            return json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("Malformed JSON payload") from exc

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        try:
            if path == "/health":
                self._send_json(HTTPStatus.OK, {"status": "ok"})
                return
            if path == "/measurements":
                items = [item.to_dict() for item in self.server.store.list_all()]
                self._send_json(HTTPStatus.OK, {"items": items})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        except Exception:
            LOGGER.exception("Unhandled error during GET %s", path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal server error"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        try:
            if path == "/health":
                self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed"})
                return
            if path != "/measurements":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            payload = self._read_json_body()
            measurement_input = validate_measurement_payload(payload)
            created = self.server.store.insert(measurement_input)
            self._send_json(HTTPStatus.CREATED, created.to_dict())
        except ValidationError as exc:
            LOGGER.warning("Validation failed for POST %s: %s", path, exc)
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:
            LOGGER.exception("Unhandled error during POST %s", path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal server error"})


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    db_path: str | None = None,
) -> MeasurementsHTTPServer:
    """Create a configured MeasurementsHTTPServer backed by SQLite."""
    resolved_path = resolve_db_path(db_path)
    store = MeasurementStore(resolved_path)
    return MeasurementsHTTPServer((host, port), store)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = os.environ.get("HOST", DEFAULT_HOST)
    port = int(os.environ.get("PORT", str(DEFAULT_PORT)))
    db_path = resolve_db_path()
    server = create_server(host=host, port=port, db_path=db_path)
    LOGGER.info("Starting measurements server on %s:%d (db=%s)", host, port, db_path)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Shutting down measurements server")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
