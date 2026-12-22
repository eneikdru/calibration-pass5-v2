"""Unit and integration tests for app.server."""

from __future__ import annotations

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any
import unittest
from unittest import mock

from app.server import (
    DEFAULT_DB_PATH,
    ValidationError,
    create_server,
    resolve_db_path,
    validate_measurement_payload,
)


class ValidationUnitTests(unittest.TestCase):
    def test_validate_valid_float_and_int_values(self) -> None:
        m1 = validate_measurement_payload({"sensor": "temp-1", "value": 23.5})
        self.assertEqual(m1.sensor, "temp-1")
        self.assertAlmostEqual(m1.value, 23.5, places=6)

        m2 = validate_measurement_payload({"sensor": "  hum-2  ", "value": 42})
        self.assertEqual(m2.sensor, "hum-2")
        self.assertAlmostEqual(m2.value, 42.0, places=6)

    def test_validate_rejects_invalid_payloads(self) -> None:
        invalid_payloads: list[Any] = [
            "not-a-dict",
            [1, 2, 3],
            {},
            {"sensor": "temp-1"},
            {"value": 23.5},
            {"sensor": "", "value": 23.5},
            {"sensor": "   ", "value": 23.5},
            {"sensor": 123, "value": 23.5},
            {"sensor": "temp-1", "value": "23.5"},
            {"sensor": "temp-1", "value": None},
            {"sensor": "temp-1", "value": True},
            {"sensor": "temp-1", "value": False},
            {"sensor": "temp-1", "value": float("nan")},
            {"sensor": "temp-1", "value": float("inf")},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    validate_measurement_payload(payload)

    def test_resolve_db_path_env_and_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_db_path(), DEFAULT_DB_PATH)
        with mock.patch.dict(os.environ, {"DB_PATH": "/tmp/custom-sensors.db"}, clear=True):
            self.assertEqual(resolve_db_path(), "/tmp/custom-sensors.db")
        self.assertEqual(resolve_db_path("/tmp/explicit.db"), "/tmp/explicit.db")


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tempdir.name) / "measurements.db")
        self.server = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        self.host, self.port = self.server.server_address[:2]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
        self._tempdir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str, dict[str, Any]]:
        conn = HTTPConnection(self.host, self.port, timeout=5)
        try:
            req_headers = dict(headers or {})
            if body is not None and "Content-Type" not in req_headers:
                req_headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=req_headers)
            response = conn.getresponse()
            raw = response.read().decode("utf-8")
            content_type = response.getheader("Content-Type", "")
            return response.status, content_type, json.loads(raw)
        finally:
            conn.close()

    def test_health_endpoint(self) -> None:
        status, content_type, payload = self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "application/json")
        self.assertEqual(payload, {"status": "ok"})

    def test_get_measurements_empty(self) -> None:
        status, content_type, payload = self._request("GET", "/measurements")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "application/json")
        self.assertEqual(payload, {"items": []})

    def test_post_and_get_measurements(self) -> None:
        body1 = json.dumps({"sensor": "temp-1", "value": 23.5}).encode("utf-8")
        status1, content_type1, created1 = self._request("POST", "/measurements", body=body1)
        self.assertEqual(status1, 201)
        self.assertEqual(content_type1, "application/json")
        self.assertIsInstance(created1["id"], int)
        self.assertEqual(created1["sensor"], "temp-1")
        self.assertIsInstance(created1["value"], (int, float))
        self.assertAlmostEqual(float(created1["value"]), 23.5, places=6)

        body2 = json.dumps({"sensor": "press-2", "value": 101}).encode("utf-8")
        status2, content_type2, created2 = self._request("POST", "/measurements", body=body2)
        self.assertEqual(status2, 201)
        self.assertEqual(content_type2, "application/json")
        self.assertGreater(int(created2["id"]), int(created1["id"]))
        self.assertEqual(created2["sensor"], "press-2")
        self.assertAlmostEqual(float(created2["value"]), 101.0, places=6)

        status_list, content_type_list, listed = self._request("GET", "/measurements")
        self.assertEqual(status_list, 200)
        self.assertEqual(content_type_list, "application/json")
        items = listed["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["id"], created1["id"])
        self.assertEqual(items[0]["sensor"], "temp-1")
        self.assertAlmostEqual(float(items[0]["value"]), 23.5, places=6)
        self.assertEqual(items[1]["id"], created2["id"])
        self.assertEqual(items[1]["sensor"], "press-2")
        self.assertAlmostEqual(float(items[1]["value"]), 101.0, places=6)

    def test_post_measurements_validation_errors_return_400_without_inserting(self) -> None:
        bad_bodies: list[bytes] = [
            b"{malformed json",
            b"[]",
            json.dumps({"sensor": "temp-1"}).encode("utf-8"),
            json.dumps({"value": 12.3}).encode("utf-8"),
            json.dumps({"sensor": "", "value": 12.3}).encode("utf-8"),
            json.dumps({"sensor": "   ", "value": 12.3}).encode("utf-8"),
            json.dumps({"sensor": "temp-1", "value": "12.3"}).encode("utf-8"),
            json.dumps({"sensor": "temp-1", "value": True}).encode("utf-8"),
            json.dumps({"sensor": "temp-1", "value": False}).encode("utf-8"),
            json.dumps({"sensor": "temp-1", "value": None}).encode("utf-8"),
        ]
        for raw_body in bad_bodies:
            with self.subTest(body=raw_body):
                status, content_type, payload = self._request("POST", "/measurements", body=raw_body)
                self.assertEqual(status, 400)
                self.assertEqual(content_type, "application/json")
                self.assertIn("error", payload)
                self.assertIsInstance(payload["error"], str)

        status_list, _, listed = self._request("GET", "/measurements")
        self.assertEqual(status_list, 200)
        self.assertEqual(listed, {"items": []})

    def test_unknown_route_and_disallowed_method(self) -> None:
        status_404, content_type_404, payload_404 = self._request("GET", "/nonexistent")
        self.assertEqual(status_404, 404)
        self.assertEqual(content_type_404, "application/json")
        self.assertIn("error", payload_404)

        status_405, content_type_405, payload_405 = self._request(
            "POST", "/health", body=b"{}"
        )
        self.assertEqual(status_405, 405)
        self.assertEqual(content_type_405, "application/json")
        self.assertIn("error", payload_405)


if __name__ == "__main__":
    unittest.main()
