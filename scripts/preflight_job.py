#!/usr/bin/env python3
"""Deterministic local pre-flight validator for Kaggle batch jobs.

Uses only the Python standard library. Checks kernel-metadata.json,
protected slugs, code syntax (.py and .ipynb), compact summary contract
(report.md or metrics.json), and common hardcoded secret patterns.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

PROTECTED_ENV_VAR = "KAGGLE_PROTECTED_SLUGS"
SUMMARY_FILES = ("report.md", "metrics.json")

# Build secret detection patterns without embedding literal prefix strings.
_KGAT_PREFIX = "KGAT" + "_"
_GHP_PREFIX = "ghp" + "_"
_GH_PAT_PREFIX = "github_pat" + "_"
_PRIV_KEY_START = "-----" + "BEGIN "
_PRIV_KEY_END = "PRIVATE " + "KEY-----"

SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "kaggle_token_prefix",
        re.compile(r"\b" + _KGAT_PREFIX + r"[A-Za-z0-9_-]{12,}\b"),
    ),
    (
        "kaggle_env_literal_assignment",
        re.compile(
            r"""(?i)\b(?:KAGGLE_API_TOKEN|KAGGLE_KEY)\b\s*[:=]\s*["']([^"'$\s{}<>]{8,})["']"""
        ),
    ),
    (
        "github_classic_token",
        re.compile(r"\b" + _GHP_PREFIX + r"[A-Za-z0-9]{20,}\b"),
    ),
    (
        "github_fine_grained_token",
        re.compile(r"\b" + _GH_PAT_PREFIX + r"[A-Za-z0-9_]{20,}\b"),
    ),
    (
        "private_key_header",
        re.compile(_PRIV_KEY_START + r"(?:[A-Z0-9 ]+ )?" + _PRIV_KEY_END),
    ),
    (
        "hardcoded_secret_assignment",
        re.compile(
            r"""(?i)\b[a-z0-9_]*(?:api_key|api_token|secret_key|access_token|auth_token|private_token|bearer_token)\b\s*[:=]\s*["']([A-Za-z0-9_\-./+=]{24,})["']"""
        ),
    ),
)

PLACEHOLDER_HINTS = (
    "your_",
    "example",
    "placeholder",
    "changeme",
    "replace_me",
    "dummy",
    "xxxx",
)


def _is_placeholder(value: str) -> bool:
    low = value.lower()
    return any(hint in low for hint in PLACEHOLDER_HINTS)


