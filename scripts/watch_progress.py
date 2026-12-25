#!/usr/bin/env python3
"""Stdlib-only SSE progress and completion listener for Kaggle batch jobs.

Connects outbound to an HTTPS/SSE relay (for example ntfy or a self-hosted SSE
endpoint) with zero open local ports, updates a compact local progress.json
state file on every event, and exits deterministically on completion, failure,
anomaly wakeup (--exit-on), or timeout so the agent harness wakes up reactively.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

URL_ENV_VAR = "KAGGLE_PROGRESS_SSE_URL"
TOKEN_ENV_VAR = "KAGGLE_PROGRESS_TOKEN"

MAX_PAYLOAD_BYTES = 16 * 1024
DEFAULT_STATE_FILE = Path("progress.json")
DEFAULT_TIMEOUT_SECONDS = 3600.0
DEFAULT_MAX_HISTORY = 20

EXIT_COMPLETED = 0
EXIT_ERROR = 1
EXIT_FAILED = 2
EXIT_TIMEOUT = 3
EXIT_EARLY_EVENT = 4

VALID_STATUSES = frozenset(
    {"started", "running", "progress", "alert", "completed", "failed"}
)
TERMINAL_STATUSES = frozenset({"completed", "failed"})
FATAL_HTTP_CODES = frozenset({400, 401, 403, 404, 410})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_exit_on(values: list[str]) -> set[str]:
    result: set[str] = set()
    for raw in values:
        for item in raw.split(","):
            norm = item.strip().lower()
            if norm:
                result.add(norm)
    return result


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _extract_event(raw_data: str) -> dict[str, Any] | None:
    """Parse raw SSE data line into a normalized progress event dict.

    Supports both direct JSON progress payloads and ntfy JSON envelopes where
    the progress JSON string is nested under {"event": "message", "message": "..."}.
    """
    try:
        parsed = json.loads(raw_data)
    except json.JSONDecodeError:
        return None

    if not isinstance(parsed, dict):
        return None

    # Ignore ntfy control frames such as open or keepalive.
    ntfy_event = parsed.get("event")
    if isinstance(ntfy_event, str) and "status" not in parsed:
        if ntfy_event != "message":
            return None
        inner_raw = parsed.get("message")
        if isinstance(inner_raw, str):
            try:
                inner = json.loads(inner_raw)
            except json.JSONDecodeError:
                return None
            if not isinstance(inner, dict):
                return None
            parsed = inner
        elif isinstance(inner_raw, dict):
            parsed = inner_raw
        else:
            return None

    raw_status = parsed.get("status")
    if not isinstance(raw_status, str):
        return None
    status = raw_status.strip().lower()
    if status not in VALID_STATUSES:
        return None

    event: dict[str, Any] = {
        "status": status,
        "timestamp": str(parsed.get("timestamp") or _utc_now_iso()),
    }

    run_id = parsed.get("run_id")
    if isinstance(run_id, str) and run_id.strip():
        event["run_id"] = run_id.strip()

    for key in ("step", "total_steps", "progress_pct"):
        val = parsed.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            event[key] = val

    anomaly = parsed.get("anomaly")
    if isinstance(anomaly, str) and anomaly.strip():
        event["anomaly"] = anomaly.strip()[:120]

    message = parsed.get("message")
    if isinstance(message, str) and message.strip():
        event["message"] = message.strip()[:500]

    metrics = parsed.get("metrics")
    if isinstance(metrics, dict):
        compact_metrics: dict[str, Any] = {}
        for idx, (m_key, m_val) in enumerate(metrics.items()):
            if idx >= 16:
                break
            if isinstance(m_val, (int, float, bool, str)) or m_val is None:
                compact_metrics[str(m_key)[:64]] = m_val
        if compact_metrics:
            event["metrics"] = compact_metrics

    return event


def _format_event_line(event: dict[str, Any]) -> str:
    parts = [f"[{event['timestamp']}]", f"status={event['status']}"]
    if "run_id" in event:
        parts.append(f"run_id={event['run_id']}")
    if "step" in event and "total_steps" in event:
        parts.append(f"step={event['step']}/{event['total_steps']}")
    elif "step" in event:
        parts.append(f"step={event['step']}")
    if "progress_pct" in event:
        parts.append(f"pct={event['progress_pct']}%")
    if "anomaly" in event:
        parts.append(f"anomaly={event['anomaly']}")
    if "metrics" in event:
        metric_str = ",".join(f"{k}={v}" for k, v in event["metrics"].items())
        parts.append(f"metrics={metric_str}")
    if "message" in event:
        parts.append(f"msg={event['message']}")
    return " ".join(parts)


class ProgressState:
    def __init__(self, *, run_id: str | None, max_history: int) -> None:
        self.run_id = run_id
        self.max_history = max(1, max_history)
        self.status = "waiting"
        self.exit_reason: str | None = None
        self.events_received = 0
        self.dropped_oversized = 0
        self.latest: dict[str, Any] | None = None
        self.history: list[dict[str, Any]] = []
        self.started_at = _utc_now_iso()
        self.updated_at = self.started_at

    def record_event(self, event: dict[str, Any]) -> None:
        self.events_received += 1
        self.status = event["status"]
        self.latest = event
        self.updated_at = _utc_now_iso()
        if self.run_id is None and "run_id" in event:
            self.run_id = event["run_id"]
        self.history.append(event)
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history :]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "exit_reason": self.exit_reason,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "events_received": self.events_received,
            "dropped_oversized": self.dropped_oversized,
            "latest": self.latest,
            "history": self.history,
        }


def watch_sse(
    sse_url: str,
    *,
    state_file: Path,
    run_id: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    exit_on: set[str] | None = None,
    max_history: int = DEFAULT_MAX_HISTORY,
    token: str | None = None,
    as_json: bool = False,
) -> tuple[int, dict[str, Any]]:
    exit_triggers = set(exit_on or set())
    state = ProgressState(run_id=run_id, max_history=max_history)
    _atomic_write_json(state_file, state.to_dict())

    deadline = time.monotonic() + max(0.1, timeout)
    backoff = 1.0

    headers = {
        "Accept": "text/event-stream",
        "Cache-Control": "no-cache",
        "User-Agent": "kaggle-mcp-runner-watch-progress/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            state.exit_reason = "timeout"
            state.updated_at = _utc_now_iso()
            _atomic_write_json(state_file, state.to_dict())
            return EXIT_TIMEOUT, state.to_dict()

        req = urllib.request.Request(sse_url, headers=headers, method="GET")
        socket_timeout = min(remaining, 30.0)

        try:
            with urllib.request.urlopen(req, timeout=socket_timeout) as resp:
                backoff = 1.0
                data_lines: list[str] = []
                data_bytes = 0
                oversized = False

                while True:
                    if time.monotonic() >= deadline:
                        state.exit_reason = "timeout"
                        state.updated_at = _utc_now_iso()
                        _atomic_write_json(state_file, state.to_dict())
                        return EXIT_TIMEOUT, state.to_dict()

                    raw_line = resp.readline()
                    if not raw_line:
                        # Stream ended; flush any buffered event before reconnecting.
                        if data_lines and not oversized:
                            code = _process_buffered_event(
                                "\n".join(data_lines),
                                state=state,
                                state_file=state_file,
                                expected_run_id=run_id,
                                exit_triggers=exit_triggers,
                                as_json=as_json,
                            )
                            if code is not None:
                                return code, state.to_dict()
                        break

                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line == "":
                        if oversized:
                            state.dropped_oversized += 1
                            state.updated_at = _utc_now_iso()
                            _atomic_write_json(state_file, state.to_dict())
                        elif data_lines:
                            code = _process_buffered_event(
                                "\n".join(data_lines),
                                state=state,
                                state_file=state_file,
                                expected_run_id=run_id,
                                exit_triggers=exit_triggers,
                                as_json=as_json,
                            )
                            if code is not None:
                                return code, state.to_dict()
                        data_lines = []
                        data_bytes = 0
                        oversized = False
                        continue

                    if line.startswith(":"):
                        continue

                    if line.startswith("data:"):
                        chunk = line[5:].lstrip(" ")
                        data_bytes += len(chunk.encode("utf-8"))
                        if data_bytes > MAX_PAYLOAD_BYTES:
                            oversized = True
                            data_lines = []
                        elif not oversized:
                            data_lines.append(chunk)

        except urllib.error.HTTPError as exc:
            if exc.code in FATAL_HTTP_CODES:
                state.exit_reason = f"http_error_{exc.code}"
                state.updated_at = _utc_now_iso()
                _atomic_write_json(state_file, state.to_dict())
                return EXIT_ERROR, state.to_dict()
        except (urllib.error.URLError, OSError, TimeoutError):
            pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            state.exit_reason = "timeout"
            state.updated_at = _utc_now_iso()
            _atomic_write_json(state_file, state.to_dict())
            return EXIT_TIMEOUT, state.to_dict()

        sleep_for = min(backoff, remaining, 10.0)
        time.sleep(sleep_for)
        backoff = min(backoff * 2.0, 10.0)


def _process_buffered_event(
    raw_data: str,
    *,
    state: ProgressState,
    state_file: Path,
    expected_run_id: str | None,
    exit_triggers: set[str],
    as_json: bool,
) -> int | None:
    event = _extract_event(raw_data)
    if event is None:
        return None

    if expected_run_id is not None and event.get("run_id") != expected_run_id:
        return None

    state.record_event(event)
    status = event["status"]

    exit_code: int | None = None
    if status == "completed":
        state.exit_reason = "completed"
        exit_code = EXIT_COMPLETED
    elif status == "failed":
        state.exit_reason = "failed"
        exit_code = EXIT_FAILED
    elif status in exit_triggers:
        state.exit_reason = f"early_exit_{status}"
        exit_code = EXIT_EARLY_EVENT

    _atomic_write_json(state_file, state.to_dict())

    if not as_json:
        print(_format_event_line(event), flush=True)

    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="watch_progress.py",
        description=(
            "Listen to an outbound HTTPS/SSE progress stream from a Kaggle batch job, "
            "write compact state to progress.json, and exit on completion, failure, "
            "anomaly wakeup (--exit-on), or timeout."
        ),
    )
    parser.add_argument(
        "--sse-url",
        default=None,
        help=(
            "SSE endpoint URL (for example https://ntfy.sh/<random-topic>/sse). "
            f"Falls back to the {URL_ENV_VAR} environment variable."
        ),
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional run_id filter; events with a different run_id are ignored.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"Path to local compact JSON state file (default: {DEFAULT_STATE_FILE}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Maximum wait time in seconds before exiting with code 3 (default: {int(DEFAULT_TIMEOUT_SECONDS)}).",
    )
    parser.add_argument(
        "--exit-on",
        action="append",
        default=[],
        help=(
            "Non-terminal status that triggers early wakeup with exit code 4 "
            "(repeatable or comma-separated, for example --exit-on alert)."
        ),
    )
    parser.add_argument(
        "--max-history",
        type=int,
        default=DEFAULT_MAX_HISTORY,
        help=f"Maximum number of recent events retained in state-file (default: {DEFAULT_MAX_HISTORY}).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print final state summary as JSON to stdout on exit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    sse_url = (args.sse_url or os.environ.get(URL_ENV_VAR, "")).strip()
    if not sse_url:
        parser.error(
            f"Missing SSE URL: pass --sse-url or set {URL_ENV_VAR} in the environment."
        )
    if not sse_url.startswith(("http://", "https://")):
        parser.error("SSE URL must start with http:// or https://.")

    exit_on = _parse_exit_on(args.exit_on)
    invalid_triggers = exit_on - VALID_STATUSES
    if invalid_triggers:
        parser.error(
            f"Invalid --exit-on status(es): {', '.join(sorted(invalid_triggers))}. "
            f"Allowed: {', '.join(sorted(VALID_STATUSES))}."
        )

    token = os.environ.get(TOKEN_ENV_VAR, "").strip() or None

    code, summary = watch_sse(
        sse_url,
        state_file=args.state_file,
        run_id=args.run_id,
        timeout=args.timeout,
        exit_on=exit_on,
        max_history=args.max_history,
        token=token,
        as_json=args.as_json,
    )

    if args.as_json:
        print(json.dumps(summary, indent=2), flush=True)
    else:
        print(
            f"Watch finished: exit_code={code} reason={summary.get('exit_reason')} "
            f"events={summary.get('events_received')} state_file={args.state_file}",
            flush=True,
        )

    return code


if __name__ == "__main__":
    sys.exit(main())
