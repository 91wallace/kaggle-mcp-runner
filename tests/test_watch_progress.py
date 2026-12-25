#!/usr/bin/env python3
"""Offline unit tests for scripts/watch_progress.py and examples/progress_emitter.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
WATCH_SCRIPT = REPO_ROOT / "scripts" / "watch_progress.py"
EMITTER_SCRIPT = REPO_ROOT / "examples" / "progress_emitter.py"


def _load_emitter_module() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("progress_emitter", EMITTER_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_watch(
    extra_args: list[str],
    env_override: dict[str, str | None] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("KAGGLE_PROGRESS_SSE_URL", None)
    env.pop("KAGGLE_PROGRESS_TOKEN", None)
    if env_override:
        for key, value in env_override.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    cmd = [sys.executable, str(WATCH_SCRIPT), *extra_args]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)


class _MockSSEServer:
    """In-process localhost SSE server for deterministic offline tests."""

    def __init__(
        self,
        sse_chunks: list[bytes],
        *,
        required_token: str | None = None,
        hold_open_seconds: float = 0.0,
    ) -> None:
        self.sse_chunks = sse_chunks
        self.required_token = required_token
        self.hold_open_seconds = hold_open_seconds
        self.received_auth_headers: list[str | None] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                auth = self.headers.get("Authorization")
                parent.received_auth_headers.append(auth)
                if parent.required_token is not None:
                    expected = f"Bearer {parent.required_token}"
                    if auth != expected:
                        self.send_response(401)
                        self.end_headers()
                        return

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    for chunk in parent.sse_chunks:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    if parent.hold_open_seconds > 0:
                        time.sleep(parent.hold_open_seconds)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}/sse"

    def __enter__(self) -> _MockSSEServer:
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class _MockPostServer:
    """In-process localhost HTTP POST receiver for testing progress_emitter.py."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                parent.requests.append(
                    {
                        "auth": self.headers.get("Authorization"),
                        "content_type": self.headers.get("Content-Type"),
                        "body": json.loads(raw.decode("utf-8")),
                    }
                )
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}/notify"

    def __enter__(self) -> _MockPostServer:
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


def _sse_data(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload)}\n\n".encode("utf-8")


