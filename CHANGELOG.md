# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-23

### Added

- Portable `SKILL.md` defining 7 operational guardrails, numeric budgets, and stopping criteria for Kaggle batch execution over the official Kaggle MCP server.
- Stdlib-only pre-flight validator `scripts/preflight_job.py` checking `kernel-metadata.json`, private visibility defaults, `KAGGLE_PROTECTED_SLUGS`, `.py` and `.ipynb` syntax, compact summary output (`report.md` or `metrics.json`), and basic hardcoded secret patterns.
- Offline unit test suite in `tests/test_preflight_job.py` covering metadata, protected slugs, notebook magics, syntax errors, path traversal, secret non-leakage, `--json`, and `--config-only`.
- Compact output examples in `examples/metrics.example.json` and `examples/report.example.md`.
- Bilingual documentation (`README.md` and `README.pt-BR.md`), governance files (`LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`), and GitHub Actions validation workflow (`.github/workflows/validate.yml`).
