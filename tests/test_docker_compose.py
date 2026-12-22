"""Verification and falsification tests for root docker-compose.yml and /health readiness."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Iterator
import unittest
import urllib.error
import urllib.request

from app.storage import (
    HealthCheckResult,
    HealthState,
    check_storage_health,
    create_http_server,
    evaluate_http_health,
    transition_health_state,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
DOCKERFILE = REPO_ROOT / "Dockerfile"
FIXED_UTC = datetime(2026, 12, 22, 22, 0, 0, tzinfo=timezone.utc)


def _fixed_clock() -> datetime:
    return FIXED_UTC


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> tuple[int, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    with opener.open(request, timeout=timeout) as response:
        status = int(response.status)
        body = json.loads(response.read().decode("utf-8"))
        return status, body


@contextmanager
def _running_storage_server(db_path: str | os.PathLike[str]) -> Iterator[str]:
    server = create_http_server(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        clock=_fixed_clock,
        quiet=True,
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    base_url = f"http://{host}:{port}"
    try:
        yield base_url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def _is_tcp_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _docker_compose_cli_available() -> bool:
    if shutil.which("docker") is None:
        return False
    proc = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return proc.returncode == 0


def _docker_daemon_available() -> bool:
    if not _docker_compose_cli_available():
        return False
    proc = subprocess.run(
        ["docker", "info"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    return proc.returncode == 0


class TestDockerComposeAndHealthcheck(unittest.TestCase):
    """Contract, smoke, persistence, and falsification checks for compose orchestration."""

    def test_compose_and_dockerfile_artifacts_follow_contract(self) -> None:
        self.assertTrue(COMPOSE_FILE.is_file(), "Root docker-compose.yml must exist")
        self.assertTrue(DOCKERFILE.is_file(), "Root Dockerfile must exist")

        compose_text = COMPOSE_FILE.read_text(encoding="utf-8")
        compose_lines = [line.rstrip() for line in compose_text.splitlines()]
        self.assertFalse(
            any(line.startswith("version:") for line in compose_lines),
            "docker-compose.yml must omit obsolete top-level 'version:' to prevent Compose warnings",
        )
        self.assertIn('"8000:8000"', compose_text)
        self.assertIn('/data/measurements.db', compose_text)
        self.assertIn("measurements_data:/data", compose_text)
        self.assertIn("healthcheck:", compose_text)
        self.assertIn("http://127.0.0.1:8000/health", compose_text)
        for required_key in ("interval:", "timeout:", "retries:", "start_period:"):
            self.assertIn(required_key, compose_text)

        dockerfile_text = DOCKERFILE.read_text(encoding="utf-8")
        self.assertIn("EXPOSE 8000", dockerfile_text)
        self.assertIn("DB_PATH=/data/measurements.db", dockerfile_text)
        self.assertIn("HEALTHCHECK", dockerfile_text)
        self.assertIn("USER appuser", dockerfile_text)

    def test_docker_compose_config_passes_with_zero_warnings(self) -> None:
        if not _docker_compose_cli_available():
            self.skipTest("docker compose CLI is not available in this environment")

        proc = subprocess.run(
            ["docker", "compose", "-f", str(COMPOSE_FILE), "config"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"docker compose config failed with stderr: {proc.stderr}",
        )
        self.assertEqual(
            proc.stderr.strip(),
            "",
            f"docker compose config emitted unexpected warnings: {proc.stderr}",
        )
        self.assertIn("8000", proc.stdout)
        self.assertIn("/data/measurements.db", proc.stdout)
        self.assertIn("healthcheck:", proc.stdout)

    def test_health_state_machine_and_impossible_state_guards(self) -> None:
        state = HealthState.STARTING
        state = transition_health_state(state, HealthState.HEALTHY)
        self.assertEqual(state, HealthState.HEALTHY)
        state = transition_health_state(state, HealthState.UNHEALTHY)
        self.assertEqual(state, HealthState.UNHEALTHY)
        state = transition_health_state(state, HealthState.HEALTHY)
        self.assertEqual(state, HealthState.HEALTHY)
        state = transition_health_state(state, HealthState.STOPPED)
        self.assertEqual(state, HealthState.STOPPED)

        with self.assertRaises(ValueError):
            transition_health_state(HealthState.STOPPED, HealthState.HEALTHY)

        with self.assertRaises(ValueError):
            HealthCheckResult(
                status="unhealthy",
                healthy=True,
                state=HealthState.HEALTHY,
                database="ok",
                checked_at="2026-12-22T22:00:00+00:00",
            )

        with self.assertRaises(ValueError):
            HealthCheckResult(
                status="unhealthy",
                healthy=False,
                state=HealthState.UNHEALTHY,
                database="error",
                checked_at="2026-12-22T22:00:00+00:00",
                detail=None,
            )

    def test_healthy_endpoint_probe_and_sqlite_persistence_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_file = Path(tmp_dir) / "persisted" / "measurements.db"

            with _running_storage_server(db_file) as base_url:
                status_code, health_payload = _http_json(f"{base_url}/health")
                self.assertEqual(status_code, 200)
                self.assertEqual(health_payload["status"], "ok")
                self.assertIs(health_payload["healthy"], True)
                self.assertEqual(health_payload["state"], "HEALTHY")
                self.assertEqual(health_payload["database"], "ok")
                self.assertEqual(health_payload["checked_at"], "2026-12-22T22:00:00+00:00")
                self.assertEqual(health_payload["source"], "sqlite_probe")
                self.assertEqual(int(health_payload["freshness_window_seconds"]), 5)

                probe_proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "app.storage",
                        "--healthcheck",
                        "--url",
                        f"{base_url}/health",
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(probe_proc.returncode, 0, probe_proc.stderr)
                self.assertIn("HEALTHY", probe_proc.stdout)

                post_code, created = _http_json(
                    f"{base_url}/measurements",
                    method="POST",
                    payload={"sensor": "boiler-temp", "value": 72.25},
                )
                self.assertEqual(post_code, 201)
                self.assertEqual(int(created["id"]), 1)
                self.assertEqual(created["sensor"], "boiler-temp")
                self.assertAlmostEqual(float(created["value"]), 72.25, places=6)

            with _running_storage_server(db_file) as restarted_url:
                list_code, items = _http_json(f"{restarted_url}/measurements")
                self.assertEqual(list_code, 200)
                self.assertEqual(len(items), 1)
                self.assertEqual(int(items[0]["id"]), 1)
                self.assertEqual(items[0]["sensor"], "boiler-temp")
                self.assertAlmostEqual(float(items[0]["value"]), 72.25, places=6)

    def test_falsification_non_200_unreachable_and_degraded_payload_fail_probe(self) -> None:
        with tempfile.TemporaryDirectory() as invalid_db_dir:
            unhealthy_result = check_storage_health(invalid_db_dir, clock=_fixed_clock)
            self.assertFalse(unhealthy_result.healthy)
            self.assertEqual(unhealthy_result.status, "unhealthy")
            self.assertEqual(unhealthy_result.database, "error")

            with _running_storage_server(invalid_db_dir) as broken_url:
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    _http_json(f"{broken_url}/health")
                self.assertEqual(ctx.exception.code, 503)
                ctx.exception.close()

                fail_proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "app.storage",
                        "--healthcheck",
                        "--url",
                        f"{broken_url}/health",
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(fail_proc.returncode, 1)
                self.assertIn("UNHEALTHY", fail_proc.stderr)
                self.assertIn("503", fail_proc.stderr)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]

        ok_closed, msg_closed = evaluate_http_health(
            f"http://127.0.0.1:{closed_port}/health",
            timeout=1.0,
        )
        self.assertFalse(ok_closed)
        self.assertIn("UNHEALTHY", msg_closed)

        class _Degraded200Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                raw = json.dumps({"status": "unhealthy", "healthy": False}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        degraded_srv = ThreadingHTTPServer(("127.0.0.1", 0), _Degraded200Handler)
        degraded_thread = threading.Thread(
            target=degraded_srv.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        degraded_thread.start()
        try:
            d_host, d_port = degraded_srv.server_address[:2]
            ok_degraded, msg_degraded = evaluate_http_health(
                f"http://{d_host}:{d_port}/health",
                timeout=2.0,
            )
            self.assertFalse(ok_degraded)
            self.assertIn("UNHEALTHY", msg_degraded)
        finally:
            degraded_srv.shutdown()
            degraded_srv.server_close()
            degraded_thread.join(timeout=5.0)

    def test_live_docker_compose_up_healthcheck_and_unhealthy_transition(self) -> None:
        if not _docker_daemon_available():
            self.skipTest("Docker daemon is not available in this environment")

        existing_ps = subprocess.run(
            ["docker", "compose", "-f", str(COMPOSE_FILE), "ps", "-q", "app"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        existing_cid = existing_ps.stdout.strip().splitlines()[0] if existing_ps.stdout.strip() else ""
        existing_running = False
        if existing_cid:
            inspect_running = subprocess.run(
                ["docker", "inspect", "--format", "{{.State.Running}}", existing_cid],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            existing_running = inspect_running.stdout.strip() == "true"

        if not existing_running and _is_tcp_port_open("127.0.0.1", 8000):
            self.skipTest("Host port 8000 is already bound by a non-project process")

        project_name = f"eneik_compose_verify_{os.getpid()}"
        started_isolated_stack = False
        try:
            if existing_running:
                cid = existing_cid
            else:
                up_proc = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "-p",
                        project_name,
                        "-f",
                        str(COMPOSE_FILE),
                        "up",
                        "--build",
                        "-d",
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=180,
                )
                self.assertEqual(
                    up_proc.returncode,
                    0,
                    f"docker compose up failed: {up_proc.stderr}",
                )
                started_isolated_stack = True
                ps_proc = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "-p",
                        project_name,
                        "-f",
                        str(COMPOSE_FILE),
                        "ps",
                        "-q",
                        "app",
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )
                cid = ps_proc.stdout.strip().splitlines()[0]
                self.assertTrue(cid, "Expected running app container ID")

            deadline = time.monotonic() + 35.0
            container_health = "unknown"
            while time.monotonic() < deadline:
                health_inspect = subprocess.run(
                    ["docker", "inspect", "--format", "{{.State.Health.Status}}", cid],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                container_health = health_inspect.stdout.strip()
                if container_health == "healthy":
                    break
                time.sleep(0.5)

            self.assertEqual(
                container_health,
                "healthy",
                f"Expected container to reach healthy state, got {container_health!r}",
            )

            http_status, body = _http_json("http://127.0.0.1:8000/health")
            self.assertEqual(http_status, 200)
            self.assertIn(body.get("status"), ("ok", "healthy"))

            image_inspect = subprocess.run(
                ["docker", "inspect", "--format", "{{.Config.Image}}", cid],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            image_ref = image_inspect.stdout.strip()
            self.assertTrue(image_ref, "Expected container image reference")

            run_unhealthy = subprocess.run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--health-interval=1s",
                    "--health-timeout=2s",
                    "--health-retries=2",
                    "--health-start-period=0s",
                    "-e",
                    "DB_PATH=/data",
                    image_ref,
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(run_unhealthy.returncode, 0, run_unhealthy.stderr)
            bad_cid = run_unhealthy.stdout.strip()
            try:
                bad_deadline = time.monotonic() + 20.0
                bad_status = "unknown"
                while time.monotonic() < bad_deadline:
                    bad_inspect = subprocess.run(
                        ["docker", "inspect", "--format", "{{.State.Health.Status}}", bad_cid],
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=10,
                    )
                    bad_status = bad_inspect.stdout.strip()
                    if bad_status == "unhealthy":
                        break
                    time.sleep(0.5)

                health_log_inspect = subprocess.run(
                    ["docker", "inspect", "--format", "{{json .State.Health}}", bad_cid],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(
                    bad_status,
                    "unhealthy",
                    f"Expected broken container to transition to unhealthy, got {bad_status}: {health_log_inspect.stdout}",
                )
                self.assertIn("UNHEALTHY", health_log_inspect.stdout)
            finally:
                subprocess.run(
                    ["docker", "rm", "-f", bad_cid],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )
        finally:
            if started_isolated_stack:
                down_proc = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "-p",
                        project_name,
                        "-f",
                        str(COMPOSE_FILE),
                        "down",
                        "-v",
                        "--remove-orphans",
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=60,
                )
                self.assertEqual(
                    down_proc.returncode,
                    0,
                    f"Deterministic compose teardown failed: {down_proc.stderr}",
                )


if __name__ == "__main__":
    unittest.main()