class TestWatchProgress(unittest.TestCase):
    def test_direct_sse_progress_and_completion_updates_state_file(self) -> None:
        chunks = [
            b": heartbeat comment\n\n",
            _sse_data({"run_id": "exp-01", "status": "started", "total_steps": 2}),
            _sse_data(
                {
                    "run_id": "exp-01",
                    "status": "running",
                    "step": 1,
                    "total_steps": 2,
                    "progress_pct": 50.0,
                    "metrics": {"val_loss": 0.42},
                    "message": "Epoch 1/2",
                }
            ),
            _sse_data(
                {
                    "run_id": "exp-01",
                    "status": "completed",
                    "step": 2,
                    "total_steps": 2,
                    "progress_pct": 100.0,
                    "message": "Finished",
                }
            ),
        ]
        with _MockSSEServer(chunks) as srv, tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "progress.json"
            proc = _run_watch(
                [
                    "--sse-url",
                    srv.url,
                    "--run-id",
                    "exp-01",
                    "--state-file",
                    str(state_file),
                    "--json",
                ]
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["status"], "completed")
            self.assertEqual(summary["exit_reason"], "completed")
            self.assertEqual(summary["events_received"], 3)
            self.assertEqual(len(summary["history"]), 3)

            disk_state = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(disk_state["latest"]["message"], "Finished")

    def test_ntfy_envelope_and_run_id_filter(self) -> None:
        chunks = [
            _sse_data({"id": "1", "event": "open", "topic": "demo"}),
            _sse_data({"id": "2", "event": "keepalive", "topic": "demo"}),
            _sse_data(
                {
                    "id": "3",
                    "event": "message",
                    "message": json.dumps(
                        {"run_id": "other-run", "status": "failed", "message": "ignore"}
                    ),
                }
            ),
            _sse_data(
                {
                    "id": "4",
                    "event": "message",
                    "message": json.dumps(
                        {"run_id": "target-run", "status": "completed", "message": "ok"}
                    ),
                }
            ),
        ]
        with _MockSSEServer(chunks) as srv, tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "progress.json"
            proc = _run_watch(
                [
                    "--run-id",
                    "target-run",
                    "--state-file",
                    str(state_file),
                    "--json",
                ],
                env_override={"KAGGLE_PROGRESS_SSE_URL": srv.url},
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["run_id"], "target-run")
            self.assertEqual(summary["events_received"], 1)
            self.assertEqual(summary["status"], "completed")

    def test_failed_event_exits_with_code_2(self) -> None:
        chunks = [
            _sse_data(
                {
                    "run_id": "exp-fail",
                    "status": "failed",
                    "message": "CUDA OOM at epoch 2",
                }
            )
        ]
        with _MockSSEServer(chunks) as srv, tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "progress.json"
            proc = _run_watch(
                ["--sse-url", srv.url, "--state-file", str(state_file), "--json"]
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["exit_reason"], "failed")
            self.assertEqual(summary["latest"]["message"], "CUDA OOM at epoch 2")

    def test_early_wakeup_on_anomaly_alert_exits_with_code_4(self) -> None:
        chunks = [
            _sse_data({"run_id": "exp-anom", "status": "running", "step": 1}),
            _sse_data(
                {
                    "run_id": "exp-anom",
                    "status": "alert",
                    "step": 2,
                    "anomaly": "nan_loss",
                    "message": "Loss became NaN",
                }
            ),
            _sse_data({"run_id": "exp-anom", "status": "completed", "step": 3}),
        ]
        with _MockSSEServer(chunks) as srv, tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "progress.json"
            proc = _run_watch(
                [
                    "--sse-url",
                    srv.url,
                    "--state-file",
                    str(state_file),
                    "--exit-on",
                    "alert",
                    "--json",
                ]
            )
            self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["exit_reason"], "early_exit_alert")
            self.assertEqual(summary["latest"]["anomaly"], "nan_loss")
            self.assertEqual(summary["events_received"], 2)

    def test_bearer_token_auth_accepted_and_unauthorized_fails_cleanly(self) -> None:
        token = "synthetic-progress-token-12345"
        chunks = [_sse_data({"run_id": "exp-auth", "status": "completed"})]
        with _MockSSEServer(chunks, required_token=token) as srv:
            with tempfile.TemporaryDirectory() as tmp:
                state_unauth = Path(tmp) / "unauth.json"
                proc_unauth = _run_watch(
                    ["--sse-url", srv.url, "--state-file", str(state_unauth), "--json"]
                )
                self.assertEqual(proc_unauth.returncode, 1)
                self.assertIn("http_error_401", proc_unauth.stdout)

                state_ok = Path(tmp) / "ok.json"
                proc_ok = _run_watch(
                    ["--sse-url", srv.url, "--state-file", str(state_ok), "--json"],
                    env_override={"KAGGLE_PROGRESS_TOKEN": token},
                )
                self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)
                self.assertNotIn(token, proc_ok.stdout + proc_ok.stderr)
                self.assertNotIn(token, state_ok.read_text(encoding="utf-8"))
                self.assertIn(f"Bearer {token}", srv.received_auth_headers)

    def test_timeout_exits_with_code_3_and_preserves_state(self) -> None:
        chunks = [_sse_data({"run_id": "exp-slow", "status": "running", "step": 1})]
        with _MockSSEServer(chunks, hold_open_seconds=2.0) as srv:
            with tempfile.TemporaryDirectory() as tmp:
                state_file = Path(tmp) / "progress.json"
                proc = _run_watch(
                    [
                        "--sse-url",
                        srv.url,
                        "--state-file",
                        str(state_file),
                        "--timeout",
                        "0.5",
                        "--json",
                    ]
                )
                self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
                summary = json.loads(proc.stdout)
                self.assertEqual(summary["exit_reason"], "timeout")
                self.assertEqual(summary["events_received"], 1)
                self.assertEqual(summary["status"], "running")

    def test_oversized_payload_dropped_safely(self) -> None:
        huge_payload = {"status": "running", "message": "x" * 20000}
        chunks = [
            _sse_data(huge_payload),
            _sse_data({"run_id": "exp-cap", "status": "completed"}),
        ]
        with _MockSSEServer(chunks) as srv, tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "progress.json"
            proc = _run_watch(
                ["--sse-url", srv.url, "--state-file", str(state_file), "--json"]
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["dropped_oversized"], 1)
            self.assertEqual(summary["events_received"], 1)
            self.assertEqual(summary["status"], "completed")


