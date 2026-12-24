# Security Policy

## Credential Hygiene

- Never commit, print, log, or paste `KAGGLE_API_TOKEN`, `kaggle.json`, `.env` files, or signed download URLs into issues, pull requests, job scripts, or `kernel-metadata.json`.
- Always supply credentials through environment variables (`KAGGLE_API_TOKEN`) or OAuth flows managed by the MCP client.

## Scope of the Local Secret Detector

`scripts/preflight_job.py` includes a lightweight regex-based detector for common hardcoded secret patterns (such as Kaggle token prefixes, GitHub token prefixes, private key headers, and obvious credential assignments).

- When a pattern matches, the validator reports only the file path, line number, and rule name. It never prints the matched secret value.
- This check is a pre-flight guardrail, not a replacement for dedicated secret scanning tools (for example, GitHub Secret Scanning, gitleaks, or trufflehog).

## Reporting a Vulnerability

If you discover a security issue in this repository:

1. Use GitHub Private Vulnerability Reporting on `91wallace/kaggle-mcp-runner` whenever available.
2. If private reporting is unavailable, open a minimal issue describing the class of problem without including tokens, private URLs, or reproducible exploit payloads, and wait for maintainer contact.
