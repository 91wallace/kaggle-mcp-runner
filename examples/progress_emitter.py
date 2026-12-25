#!/usr/bin/env python3
"""Minimal stdlib-only progress and anomaly emitter for Kaggle batch jobs.

Reads KAGGLE_PROGRESS_URL and optional KAGGLE_PROGRESS_TOKEN from environment
variables, with an optional fallback to Kaggle Secrets (kaggle_secrets) when
running inside a Kaggle notebook or script.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

URL_ENV_VAR = "KAGGLE_PROGRESS_URL"
TOKEN_ENV_VAR = "KAGGLE_PROGRESS_TOKEN"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_config_value(name: str, *, use_kaggle_secrets: bool = True) -> str:
    """Resolve a config value from env vars first, then optionally Kaggle Secrets."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if not use_kaggle_secrets:
        return ""
    try:
        from kaggle_secrets import UserSecretsClient  # type: ignore[import-not-found]
    except Exception:
        return ""
    try:
        secret = UserSecretsClient().get_secret(name)
        return str(secret).strip() if secret else ""
    except Exception:
        return ""


def emit_progress(
    status: str,
    *,
    run_id: str | None = None,
    step: int | None = None,
    total_steps: int | None = None,
    progress_pct: float | None = None,
    metrics: dict[str, Any] | None = None,
    message: str = "",
    anomaly: str | None = None,
    url: str | None = None,
    token: str | None = None,
    timeout: float = 5.0,
    use_kaggle_secrets: bool = True,
) -> bool:
    """Send a compact, fail-safe JSON progress event over HTTPS POST.

    Returns True if accepted by the relay, or False on missing config or network
    error without raising so training is never aborted by telemetry hiccups.
    """
    target_url = (
        url.strip()
        if isinstance(url, str) and url.strip()
        else resolve_config_value(URL_ENV_VAR, use_kaggle_secrets=use_kaggle_secrets)
    )
    if not target_url:
        return False

    auth_token = (
        token.strip()
        if isinstance(token, str) and token.strip()
        else resolve_config_value(TOKEN_ENV_VAR, use_kaggle_secrets=use_kaggle_secrets)
    )

    if progress_pct is None and step is not None and total_steps and total_steps > 0:
        progress_pct = round((step / total_steps) * 100.0, 2)

    payload: dict[str, Any] = {
        "status": status.strip().lower(),
        "timestamp": _utc_now_iso(),
    }
    if run_id:
        payload["run_id"] = str(run_id)
    if step is not None:
        payload["step"] = step
    if total_steps is not None:
        payload["total_steps"] = total_steps
    if progress_pct is not None:
        payload["progress_pct"] = progress_pct
    if anomaly:
        payload["anomaly"] = str(anomaly)[:120]
    if metrics:
        payload["metrics"] = metrics
    if message:
        payload["message"] = str(message)[:500]

    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "kaggle-mcp-runner-progress-emitter/1.0",
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"

    req = urllib.request.Request(target_url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def emit_anomaly(
    anomaly: str,
    *,
    run_id: str | None = None,
    step: int | None = None,
    total_steps: int | None = None,
    metrics: dict[str, Any] | None = None,
    message: str = "",
    url: str | None = None,
    token: str | None = None,
    timeout: float = 5.0,
    use_kaggle_secrets: bool = True,
) -> bool:
    """Convenience helper for emitting an early-wakeup anomaly alert."""
    return emit_progress(
        "alert",
        run_id=run_id,
        step=step,
        total_steps=total_steps,
        metrics=metrics,
        message=message,
        anomaly=anomaly,
        url=url,
        token=token,
        timeout=timeout,
        use_kaggle_secrets=use_kaggle_secrets,
    )


if __name__ == "__main__":
    demo_run_id = "demo-exp-01"
    emit_progress("started", run_id=demo_run_id, total_steps=3, message="Starting job")
    for idx in range(1, 4):
        emit_progress(
            "running",
            run_id=demo_run_id,
            step=idx,
            total_steps=3,
            metrics={"val_loss": round(0.5 - idx * 0.05, 4)},
            message=f"Epoch {idx}/3 complete",
        )
    emit_progress("completed", run_id=demo_run_id, step=3, total_steps=3, message="Done")
