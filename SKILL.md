---
name: kaggle-mcp-runner
description: Guardrails, batch execution policy, and local pre-flight validation layer over the official Kaggle MCP server. Use when dispatching, monitoring, or retrieving results from Kaggle batch jobs so agents enforce privacy defaults, protected slugs, bounded polling, context budgets, and secret hygiene.
---

# Kaggle MCP Runner

Apply these operational guardrails whenever running batch jobs on Kaggle through the official Kaggle MCP server. Treat this skill as an execution policy layer, not an MCP usage guide.

## 1. Local Pre-Flight Before Dispatch

Run the local validator (resolved from the installed `<skill_dir>`) against the job directory before any push or remote run:

```bash
python3 <skill_dir>/scripts/preflight_job.py <job_dir>
```

- Require exit code `0` before dispatching to Kaggle.
- Fix metadata, syntax, summary contract, protected slug, or secret errors locally before spending queue time.
- Use `--json` when structured parsing of validation findings is helpful.
- Only pass `--allow-public` or `--skip-summary-check` when the user explicitly requests an exception.

## 2. Context Budget vs. Disk Budget

- Every batch script must write a compact summary file (`report.md` or `metrics.json`) with key metrics, status, and concise findings.
- Direct reads into agent context: limit to roughly 50 to 100 KB (a few hundred lines). Prefer `report.md` or `metrics.json` over raw logs or large tables.
- Direct downloads to disk without printing raw content to stdout: permitted up to 5 to 20 MB without extra confirmation.
- Above 20 MB, or whenever file size cannot be determined in advance: stop and request explicit user confirmation, or download only small summary files selectively.

## 3. Quota, Hardware, and Network

- Default to CPU execution (`enable_gpu: false`, `enable_tpu: false`).
- Enable GPU or TPU only when the workload requires acceleration or the user explicitly requests it. Check accelerator quota before dispatching accelerated runs.
- Always enable internet by default when starting Kaggle sessions or saving/running notebooks via MCP (`enableInternet: true`, `hasEnableInternet: true`, and `enable_internet: true` in metadata) unless the user explicitly requests an offline run (`enable_internet: false`).
- Reference existing large datasets via `dataset_sources` (`<owner>/<slug>`) instead of downloading them locally only to re-upload.

## 4. Progress Tracking, Short Polling, and Retry Ceiling

- When an outbound HTTPS/SSE progress channel is configured (for example an `ntfy` topic or self-hosted SSE relay), run `python3 <skill_dir>/scripts/watch_progress.py --sse-url <url> --run-id <run_id> --state-file progress.json --exit-on alert` as a background task and end the turn. The listener updates `progress.json` on each event and exits on `completed` (`0`), `failed` (`2`), `timeout` (`3`), or matched anomaly alerts (`4`), waking the agent reactively.
- When asked for mid-run status, read the compact local `progress.json` instead of dumping remote logs.
- Never include `KAGGLE_API_TOKEN`, credentials, or sensitive data rows in progress event payloads; supply relay auth tokens only via `KAGGLE_PROGRESS_TOKEN` or Kaggle Secrets.
- Without a progress channel, perform at most 1 to 2 quick MCP status checks per turn. If the job is still queued or running after a few minutes, record the run identifier (`<owner>/<slug>` and version or session ID) and end the turn instead of blocking in a long loop.
- On failure or anomaly wakeup, inspect only the tail of the execution log.
- Allow at most 1 to 2 targeted code or configuration fixes after a failure. If the run still fails, stop and report the root cause to the user.

## 5. Protected Interactive Sessions and Visibility

- Never target, edit, overwrite, cancel, or delete any notebook slug listed in the comma-separated environment variable `KAGGLE_PROTECTED_SLUGS`.
- Use dedicated slugs (`<owner>/<slug>`) for automated batch jobs so interactive workspaces remain untouched.
- Default visibility to private (`is_private: true`) for all notebooks and newly created datasets.
- Never change a notebook or dataset to public unless the user explicitly asks for public visibility.

## 6. Input and State Integrity

- When multiple compatible datasets exist or the intended version is unclear, confirm the exact `<owner>/<slug>` with the user before dispatching the run.
- Do not assume that a newly created or updated dataset version is mounted inside an already open session before publication completes. Wait for dataset processing to finish or start a fresh run after publication.

## 7. Secrets Boundary and CLI Fallback

- Never read, embed, print, log, or commit `KAGGLE_API_TOKEN`, `kaggle.json`, or any credential file into job code, `kernel-metadata.json`, logs, or output artifacts.
- Report credential availability only as present or missing, never as raw values.
- When an operation is unsupported by the official Kaggle MCP server or involves writing large artifacts directly to disk, delegate that step to the `kaggle` CLI and write outputs to disk without dumping raw content to stdout.

## Stopping Criteria

Stop immediately and ask the user before proceeding if any of the following occurs:

- `scripts/preflight_job.py` exits non-zero and the failure requires a policy override (`--allow-public`, `--skip-summary-check`, or a protected slug conflict).
- Output or dataset download size exceeds 20 MB or cannot be determined beforehand.
- Multiple candidate input datasets match and the exact `<owner>/<slug>` is ambiguous.
- The job remains failed after 2 targeted fix attempts.
- The operation would delete remote resources or change visibility from private to public.

## Quick Reference: Numeric Limits and Defaults

| Policy Area | Default / Limit | Override Condition |
|---|---|---|
| Pre-flight validation | Exit `0` required before dispatch | Explicit user approval for `--allow-public` or `--skip-summary-check` |
| Direct context read | 50 to 100 KB (a few hundred lines) | Summarize or slice before reading |
| Direct disk download | Up to 5 to 20 MB without confirmation | Above 20 MB or unknown size requires explicit user confirmation |
| Hardware | CPU (`enable_gpu: false`, `enable_tpu: false`) | Workload requires GPU/TPU or user requests it |
| Network | Internet enabled by default (`enableInternet: true`, `hasEnableInternet: true`, `enable_internet: true`) when starting sessions or notebooks via MCP | Disable (`false`) only when the user explicitly requests an offline run |
| Visibility | `is_private: true` | Explicit user request for public visibility |
| Protected slugs | All entries in `KAGGLE_PROTECTED_SLUGS` | Never modify; use a dedicated `<owner>/<slug>` |
| Progress & polling | Background SSE listener (`scripts/watch_progress.py`) or 1 to 2 quick MCP checks per turn | Pass `--exit-on alert` for early anomaly wakeup; otherwise wait for `completed`/`failed` or resume later |
| Failure retries | At most 1 to 2 targeted fixes | Stop and report root cause after ceiling is reached |
| Summary artifact | `report.md` or `metrics.json` required | `--skip-summary-check` only for approved exceptions |
