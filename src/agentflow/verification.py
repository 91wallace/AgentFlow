"""Deterministic repository checks used by the AgentFlow CLI."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
import subprocess
import sys
import time
import tokenize
from typing import Sequence


STANDARD_TESTS = (
    "tests/test_code_review_flow.py",
    "tests/test_egm_review.py",
    "tests/test_objective_gate.py",
    "tests/test_apl_codex_execution.py",
    "tests/test_apl_codex_planner.py",
    "tests/test_verification_command.py",
    "tests/test_apl_authorized_execution.py",
    "tests/test_ccg_integration.py",
    "tests/test_compact_protocol.py",
    "tests/test_semantic_dictionary.py",
    "tests/test_handoff.py",
    "tests/test_state_recovery.py",
    "tests/test_p1_autonomous_execution.py",
    "tests/test_worker_and_mcp.py::test_watchdog_automatically_queues_expiry_continuation_once_without_changing_authorization",
    "tests/test_worker_and_mcp.py::test_watchdog_preserves_paused_cancelled_revoked_and_ambiguous_expiry_runs",
    "tests/test_worker_and_mcp.py::test_watchdog_queues_near_expiry_continuity_at_safe_task_boundary",
    "tests/test_worker_and_mcp.py::test_watchdog_queues_version_drift_continuity_at_safe_task_boundary",
)
_PATCH_COMMENT = re.compile(
    r"\b(?:TODO|FIXME|HACK|WORKAROUND)\b.*\b(?:temporary|until|remove|replace|cleanup|delete)\b",
    re.IGNORECASE,
)
_PYTEST_SUMMARY = re.compile(r"(?P<count>\d+) (?P<kind>passed|failed|skipped|error|xfailed|xpassed)")


def find_project_root(start: Path | None = None) -> Path:
    """Find the checkout owning the current invocation without changing cwd."""
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "tests").is_dir():
            return candidate
    raise FileNotFoundError("AgentFlow source checkout (pyproject.toml and tests/) not found")


def collect_comment_advisories(root: Path) -> list[dict]:
    """Report narrowly matched temporary production-code comments without blocking."""
    source_root = root / "src" / "agentflow"
    advisories = []
    if not source_root.is_dir():
        return advisories
    for path in sorted(source_root.rglob("*.py")):
        try:
            with tokenize.open(path) as source:
                comments = (item for item in tokenize.generate_tokens(source.readline)
                            if item.type == tokenize.COMMENT)
                for item in comments:
                    if _PATCH_COMMENT.search(item.string):
                        advisories.append({
                            "rule_id": "AFV-COMMENT-001",
                            "severity": "info",
                            "path": path.relative_to(root).as_posix(),
                            "line": item.start[0],
                            "cause": "comment marks a temporary workaround or pending removal",
                            "recommendation": (
                                "confirm the condition/owner or preserve the rationale in a durable decision"
                            ),
                            "exception": (
                                "intentional compatibility notes remain valid when their rationale is current"
                            ),
                        })
        except (OSError, UnicodeError, tokenize.TokenError, IndentationError, SyntaxError):
            # Compile/config checks report source failures; advisory scanning never hides them.
            continue
    return advisories


def _checks(profile: str, root: Path, fail_fast: bool) -> list[tuple[str, tuple[str, ...]]]:
    python = sys.executable
    config_check = (
        "import pathlib,tomllib; "
        "p=tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8')); "
        "assert p['project']['requires-python']=='>=3.11'; "
        "assert p['tool']['pytest']['ini_options']['testpaths']==['tests']"
    )
    checks: list[tuple[str, tuple[str, ...]]] = [
        ("config", (python, "-c", config_check)),
        ("compile", (python, "-m", "compileall", "-q", "src/agentflow")),
        ("architecture", (python, "-m", "pytest", "-q", "-ra", *(('-x',) if fail_fast else ()),
                           "tests/test_architecture_boundary.py")),
    ]
    if profile == "standard":
        checks.append(("contracts", (python, "-m", "pytest", "-q", "-ra",
                                       *(("-x",) if fail_fast else ()), *STANDARD_TESTS)))
    elif profile == "full":
        checks.extend((
            ("suite", (python, "-m", "pytest", "-q", "-ra", *(("-x",) if fail_fast else ()),
                       "tests", "--ignore=tests/test_architecture_boundary.py")),
            ("cli_help", (python, "-c", "from agentflow.cli import main; raise SystemExit(main(['--help']))")),
            ("cli_version", (python, "-c", "from agentflow.cli import main; raise SystemExit(main(['--version']))")),
        ))
    return checks


def _tail(output: str | bytes | None) -> list[str]:
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    return (output or "").splitlines()[-40:]


def _pytest_evidence(output: str | bytes | None) -> dict | None:
    """Extract counts and skip reasons only from pytest's emitted summary."""
    lines = (output.decode("utf-8", errors="replace") if isinstance(output, bytes)
             else output or "").splitlines()
    summaries = [line for line in lines if " in " in line and _PYTEST_SUMMARY.search(line)]
    if not summaries:
        return None
    summary = summaries[-1]
    counts = {name: 0 for name in ("passed", "failed", "skipped", "error", "xfailed", "xpassed")}
    for match in _PYTEST_SUMMARY.finditer(summary):
        counts[match.group("kind")] += int(match.group("count"))
    skips = [line.strip() for line in lines if "SKIPPED" in line or "XFAIL" in line]
    return {"summary": summary.strip(), "tests_run": sum(counts.values()),
            **counts, "skip_reasons": skips}


