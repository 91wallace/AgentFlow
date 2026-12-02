import json
from pathlib import Path
from types import SimpleNamespace

from agentflow import verification


def test_profiles_use_existing_architecture_and_test_contracts():
    root = Path("checkout")
    quick = verification._checks("quick", root, False)
    standard = verification._checks("standard", root, False)
    full = verification._checks("full", root, False)
    assert [item[0] for item in quick] == ["config", "compile", "architecture"]
    assert [item[0] for item in standard] == ["config", "compile", "architecture", "contracts"]
    assert [item[0] for item in full] == ["config", "compile", "architecture", "suite", "cli_help", "cli_version"]
    assert "tests/test_architecture_boundary.py" in standard[2][1]
    assert "--ignore=tests/test_architecture_boundary.py" in full[3][1]
    configured_contracts = standard[3][1]
    assert "tests/test_egm_review.py" in configured_contracts
    assert "tests/test_code_review_flow.py" in configured_contracts
    assert "tests/test_objective_gate.py" in configured_contracts
    assert "tests/test_verification_command.py" in configured_contracts
    assert "tests/test_apl_codex_execution.py" in configured_contracts
    assert "tests/test_worker_and_mcp.py::test_watchdog_automatically_queues_expiry_continuation_once_without_changing_authorization" in configured_contracts


def test_run_checks_emits_structured_success_and_failfast(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "tests").mkdir()
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=1, stdout="failed\n", stderr="details\n")

    monkeypatch.setattr(verification.subprocess, "run", run)
    result = verification.run_checks("standard", fail_fast=True, root=tmp_path)
    assert result["schema_version"] == 1
    assert result["status"] == "failed"
    assert [check["id"] for check in result["checks"]] == ["config"]
    assert result["checks"][0]["stdout_tail"] == ["failed"]
    assert len(calls) == 1
    assert calls[0][1]["cwd"] == tmp_path


def test_runner_reports_command_unavailable_as_inconclusive(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "tests").mkdir()

    def unavailable(*args, **kwargs):
        raise OSError("missing executable")

    monkeypatch.setattr(verification.subprocess, "run", unavailable)
    result = verification.run_checks("quick", fail_fast=True, root=tmp_path)
    assert result["status"] == "inconclusive"
    assert result["checks"][0]["status"] == "inconclusive"
    assert result["checks"][0]["reason"] == "OSError"


def test_runner_reports_timeout_as_inconclusive_with_partial_output(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "tests").mkdir()

    def timeout(*args, **kwargs):
        assert kwargs["timeout"] == 3600
        raise verification.subprocess.TimeoutExpired(args[0], 3600, output=b"partial\n")

    monkeypatch.setattr(verification.subprocess, "run", timeout)
    result = verification.run_checks("quick", fail_fast=True, root=tmp_path)
    assert result["status"] == "inconclusive"
    assert result["checks"][0]["status"] == "inconclusive"
    assert result["checks"][0]["stdout_tail"] == ["partial"]


def test_pytest_evidence_preserves_counts_and_reported_skip_reasons():
    report = verification._pytest_evidence(
        "SKIPPED [1] tests/example.py:12: needs optional service\n"
        "4 passed, 1 skipped in 0.42s\n"
    )
    assert report["tests_run"] == 5
    assert report["passed"] == 4
    assert report["skipped"] == 1
    assert report["skip_reasons"] == ["SKIPPED [1] tests/example.py:12: needs optional service"]


def test_check_records_pytest_counts_when_summary_is_observed(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "tests").mkdir()
    monkeypatch.setattr(verification, "collect_comment_advisories", lambda root: [])
    monkeypatch.setattr(verification.subprocess, "run", lambda command, **kwargs:
                        SimpleNamespace(returncode=0, stdout="3 passed in 0.10s\n", stderr=""))
    report = verification.run_checks("quick", root=tmp_path)
    assert report["test_results"]["tests_run"] == 3
    assert report["test_results"]["passed"] == 3
    assert report["checks"][2]["test_results"]["summary"] == "3 passed in 0.10s"


def test_cli_check_routes_profile_and_failfast(monkeypatch):
    from agentflow import cli
    calls = []
    monkeypatch.setattr("agentflow.verification.main", lambda argv: calls.append(tuple(argv)) or 7)
    assert cli.main(["check", "--profile", "quick", "--fail-fast"]) == 7
    assert calls == [("--profile", "quick", "--fail-fast")]


def test_feature_map_references_real_requirements_checks_and_evidence():
    root = Path(__file__).resolve().parents[1]
    catalog = json.loads((root / "docs/feature-map.json").read_text(encoding="utf-8"))
    requirement_ids = {line.split("|")[1].strip() for line in
                       (root / "docs/requirements/index.md").read_text(encoding="utf-8").splitlines()
                       if line.startswith("|") and line.split("|")[1].strip().startswith("AF-")}
    assert catalog["schema_version"] == 1
    assert catalog["features"]
    for feature in catalog["features"]:
        assert set(feature["requirements"]) <= requirement_ids
        for check in feature["checks"]:
            assert check == "agentflow check" or (root / check).exists()
        for evidence in feature["evidence"]:
            assert (root / evidence).exists()


def test_comment_advisory_is_narrow_located_and_non_blocking(tmp_path):
    source = tmp_path / "src/agentflow/module.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "# TODO: remove temporary compatibility path\n"
        "# FIXME: verify edge case\n"
        "value = 'HACK: remove temporary string example'\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/example.py").write_text("# TODO: remove temporary test fixture\n", encoding="utf-8")
    advisory, = verification.collect_comment_advisories(tmp_path)
    assert advisory["rule_id"] == "AFV-COMMENT-001"
    assert advisory["severity"] == "info"
    assert advisory["path"] == "src/agentflow/module.py"
    assert advisory["line"] == 1


def test_effect_verification_states_are_separate_from_execution_status():
    from agentflow.apl.code_review import _effect_verification
    from agentflow.apl.contracts import ExecutionOutcome
    from agentflow.apl.failure_recovery import QualityResult

    execution = ExecutionOutcome("succeeded", "process exited zero")
    results = {
        quality: _effect_verification(quality, execution, ({"gate_id": "artifact", "status": status},))
        for quality, status in ((QualityResult.PASS, "pass"), (QualityResult.FAIL, "fail"),
                                (QualityResult.INCONCLUSIVE, "inconclusive"))
    }
    assert [item["status"] for item in results.values()] == ["confirmed", "inconclusive", "inconclusive"]
    assert all(item["execution_status"] == "succeeded" for item in results.values())
    missing = _effect_verification(
        QualityResult.FAIL, execution,
        ({"gate_id": "artifact", "status": "fail", "effect_status": "missing"},))
    assert missing["status"] == "missing"
    assert missing["gate_quality"] == "FAIL"
