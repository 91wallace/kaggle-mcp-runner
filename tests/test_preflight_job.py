#!/usr/bin/env python3
"""Unit tests for scripts/preflight_job.py (stdlib unittest, offline)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "preflight_job.py"


def _write_job(
    base: Path,
    metadata: dict,
    code_filename: str | None = "train.py",
    code_content: str | None = None,
) -> Path:
    meta_path = base / "kernel-metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    if code_filename is not None and code_content is not None:
        target = base / code_filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code_content, encoding="utf-8")
    return base


def _run_preflight(
    job_dir: Path,
    extra_args: list[str] | None = None,
    env_override: dict[str, str | None] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("KAGGLE_PROTECTED_SLUGS", None)
    if env_override:
        for key, value in env_override.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    cmd = [sys.executable, str(SCRIPT_PATH), str(job_dir)]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)


class TestPreflightJob(unittest.TestCase):
    def test_valid_private_python_job_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-exp-01",
                    "title": "batch-exp-01",
                    "code_file": "train.py",
                    "language": "python",
                    "kernel_type": "script",
                    "is_private": True,
                },
                "train.py",
                "import json\nwith open('metrics.json', 'w') as f:\n    json.dump({'ok': True}, f)\n",
            )
            proc = _run_preflight(job_dir)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Pre-flight PASS", proc.stdout)

    def test_valid_private_notebook_with_magics_passes(self) -> None:
        notebook = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {},
            "cells": [
                {
                    "cell_type": "markdown",
                    "metadata": {},
                    "source": ["# Experiment summary\n"],
                },
                {
                    "cell_type": "code",
                    "metadata": {},
                    "source": [
                        "%matplotlib inline\n",
                        "!echo ok\n",
                        "with open('report.md', 'w') as f:\n",
                        "    f.write('# Summary\\nStatus: ok\\n')\n",
                    ],
                },
                {
                    "cell_type": "code",
                    "metadata": {},
                    "source": [
                        "%%bash\n",
                        "ls -la\n",
                    ],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-nb-01",
                    "title": "batch-nb-01",
                    "code_file": "run.ipynb",
                    "language": "python",
                    "kernel_type": "notebook",
                    "is_private": True,
                },
                "run.ipynb",
                json.dumps(notebook),
            )
            proc = _run_preflight(job_dir)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_protected_slug_blocked_via_env_simple_and_full(self) -> None:
        code = "open('report.md', 'w').write('ok')\n"
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "Alice/Interactive-Lab",
                    "code_file": "run.py",
                    "is_private": True,
                },
                "run.py",
                code,
            )
            proc_simple = _run_preflight(
                job_dir,
                env_override={"KAGGLE_PROTECTED_SLUGS": "scratch-pad, interactive-lab"},
            )
            self.assertNotEqual(proc_simple.returncode, 0)
            self.assertIn("protected_slug", proc_simple.stdout)

            proc_full = _run_preflight(
                job_dir,
                env_override={"KAGGLE_PROTECTED_SLUGS": "alice/interactive-lab"},
            )
            self.assertNotEqual(proc_full.returncode, 0)
            self.assertIn("protected_slug", proc_full.stdout)

            proc_other_owner = _run_preflight(
                job_dir,
                env_override={"KAGGLE_PROTECTED_SLUGS": "bob/interactive-lab"},
            )
            self.assertEqual(proc_other_owner.returncode, 0, proc_other_owner.stdout)

    def test_protected_slug_blocked_via_cli_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/shared-workspace",
                    "code_file": "run.py",
                    "is_private": True,
                },
                "run.py",
                "open('metrics.json', 'w').write('{}')\n",
            )
            proc = _run_preflight(
                job_dir, extra_args=["--protected-slug", "shared-workspace"]
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("protected_slug", proc.stdout)

    def test_public_job_blocked_by_default_and_allowed_with_flag(self) -> None:
        for false_val in (False, "false", "False"):
            with self.subTest(is_private=false_val):
                with tempfile.TemporaryDirectory() as tmp:
                    job_dir = _write_job(
                        Path(tmp),
                        {
                            "id": "demo-owner/batch-pub-01",
                            "code_file": "run.py",
                            "is_private": false_val,
                        },
                        "run.py",
                        "open('report.md', 'w').write('ok')\n",
                    )
                    blocked = _run_preflight(job_dir)
                    self.assertNotEqual(blocked.returncode, 0)
                    self.assertIn("public_visibility_blocked", blocked.stdout)

                    allowed = _run_preflight(job_dir, extra_args=["--allow-public"])
                    self.assertEqual(allowed.returncode, 0, allowed.stdout)

    def test_python_syntax_error_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-syntax-py",
                    "code_file": "broken.py",
                    "is_private": True,
                },
                "broken.py",
                "def broken(:\n    open('report.md', 'w').write('x')\n",
            )
            proc = _run_preflight(job_dir)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("syntax_error", proc.stdout)

    def test_notebook_syntax_error_rejected(self) -> None:
        notebook = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {},
            "cells": [
                {
                    "cell_type": "code",
                    "metadata": {},
                    "source": [
                        "open('metrics.json', 'w').write('{}')\n",
                        "if True\n",
                        "    print('missing colon')\n",
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-syntax-nb",
                    "code_file": "broken.ipynb",
                    "is_private": True,
                },
                "broken.ipynb",
                json.dumps(notebook),
            )
            proc = _run_preflight(job_dir)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("notebook_syntax_error", proc.stdout)

    def test_path_traversal_in_code_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside.py"
            outside.write_text("open('report.md', 'w').write('ok')\n", encoding="utf-8")
            job_dir = root / "job"
            job_dir.mkdir()
            _write_job(
                job_dir,
                {
                    "id": "demo-owner/batch-traversal",
                    "code_file": "../outside.py",
                    "is_private": True,
                },
                code_filename=None,
            )
            proc = _run_preflight(job_dir)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("invalid_code_file", proc.stdout)

    def test_missing_summary_contract_rejected_and_overridable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-no-summary",
                    "code_file": "run.py",
                    "is_private": True,
                },
                "run.py",
                "print('hello without compact output')\n",
            )
            blocked = _run_preflight(job_dir)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("missing_summary_contract", blocked.stdout)

            allowed = _run_preflight(job_dir, extra_args=["--skip-summary-check"])
            self.assertEqual(allowed.returncode, 0, allowed.stdout)

    def test_synthetic_secret_blocked_without_leaking_value(self) -> None:
        synthetic_kaggle = "KGAT" + "_" + ("a1B2c3D4" * 3)
        synthetic_gh = "ghp" + "_" + ("Z9y8X7w6V5" * 4)
        synthetic_pem = "-----" + "BEGIN " + "RSA " + "PRIVATE " + "KEY-----"
        code = (
            f'TOKEN_A = "{synthetic_kaggle}"\n'
            f'TOKEN_B = "{synthetic_gh}"\n'
            f'PEM = "{synthetic_pem}"\n'
            "open('metrics.json', 'w').write('{}')\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-secret-test",
                    "code_file": "run.py",
                    "is_private": True,
                },
                "run.py",
                code,
            )
            proc = _run_preflight(job_dir, extra_args=["--json"])
            self.assertNotEqual(proc.returncode, 0)
            combined = proc.stdout + proc.stderr
            self.assertNotIn(synthetic_kaggle, combined)
            self.assertNotIn(synthetic_gh, combined)
            self.assertNotIn(synthetic_pem, combined)
            payload = json.loads(proc.stdout)
            rules = {err.get("rule") for err in payload["errors"]}
            self.assertIn("kaggle_token_prefix", rules)
            self.assertIn("github_classic_token", rules)
            self.assertIn("private_key_header", rules)

    def test_legitimate_env_var_usage_not_flagged_as_secret(self) -> None:
        code = (
            "import os\n"
            'token = os.environ["KAGGLE_API_TOKEN"]\n'
            'alt = os.environ.get("KAGGLE_KEY", "")\n'
            'cfg = {"env_var": "KAGGLE_API_TOKEN"}\n'
            "open('metrics.json', 'w').write('{}')\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-env-safe",
                    "code_file": "run.py",
                    "is_private": True,
                },
                "run.py",
                code,
            )
            proc = _run_preflight(job_dir, extra_args=["--json"])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["errors"], [])

    def test_json_output_mode_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-json-ok",
                    "code_file": "run.py",
                    "is_private": True,
                },
                "run.py",
                "open('report.md', 'w').write('summary')\n",
            )
            proc = _run_preflight(job_dir, extra_args=["--json"])
            self.assertEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["errors"], [])
            self.assertIn("kernel-metadata.json", payload["checked_files"])
            self.assertIn("run.py", payload["checked_files"])

    def test_notebook_multiline_string_and_parens_with_percent_or_bang_pass(self) -> None:
        notebook = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {},
            "cells": [
                {
                    "cell_type": "code",
                    "metadata": {},
                    "source": [
                        "files = !ls\n",
                        'TEMPLATE = """\n',
                        "!important note\n",
                        "%Y-%m-%d\n",
                        '"""\n',
                        "remainder = (\n",
                        "    17\n",
                        "    % 5\n",
                        ")\n",
                        "open('report.md', 'w').write(f'{TEMPLATE}{remainder}')\n",
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-nb-multiline",
                    "code_file": "run.ipynb",
                    "is_private": True,
                },
                "run.ipynb",
                json.dumps(notebook),
            )
            proc = _run_preflight(job_dir, extra_args=["--json"])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])

    def test_non_utf8_files_return_clean_json_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "kernel-metadata.json").write_bytes(b"\xff\xfe\x00invalid")
            proc_meta = _run_preflight(base, extra_args=["--json"])
            self.assertNotEqual(proc_meta.returncode, 0)
            self.assertEqual(proc_meta.stderr, "")
            payload_meta = json.loads(proc_meta.stdout)
            self.assertFalse(payload_meta["ok"])
            self.assertEqual(payload_meta["errors"][0]["code"], "unreadable_metadata")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_job(
                base,
                {
                    "id": "demo-owner/batch-bad-encoding",
                    "code_file": "run.py",
                    "is_private": True,
                },
                code_filename=None,
            )
            (base / "run.py").write_bytes(b"x = '\xe9'\n")
            proc_code = _run_preflight(base, extra_args=["--json"])
            self.assertNotEqual(proc_code.returncode, 0)
            self.assertEqual(proc_code.stderr, "")
            payload_code = json.loads(proc_code.stdout)
            self.assertFalse(payload_code["ok"])
            self.assertEqual(payload_code["errors"][0]["code"], "unreadable_code_file")

    def test_config_only_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = _write_job(
                Path(tmp),
                {
                    "id": "demo-owner/batch-config-only",
                    "code_file": "missing.py",
                    "is_private": True,
                },
                code_filename=None,
            )
            proc = _run_preflight(job_dir, extra_args=["--config-only", "--json"])
            self.assertEqual(proc.returncode, 0, proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["checked_files"], ["kernel-metadata.json"])


if __name__ == "__main__":
    unittest.main()