def run_checks(profile: str = "standard", *, fail_fast: bool = False,
               root: Path | None = None) -> dict:
    """Run checks locally and return machine-readable evidence; no provider calls."""
    if profile not in {"quick", "standard", "full"}:
        raise ValueError("unsupported verification profile")
    project_root = (root or find_project_root()).resolve()
    records: list[dict] = []
    overall_started = time.monotonic()
    checks = _checks(profile, project_root, fail_fast)
    for check_id, command in checks:
        started = time.monotonic()
        try:
            result = subprocess.run(command, cwd=project_root, capture_output=True, text=True,
                                    errors="replace", check=False, timeout=3600)
            record = {
                "id": check_id,
                "status": "passed" if result.returncode == 0 else "failed",
                "exit_code": result.returncode,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "command": list(command),
                "stdout_tail": _tail(result.stdout),
                "stderr_tail": _tail(result.stderr),
                "evidence": {"kind": "subprocess", "exit_observed": True},
            }
            if "pytest" in command:
                record["test_results"] = _pytest_evidence(result.stdout + "\n" + result.stderr)
        except subprocess.TimeoutExpired as exc:
            record = {"id": check_id, "status": "inconclusive", "exit_code": None,
                      "elapsed_seconds": round(time.monotonic() - started, 3),
                      "command": list(command), "reason": "timeout",
                      "stdout_tail": _tail(exc.stdout), "stderr_tail": _tail(exc.stderr)}
            if "pytest" in command:
                record["test_results"] = _pytest_evidence(exc.stdout) or _pytest_evidence(exc.stderr)
        except OSError as exc:
            record = {"id": check_id, "status": "inconclusive", "exit_code": None,
                      "elapsed_seconds": round(time.monotonic() - started, 3),
                      "command": list(command), "reason": type(exc).__name__}
        records.append(record)
        if fail_fast and record["status"] != "passed":
            break
    return {
        "schema_version": 1,
        "profile": profile,
        "status": (
            "failed" if any(item["status"] == "failed" for item in records)
            else "inconclusive" if any(item["status"] == "inconclusive" for item in records)
            or len(records) != len(checks)
            else "passed"
        ),
        "repository": project_root.name,
        "elapsed_seconds": round(time.monotonic() - overall_started, 3),
        "checks": records,
        "test_results": _aggregate_test_results(records),
        "advisories": collect_comment_advisories(project_root),
    }


def _aggregate_test_results(records: list[dict]) -> dict:
    names = ("tests_run", "passed", "failed", "skipped", "error", "xfailed", "xpassed")
    selected = [item["test_results"] for item in records if item.get("test_results")]
    return {name: sum(item[name] for item in selected) for name in names} | {
        "skip_reasons": [reason for item in selected for reason in item["skip_reasons"]],
        "reported_by": [item["id"] for item in records if item.get("test_results")],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentflow check")
    parser.add_argument("--profile", choices=("quick", "standard", "full"), default="standard")
    parser.add_argument("--fail-fast", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = run_checks(args.profile, fail_fast=args.fail_fast)
    except (FileNotFoundError, ValueError) as exc:
        report = {"schema_version": 1, "profile": args.profile, "status": "inconclusive",
                  "checks": [], "advisories": [], "reason": str(exc)}
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == "passed" else 1

