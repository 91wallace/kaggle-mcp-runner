# Contributing

Contributions that keep the skill concise, deterministic, and portable across agent harnesses are welcome.

## Scope Guidelines

- Keep `SKILL.md` focused on guardrails, batch execution policy, numeric limits, and stopping criteria. Do not add MCP tutorials, tool schemas, or client-specific installation steps to `SKILL.md`.
- Keep `scripts/preflight_job.py` dependent only on the Python standard library.
- Never include personal paths, hardcoded usernames, private dataset slugs, or real tokens in examples, documentation, or tests.
- Follow the plain technical style used across the repository: no emojis, no em-dashes, no en-dashes, and no marketing copy.

## Local Validation Before Opening a PR

Run all checks locally and verify they exit with code `0`:

```bash
python3 -m py_compile scripts/preflight_job.py tests/test_preflight_job.py
python3 -m unittest discover -s tests -v
python3 scripts/preflight_job.py --help
```

## Pull Request Workflow

1. Fork the repository and create a branch from `main`.
2. Make focused changes and add or update unit tests in `tests/test_preflight_job.py`.
3. Use Conventional Commits (`feat`, `fix`, `docs`, `ci`, `test`, `chore`).
4. Ensure the `validate.yml` GitHub Actions workflow passes on your pull request.