def _scan_text_for_secrets(text: str, rel_file: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule_name, pattern in SECRET_RULES:
            match = pattern.search(line)
            if not match:
                continue
            if match.lastindex and _is_placeholder(match.group(1)):
                continue
            findings.append(
                {
                    "code": "hardcoded_secret",
                    "rule": rule_name,
                    "file": rel_file,
                    "line": line_no,
                    "message": f"Hardcoded secret pattern matched ({rule_name}) in {rel_file}:{line_no}.",
                }
            )
    return findings


def _parse_protected_slugs(env_value: str, cli_values: list[str]) -> set[str]:
    entries: list[str] = []
    if env_value:
        entries.extend(env_value.split(","))
    for raw in cli_values:
        entries.extend(raw.split(","))
    return {item.strip().lower() for item in entries if item.strip()}


def _matches_protected_slug(kernel_id: str, protected: set[str]) -> str | None:
    full_id = kernel_id.strip().lower()
    slug_only = full_id.split("/", 1)[1] if "/" in full_id else full_id
    for entry in sorted(protected):
        if "/" in entry:
            if full_id == entry:
                return entry
        else:
            if slug_only == entry or full_id == entry:
                return entry
    return None


def _is_private_allowed(raw_value: Any, allow_public: bool) -> tuple[bool, str | None]:
    if isinstance(raw_value, bool):
        if raw_value is True:
            return True, None
        if allow_public:
            return True, None
        return False, "kernel-metadata.json sets is_private to false; pass --allow-public only with explicit approval."
    if isinstance(raw_value, str):
        norm = raw_value.strip().lower()
        if norm == "false":
            if allow_public:
                return True, None
            return False, "kernel-metadata.json sets is_private to 'false'; pass --allow-public only with explicit approval."
        if norm == "true":
            return True, None
    return False, "kernel-metadata.json field 'is_private' must be boolean true (or false with --allow-public)."


def _resolve_code_path(job_dir: Path, code_file: str) -> tuple[Path | None, str | None]:
    raw_path = Path(code_file)
    if raw_path.is_absolute():
        return None, f"code_file must be a relative path inside the job directory: {code_file}"
    base = job_dir.resolve()
    try:
        candidate = (base / raw_path).resolve()
        candidate.relative_to(base)
    except ValueError:
        return None, f"code_file escapes the job directory (path traversal blocked): {code_file}"
    if not candidate.exists():
        return None, f"code_file does not exist: {code_file}"
    if not candidate.is_file():
        return None, f"code_file is not a regular file: {code_file}"
    return candidate, None


_SHELL_ASSIGN_RE = re.compile(r"^(\s*[A-Za-z_][A-Za-z0-9_]*\s*=\s*)!.*$")


def _advance_python_line_state(
    line: str, triple_delim: str | None, bracket_depth: int
) -> tuple[str | None, int]:
    """Track triple-quoted string and bracket nesting across lines."""
    i = 0
    n = len(line)
    in_single: str | None = None
    while i < n:
        ch = line[i]
        if triple_delim is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if line.startswith(triple_delim, i):
                triple_delim = None
                i += 3
                continue
            i += 1
            continue
        if in_single is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_single:
                in_single = None
            i += 1
            continue
        if ch == "#":
            break
        if line.startswith('"""', i):
            triple_delim = '"""'
            i += 3
            continue
        if line.startswith("'''", i):
            triple_delim = "'''"
            i += 3
            continue
        if ch in ('"', "'"):
            in_single = ch
            i += 1
            continue
        if ch in "([{":
            bracket_depth += 1
        elif ch in ")]}":
            bracket_depth = max(0, bracket_depth - 1)
        i += 1
    return triple_delim, bracket_depth


def _sanitize_notebook_cell(source: str) -> str | None:
    lines = source.splitlines()
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("%%"):
            return None
        break
    cleaned: list[str] = []
    triple_delim: str | None = None
    bracket_depth = 0
    for line in lines:
        if triple_delim is None and bracket_depth == 0:
            stripped = line.lstrip()
            if stripped.startswith("%") or stripped.startswith("!"):
                indent = line[: len(line) - len(stripped)]
                cleaned.append(f"{indent}pass")
                continue
            shell_assign = _SHELL_ASSIGN_RE.match(line)
            if shell_assign:
                cleaned.append(f"{shell_assign.group(1)}None")
                continue
        cleaned.append(line)
        triple_delim, bracket_depth = _advance_python_line_state(
            line, triple_delim, bracket_depth
        )
    return "\n".join(cleaned)


def _validate_python_syntax(source: str, rel_file: str) -> list[dict[str, Any]]:
    try:
        ast.parse(source, filename=rel_file)
    except SyntaxError as exc:
        line_no = exc.lineno or 1
        return [
            {
                "code": "syntax_error",
                "file": rel_file,
                "line": line_no,
                "message": f"Python syntax error in {rel_file}:{line_no}: {exc.msg}.",
            }
        ]
    return []


def _validate_notebook(
    raw_text: str, rel_file: str
) -> tuple[list[dict[str, Any]], str]:
    errors: list[dict[str, Any]] = []
    try:
        nb = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return [
            {
                "code": "invalid_notebook_json",
                "file": rel_file,
                "line": exc.lineno,
                "message": f"Invalid notebook JSON in {rel_file}:{exc.lineno}: {exc.msg}.",
            }
        ], ""

    cells = nb.get("cells") if isinstance(nb, dict) else None
    if not isinstance(cells, list):
        return [
            {
                "code": "invalid_notebook_structure",
                "file": rel_file,
                "message": f"Notebook {rel_file} is missing a valid 'cells' list.",
            }
        ], ""

    collected_code: list[str] = []
    for idx, cell in enumerate(cells, start=1):
        if not isinstance(cell, dict):
            continue
        raw_src = cell.get("source", "")
        if isinstance(raw_src, list):
            cell_text = "".join(str(part) for part in raw_src)
        else:
            cell_text = str(raw_src)

        if cell.get("cell_type") != "code":
            continue

        collected_code.append(cell_text)
        sanitized = _sanitize_notebook_cell(cell_text)
        if sanitized is None:
            continue
        try:
            ast.parse(sanitized, filename=f"{rel_file}#cell{idx}")
        except SyntaxError as exc:
            line_no = exc.lineno or 1
            errors.append(
                {
                    "code": "notebook_syntax_error",
                    "file": rel_file,
                    "cell": idx,
                    "line": line_no,
                    "message": f"Python syntax error in {rel_file} cell {idx} line {line_no}: {exc.msg}.",
                }
            )
    return errors, "\n".join(collected_code)


def validate_job(
    job_dir: Path,
    *,
    allow_public: bool = False,
    skip_summary_check: bool = False,
    protected_slugs_cli: list[str] | None = None,
    config_only: bool = False,
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    checked_files: list[str] = []

    if not job_dir.exists() or not job_dir.is_dir():
        errors.append(
            {
                "code": "invalid_job_dir",
                "message": f"Job directory does not exist or is not a directory: {job_dir}",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    meta_path = job_dir / "kernel-metadata.json"
    if not meta_path.is_file():
        errors.append(
            {
                "code": "missing_metadata",
                "file": "kernel-metadata.json",
                "message": "Missing required kernel-metadata.json in job directory.",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    checked_files.append("kernel-metadata.json")
    try:
        meta_raw = meta_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(
            {
                "code": "unreadable_metadata",
                "file": "kernel-metadata.json",
                "message": f"Cannot read kernel-metadata.json as UTF-8: {exc}",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    errors.extend(_scan_text_for_secrets(meta_raw, "kernel-metadata.json"))

    try:
        metadata = json.loads(meta_raw)
    except json.JSONDecodeError as exc:
        errors.append(
            {
                "code": "invalid_metadata_json",
                "file": "kernel-metadata.json",
                "line": exc.lineno,
                "message": f"Invalid JSON in kernel-metadata.json:{exc.lineno}: {exc.msg}.",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    if not isinstance(metadata, dict):
        errors.append(
            {
                "code": "invalid_metadata_object",
                "file": "kernel-metadata.json",
                "message": "kernel-metadata.json must contain a JSON object.",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    kernel_id = metadata.get("id")
    code_file = metadata.get("code_file")
    has_is_private = "is_private" in metadata

    if not isinstance(kernel_id, str) or not kernel_id.strip():
        errors.append(
            {
                "code": "missing_id",
                "file": "kernel-metadata.json",
                "message": "kernel-metadata.json requires a non-empty string 'id'.",
            }
        )
    else:
        protected = _parse_protected_slugs(
            os.environ.get(PROTECTED_ENV_VAR, ""),
            protected_slugs_cli or [],
        )
        matched = _matches_protected_slug(kernel_id, protected)
        if matched is not None:
            errors.append(
                {
                    "code": "protected_slug",
                    "file": "kernel-metadata.json",
                    "message": f"Target slug '{kernel_id}' matches protected entry '{matched}'.",
                }
            )

    if not isinstance(code_file, str) or not code_file.strip():
        errors.append(
            {
                "code": "missing_code_file",
                "file": "kernel-metadata.json",
                "message": "kernel-metadata.json requires a non-empty string 'code_file'.",
            }
        )

    if not has_is_private:
        errors.append(
            {
                "code": "missing_is_private",
                "file": "kernel-metadata.json",
                "message": "kernel-metadata.json requires the 'is_private' field.",
            }
        )
    else:
        ok_priv, priv_msg = _is_private_allowed(metadata["is_private"], allow_public)
        if not ok_priv and priv_msg:
            errors.append(
                {
                    "code": "public_visibility_blocked",
                    "file": "kernel-metadata.json",
                    "message": priv_msg,
                }
            )

    if config_only or not isinstance(code_file, str) or not code_file.strip():
        return {
            "ok": len(errors) == 0,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    code_path, path_err = _resolve_code_path(job_dir, code_file)
    if path_err or code_path is None:
        errors.append(
            {
                "code": "invalid_code_file",
                "file": code_file,
                "message": path_err or "Invalid code_file path.",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    rel_code = str(code_path.relative_to(job_dir.resolve()))
    checked_files.append(rel_code)

    try:
        code_raw = code_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(
            {
                "code": "unreadable_code_file",
                "file": rel_code,
                "message": f"Cannot read code file {rel_code} as UTF-8: {exc}",
            }
        )
        return {
            "ok": False,
            "job_dir": str(job_dir),
            "checked_files": checked_files,
            "errors": errors,
            "warnings": warnings,
        }

    errors.extend(_scan_text_for_secrets(code_raw, rel_code))

    suffix = code_path.suffix.lower()
    summary_corpus = code_raw
    if suffix == ".py":
        errors.extend(_validate_python_syntax(code_raw, rel_code))
    elif suffix == ".ipynb":
        nb_errors, nb_code = _validate_notebook(code_raw, rel_code)
        errors.extend(nb_errors)
        summary_corpus = nb_code
    else:
        warnings.append(
            {
                "code": "syntax_check_skipped",
                "file": rel_code,
                "message": f"Syntax validation skipped for unsupported extension '{suffix or '<none>'}'.",
            }
        )

    if not skip_summary_check:
        if not any(name in summary_corpus for name in SUMMARY_FILES):
            errors.append(
                {
                    "code": "missing_summary_contract",
                    "file": rel_code,
                    "message": (
                        f"Code file {rel_code} does not reference 'report.md' or 'metrics.json'. "
                        "Write a compact summary or pass --skip-summary-check."
                    ),
                }
            )

    return {
        "ok": len(errors) == 0,
        "job_dir": str(job_dir),
        "checked_files": checked_files,
        "errors": errors,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preflight_job.py",
        description=(
            "Validate a Kaggle batch job directory before dispatch: "
            "metadata, visibility, protected slugs, syntax, compact summary output, "
            "and hardcoded secret hygiene."
        ),
    )
    parser.add_argument(
        "job_dir",
        type=Path,
        help="Path to the directory containing kernel-metadata.json and the job code file.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit validation result as structured JSON.",
    )
    parser.add_argument(
        "--allow-public",
        action="store_true",
        help="Allow is_private: false in kernel-metadata.json.",
    )
    parser.add_argument(
        "--skip-summary-check",
        action="store_true",
        help="Skip requiring a reference to report.md or metrics.json in the job code.",
    )
    parser.add_argument(
        "--protected-slug",
        action="append",
        default=[],
        help=(
            "Additional protected slug or owner/slug to block (repeatable or comma-separated). "
            f"Combined with the {PROTECTED_ENV_VAR} environment variable."
        ),
    )
    parser.add_argument(
        "--config-only",
        action="store_true",
        help="Validate only kernel-metadata.json and protected slugs.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result = validate_job(
        args.job_dir,
        allow_public=args.allow_public,
        skip_summary_check=args.skip_summary_check,
        protected_slugs_cli=args.protected_slug,
        config_only=args.config_only,
    )

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        status = "PASS" if result["ok"] else "FAIL"
        print(f"Pre-flight {status}: {result['job_dir']}")
        for warn in result["warnings"]:
            print(f"WARNING [{warn['code']}]: {warn['message']}")
        for err in result["errors"]:
            print(f"ERROR [{err['code']}]: {err['message']}")

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