class TestProgressEmitter(unittest.TestCase):
    def test_emit_progress_and_anomaly_post_expected_payload(self) -> None:
        emitter = _load_emitter_module()
        with _MockPostServer() as srv:
            ok1 = emitter.emit_progress(
                "running",
                run_id="exp-emit",
                step=2,
                total_steps=4,
                metrics={"rmse": 0.31},
                message="Halfway",
                url=srv.url,
                token="demo-bearer",
            )
            ok2 = emitter.emit_anomaly(
                "stalled",
                run_id="exp-emit",
                step=3,
                total_steps=4,
                message="No metric improvement",
                url=srv.url,
                token="demo-bearer",
            )
            self.assertTrue(ok1)
            self.assertTrue(ok2)
            self.assertEqual(len(srv.requests), 2)
            self.assertEqual(srv.requests[0]["auth"], "Bearer demo-bearer")
            self.assertEqual(srv.requests[0]["body"]["progress_pct"], 50.0)
            self.assertEqual(srv.requests[1]["body"]["status"], "alert")
            self.assertEqual(srv.requests[1]["body"]["anomaly"], "stalled")

    def test_resolve_config_optional_kaggle_secrets_fallback(self) -> None:
        emitter = _load_emitter_module()
        fake_module = types.ModuleType("kaggle_secrets")

        class FakeSecretsClient:
            def get_secret(self, name: str) -> str:
                if name == "KAGGLE_PROGRESS_URL":
                    return "https://relay.example.invalid/topic"
                return ""

        fake_module.UserSecretsClient = FakeSecretsClient  # type: ignore[attr-defined]
        old_env = os.environ.pop("KAGGLE_PROGRESS_URL", None)
        old_mod = sys.modules.get("kaggle_secrets")
        sys.modules["kaggle_secrets"] = fake_module
        try:
            resolved = emitter.resolve_config_value(
                "KAGGLE_PROGRESS_URL", use_kaggle_secrets=True
            )
            self.assertEqual(resolved, "https://relay.example.invalid/topic")
            disabled = emitter.resolve_config_value(
                "KAGGLE_PROGRESS_URL", use_kaggle_secrets=False
            )
            self.assertEqual(disabled, "")
        finally:
            if old_mod is None:
                sys.modules.pop("kaggle_secrets", None)
            else:
                sys.modules["kaggle_secrets"] = old_mod
            if old_env is not None:
                os.environ["KAGGLE_PROGRESS_URL"] = old_env

    def test_emit_progress_is_non_fatal_when_unconfigured_or_unreachable(self) -> None:
        emitter = _load_emitter_module()
        old_env = os.environ.pop("KAGGLE_PROGRESS_URL", None)
        try:
            self.assertFalse(
                emitter.emit_progress("running", use_kaggle_secrets=False)
            )
            self.assertFalse(
                emitter.emit_progress(
                    "running",
                    url="http://127.0.0.1:1/unreachable",
                    timeout=0.3,
                    use_kaggle_secrets=False,
                )
            )
        finally:
            if old_env is not None:
                os.environ["KAGGLE_PROGRESS_URL"] = old_env


if __name__ == "__main__":
    unittest.main()
