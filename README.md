# kaggle-mcp-runner

English | [Português (Brasil)](README.pt-BR.md)

[![Validate](https://github.com/91wallace/kaggle-mcp-runner/actions/workflows/validate.yml/badge.svg)](https://github.com/91wallace/kaggle-mcp-runner/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## 1. Problem and Objective

`kaggle-mcp-runner` is a portable `SKILL.md` package following the Agent Skills convention. It provides a guardrails, batch execution policy, and local pre-flight validation layer over the official Kaggle Model Context Protocol (MCP) server and the Kaggle API CLI fallback. It is designed for coding agents such as Claude Code, Codex, and Antigravity, and intentionally omits MCP tutorials, tool schemas, and installation guides from the skill prompt.

## 2. Execution Flow

```mermaid
flowchart LR
    A[Coding Agent] --> B[SKILL.md Policy Rules]
    B --> C[scripts/preflight_job.py]
    C -->|Exit 0| D[Official Kaggle MCP / CLI Fallback]
    C -->|Non-zero| A
    D --> E["Compact Summary: report.md or metrics.json"]
    E --> A
```

## 3. Design Decisions and Trade-offs

- **Context budget vs. disk budget:** agents read compact summaries (`report.md` or `metrics.json`) capped at 50 to 100 KB instead of dumping logs or multi-megabyte tables into context. Downloads up to 5 to 20 MB go directly to disk; anything larger or of unknown size requires user confirmation.
- **Deterministic pre-flight vs. prompt-only rules:** prompt instructions alone are easy to bypass under time pressure. `scripts/preflight_job.py` enforces metadata, visibility, protected slugs, `.py` and `.ipynb` syntax (safely handling cell magics, line magics, and multiline strings or parenthesized expressions), UTF-8 readability, summary contract, and basic secret detection with structured exit codes before any remote push.
- **Event-driven progress vs. short polling:** when an outbound HTTPS/SSE relay (such as `ntfy` or a self-hosted SSE endpoint) is configured, `scripts/watch_progress.py` runs in the background with no open local ports or tunnels, writes live compact updates to `progress.json`, and exits on `completed` (`0`), `failed` (`2`), `timeout` (`3`), or anomaly alerts (`4` via `--exit-on alert`) so the agent wakes up reactively. Without a relay, limiting MCP status checks to 1 to 2 quick polls per turn and capping failure retries at 1 to 2 targeted fixes avoids blocking turns and burning accelerator quota.
- **Private by default:** `is_private: true` is mandatory unless the user explicitly approves `--allow-public`, preventing accidental exposure of notebooks or datasets.
- **Protected slugs via environment variable:** `KAGGLE_PROTECTED_SLUGS` decouples personal interactive workspace names from the repository so the skill stays generic and portable across teams.

## 4. Current Status and Limitations

| Scope | Validated Locally and in CI | Depends on External User Setup |
|---|---|---|
| `SKILL.md` frontmatter, length (under 100 lines), and internal links (7 Markdown files) | Yes (local check and GitHub Actions `validate.yml` on `main`) | Harness-specific skill loading paths |
| `scripts/preflight_job.py` and `scripts/watch_progress.py` (`--sse-url`, `--exit-on`, `progress.json`, `examples/progress_emitter.py`) | Yes (offline `unittest` suite, local and CI) | User-provided `KAGGLE_PROTECTED_SLUGS`, SSE relay URL, and `KAGGLE_PROGRESS_TOKEN` |
| Secret pattern hygiene and env-var non-false-positive (`os.environ["KAGGLE_API_TOKEN"]`) | Yes (regex-based, offline, local and CI) | Dedicated secret scanners in user repositories |
| Live remote batch execution and status polling | No (offline repo tests only) | Official Kaggle MCP server registration, `KAGGLE_API_TOKEN`, and Kaggle account quotas |
| Large artifact download fallback | No (policy only) | Installed `kaggle` CLI authenticated via `KAGGLE_API_TOKEN` |

Repository state: branch `main` and release `v0.1.0` are published at `91wallace/kaggle-mcp-runner` with the `Validate` workflow passing on GitHub Actions.

## 5. Installation and Setup

Clone the repository locally:

```bash
git clone https://github.com/91wallace/kaggle-mcp-runner.git ~/kaggle-mcp-runner
```

Create a symlink in the skill directory used by your agent harness (exact global paths can vary by harness version or OS):

```bash
# Codex and cross-harness standard directory
mkdir -p ~/.agents/skills
ln -sfn ~/kaggle-mcp-runner ~/.agents/skills/kaggle-mcp-runner

# Claude Code
mkdir -p ~/.claude/skills
ln -sfn ~/kaggle-mcp-runner ~/.claude/skills/kaggle-mcp-runner

# Antigravity (check if your version already reads ~/.agents/skills before adding a second link)
mkdir -p ~/.gemini/config/skills
ln -sfn ~/kaggle-mcp-runner ~/.gemini/config/skills/kaggle-mcp-runner
```

Export credentials and protected workspace slugs in your shell environment (never store literal tokens in repository or MCP config files):

```bash
export KAGGLE_API_TOKEN="<your-token-from-kaggle-settings>"
export KAGGLE_PROTECTED_SLUGS="interactive-cpu,interactive-gpu"
```

Register the official Kaggle MCP server in your client according to your harness documentation, referencing `KAGGLE_API_TOKEN` from the environment or using OAuth.

Example prompt once installed:

```text
Prepare the job in ./jobs/exp-04 for batch execution on Kaggle using kaggle-mcp-runner:
run <skill_dir>/scripts/preflight_job.py first, keep it private on CPU with internet enabled, and report the metrics from metrics.json.
```

## 6. Compact Output Contract

Every batch script must write a small summary artifact (`report.md` or `metrics.json`) so the agent can inspect results without exhausting context:

- [examples/metrics.example.json](examples/metrics.example.json)
- [examples/report.example.md](examples/report.example.md)
- [examples/progress_emitter.py](examples/progress_emitter.py)

Quick pre-flight and background progress listener invocation (resolved from the installed `<skill_dir>`):

```bash
python3 <skill_dir>/scripts/preflight_job.py /path/to/job_dir
python3 <skill_dir>/scripts/preflight_job.py /path/to/job_dir --json
python3 <skill_dir>/scripts/preflight_job.py /path/to/job_dir --config-only

# Optional outbound HTTPS/SSE progress listener (no local port or tunnel needed)
export KAGGLE_PROGRESS_SSE_URL="https://ntfy.sh/<random-high-entropy-topic>/sse"
python3 <skill_dir>/scripts/watch_progress.py --run-id exp-04 --state-file progress.json --exit-on alert
```

Never include `KAGGLE_API_TOKEN`, credentials, or sensitive dataset rows in progress payloads. Use a high-entropy random topic name or an authenticated self-hosted SSE relay with `KAGGLE_PROGRESS_TOKEN` (env var or Kaggle Secrets).

## 7. Local Validation and Project Files

Run the local checks before opening a pull request:

```bash
python3 -m py_compile scripts/preflight_job.py scripts/watch_progress.py examples/progress_emitter.py tests/test_preflight_job.py tests/test_watch_progress.py
python3 -m unittest discover -s tests -v
python3 scripts/preflight_job.py --help
python3 scripts/watch_progress.py --help
```

- [CONTRIBUTING.md](CONTRIBUTING.md)
- [SECURITY.md](SECURITY.md)
- [CHANGELOG.md](CHANGELOG.md)
- [LICENSE](LICENSE)
