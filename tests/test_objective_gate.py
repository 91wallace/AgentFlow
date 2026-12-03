import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from agentflow.validation.objective_gate import _run_check


def run_gate(root, *, checks, artifacts, criteria=("criterion-one",),
             snapshot_digest="sha256:" + "a" * 64, ati_db=None):
    module_root = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(module_root)}
    command = [
        sys.executable, "-m", "agentflow.validation.objective_gate",
        "--gate-id", "gate-test", "--definition-revision", "1",
        "--snapshot-digest", snapshot_digest,
        "--criteria-json", json.dumps(list(criteria)),
        "--checks-json", json.dumps(checks),
        "--artifacts-json", json.dumps(artifacts),
    ]
    if ati_db is not None:
        command.extend(("--ati-db", str(ati_db)))
    return subprocess.run(command, cwd=root, env=env, capture_output=True,
                          text=True, timeout=30)


def test_objective_gate_reuses_only_exact_ati_evidence(tmp_path):
    control = tmp_path / ".agentflow"
    control.mkdir()
    (control / "state.sqlite3").touch()
    counter = tmp_path / "counter.txt"
    runner = tmp_path / "check.py"
    runner.write_text(
        "from pathlib import Path\n"
        f"counter = Path({str(counter)!r})\n"
        "counter.write_text(str(int(counter.read_text()) + 1) if counter.exists() else '1')\n",
        encoding="utf-8")
    check = {"id": "functional", "label": "synthetic functional check",
             "executable": str(Path(sys.executable).resolve()),
             "sha256": "sha256:" + hashlib.sha256(Path(sys.executable).resolve().read_bytes()).hexdigest(),
             "arguments": [str(runner)], "version": "test-v1", "package_directory": "",
             "script_name": "", "script_sha256": "", "criterion_ids": ["criterion-one"]}
    artifacts = [{"criterion_id": "criterion-two", "path": "check.py",
                  "kind": "exists", "expected": ""}]
    first = run_gate(tmp_path, checks=[check], artifacts=artifacts,
                     criteria=("criterion-one", "criterion-two"))
    assert first.returncode == 0, first.stderr
    first_evidence = json.loads(first.stdout)["evidence"]
    assert "ATI executed: functional" in first_evidence[0]["summary"]

    repeated = run_gate(tmp_path, checks=[check], artifacts=artifacts,
                        criteria=("criterion-one", "criterion-two"))
    assert repeated.returncode == 0, repeated.stderr
    repeated_evidence = json.loads(repeated.stdout)["evidence"]
    assert "ATI reused: functional" in repeated_evidence[0]["summary"]
    assert counter.read_text(encoding="utf-8") == "1"

    changed_snapshot = run_gate(tmp_path, checks=[check], artifacts=artifacts,
                                criteria=("criterion-one", "criterion-two"),
                                snapshot_digest="sha256:" + "b" * 64)
    assert changed_snapshot.returncode == 0, changed_snapshot.stderr
    changed_snapshot_evidence = json.loads(changed_snapshot.stdout)["evidence"]
    assert "ATI executed: functional" in changed_snapshot_evidence[0]["summary"]
    assert counter.read_text(encoding="utf-8") == "2"

    changed_check = {**check, "version": "test-v2"}
    changed_definition = run_gate(tmp_path, checks=[changed_check], artifacts=artifacts,
                                  criteria=("criterion-one", "criterion-two"),
                                  snapshot_digest="sha256:" + "b" * 64)
    assert changed_definition.returncode == 0, changed_definition.stderr
    changed_definition_evidence = json.loads(changed_definition.stdout)["evidence"]
    assert "ATI executed: functional" in changed_definition_evidence[0]["summary"]
    assert counter.read_text(encoding="utf-8") == "3"


def test_objective_gate_reuses_unaffected_scope_and_invalidates_changed_dependencies(tmp_path):
    control = tmp_path / ".agentflow"
    control.mkdir()
    (control / "state.sqlite3").touch()
    source = tmp_path / "src.py"
    source.write_text("value = 1\n", encoding="utf-8")
    unrelated = tmp_path / "unrelated.py"
    unrelated.write_text("other = 1\n", encoding="utf-8")
    counter = tmp_path / "counter.txt"
    runner = tmp_path / "check.py"
    runner.write_text(
        "from pathlib import Path\n"
        f"counter = Path({str(counter)!r})\n"
        "counter.write_text(str(int(counter.read_text()) + 1) if counter.exists() else '1')\n",
        encoding="utf-8")
    executable = Path(sys.executable).resolve()
    check = {"id": "scoped", "label": "scoped synthetic check",
             "executable": str(executable),
             "sha256": "sha256:" + hashlib.sha256(executable.read_bytes()).hexdigest(),
             "arguments": [str(runner)], "version": "test-v1", "package_directory": "",
             "script_name": "", "script_sha256": "", "criterion_ids": ["criterion-one"],
             "dependency_paths": ["check.py", "src.py"]}
    artifacts = [{"criterion_id": "criterion-two", "path": "src.py",
                  "kind": "exists", "expected": ""}]
    first = run_gate(tmp_path, checks=[check], artifacts=artifacts,
                     criteria=("criterion-one", "criterion-two"))
    assert first.returncode == 0, first.stderr
    unrelated.write_text("other = 2\n", encoding="utf-8")
    same_scope = run_gate(tmp_path, checks=[check], artifacts=artifacts,
                          criteria=("criterion-one", "criterion-two"),
                          snapshot_digest="sha256:" + "b" * 64)
    assert same_scope.returncode == 0, same_scope.stderr
    assert "ATI reused: scoped" in json.loads(same_scope.stdout)["evidence"][0]["summary"]
    assert counter.read_text(encoding="utf-8") == "1"

    source.write_text("value = 2\n", encoding="utf-8")
    affected_scope = run_gate(tmp_path, checks=[check], artifacts=artifacts,
                              criteria=("criterion-one", "criterion-two"),
                              snapshot_digest="sha256:" + "c" * 64)
    assert affected_scope.returncode == 0, affected_scope.stderr
    summary = json.loads(affected_scope.stdout)["evidence"][0]["summary"]
    assert "ATI executed: scoped" in summary
    assert "ATI invalidated: scoped" in summary
    assert counter.read_text(encoding="utf-8") == "2"


def test_objective_gate_persists_ati_in_workspace_database_outside_snapshot(tmp_path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    control = tmp_path / ".agentflow"
    control.mkdir()
    database = control / "state.sqlite3"
    database.touch()
    source = snapshot / "src.py"
    test = snapshot / "test_src.py"
    source.write_text("value = 1\n", encoding="utf-8")
    test.write_text("assert True\n", encoding="utf-8")
    counter = tmp_path / "counter.txt"
    runner = snapshot / "check.py"
    runner.write_text(
        "from pathlib import Path\n"
        f"counter = Path({str(counter)!r})\n"
        "counter.write_text(str(int(counter.read_text()) + 1) if counter.exists() else '1')\n",
        encoding="utf-8")
    executable = Path(sys.executable).resolve()
    check = {"id": "persistent", "label": "persistent synthetic check",
             "executable": str(executable),
             "sha256": "sha256:" + hashlib.sha256(executable.read_bytes()).hexdigest(),
             "arguments": [str(runner)], "version": "test-v1", "package_directory": "",
             "script_name": "", "script_sha256": "", "criterion_ids": ["criterion-one"],
             "dependency_paths": ["src.py", "test_src.py"]}
    kwargs = {"checks": [check], "artifacts": [], "ati_db": database}
    first = run_gate(snapshot, **kwargs)
    assert first.returncode == 0, first.stderr
    assert "ATI executed: persistent" in json.loads(first.stdout)["evidence"][0]["summary"]
    second = run_gate(snapshot, **kwargs)
    assert second.returncode == 0, second.stderr
    assert "ATI reused: persistent" in json.loads(second.stdout)["evidence"][0]["summary"]
    assert counter.read_text(encoding="utf-8") == "1"

    source.write_text("value = 2\n", encoding="utf-8")
    changed = run_gate(snapshot, **kwargs)
    assert changed.returncode == 0, changed.stderr
    summary = json.loads(changed.stdout)["evidence"][0]["summary"]
    assert "ATI executed: persistent" in summary
    assert "ATI invalidated: persistent" in summary
    assert counter.read_text(encoding="utf-8") == "2"




def test_idle_timeout_records_uncertain_effects_and_stops_process(tmp_path):
    check = {"path": Path(sys.executable), "arguments": ("-c", "import time; time.sleep(5)"),
             "timeout_seconds": 10, "idle_timeout_seconds": 1}
    started = time.monotonic()
    code, diagnostic = _run_check(check, tmp_path)
    assert time.monotonic() - started < 4
    assert code is not None
    assert diagnostic["kind"] == "check_timeout"
    assert diagnostic["timeout_kind"] == "no_progress_timeout"
    assert diagnostic["process_stopped"] is True
    assert diagnostic["effect_status"] == "unknown"


def unittest_check():
    executable = Path(sys.executable).resolve()
    return {"id": "python-unittest", "label": "Python unittest discovery",
            "executable": str(executable),
            "sha256": "sha256:" + hashlib.sha256(executable.read_bytes()).hexdigest(),
            "arguments": ["-m", "unittest", "discover", "-v"],
            "version": "stdlib", "package_directory": "",
            "script_name": "", "script_sha256": ""}


def criterion_check(criterion_ids):
    return {**unittest_check(), "criterion_ids": criterion_ids}


def test_gate_executes_real_unittest_and_emits_bound_structured_evidence(tmp_path):
    (tmp_path / "test_sample.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n def test_ok(self):\n  self.assertEqual(2 + 3, 5)\n",
        encoding="utf-8")
    artifacts = [{"criterion_id": "criterion-one", "path": "test_sample.py",
                  "kind": "contains", "expected": "assertEqual(2 + 3, 5)"}]
    result = run_gate(tmp_path, checks=[unittest_check()], artifacts=artifacts)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["gate_id"] == "gate-test"
    assert report["snapshot_digest"] == "sha256:" + "a" * 64
    assert report["evidence"] == [{"criterion_id": "criterion-one", "status": "declared",
                                    "summary": "objective criterion evidence (artifact: "
                                               "artifact contains passed: test_sample.py)"}]


def test_gate_failing_project_check_is_not_reported_as_success(tmp_path):
    (tmp_path / "test_sample.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n def test_no(self):\n  self.assertEqual(2, 3)\n",
        encoding="utf-8")
    result = run_gate(tmp_path, checks=[unittest_check()], artifacts=[
        {"criterion_id": "criterion-one", "path": "test_sample.py",
         "kind": "exists", "expected": ""}])
    assert result.returncode != 0
    assert result.stdout == ""
    diagnostic = next(line for line in result.stderr.splitlines()
                      if line.startswith("AGENTFLOW_GATE_DIAGNOSTIC:"))
    failure = json.loads(diagnostic.removeprefix("AGENTFLOW_GATE_DIAGNOSTIC:"))
    assert failure["kind"] == "check_failed"
    assert failure["check_id"] == "python-unittest"
    assert failure["effects"] == []


def test_unrelated_general_project_check_cannot_stand_in_for_objective_criterion(tmp_path):
    (tmp_path / "test_sample.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n def test_ok(self):\n  self.assertEqual(2, 2)\n",
        encoding="utf-8")
    result = run_gate(tmp_path, checks=[unittest_check()], artifacts=[])
    assert result.returncode == 1
    assert "objective_criterion_evidence_missing" in result.stderr
    assert result.stdout == ""


def test_functional_check_can_cover_one_or_multiple_related_criteria(tmp_path):
    (tmp_path / "test_sample.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n def test_ok(self):\n  self.assertEqual(2, 2)\n",
        encoding="utf-8")
    result = run_gate(tmp_path, checks=[criterion_check(["criterion-one", "criterion-two"])],
                      artifacts=[], criteria=("criterion-one", "criterion-two"))
    assert result.returncode == 0, result.stderr
    evidence = json.loads(result.stdout)["evidence"]
    assert [item["criterion_id"] for item in evidence] == ["criterion-one", "criterion-two"]
    assert all("python-unittest" in item["summary"] for item in evidence)


def test_combined_artifact_and_functional_evidence_is_accepted(tmp_path):
    (tmp_path / "report.json").write_text('{"ok":true}', encoding="utf-8")
    (tmp_path / "test_sample.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n",
        encoding="utf-8")
    check = criterion_check(["criterion-two"])
    result = run_gate(tmp_path, checks=[check], artifacts=[
        {"criterion_id": "criterion-one", "path": "report.json", "kind": "json", "expected": ""}],
        criteria=("criterion-one", "criterion-two"))
    assert result.returncode == 0, result.stderr


def test_functional_evidence_must_name_a_known_criterion(tmp_path):
    result = run_gate(tmp_path, checks=[criterion_check(["unrelated"])], artifacts=[])
    assert result.returncode == 64
    assert "project_check_unknown_criterion" in result.stderr


def test_artifact_only_gate_checks_output_content_without_executor_claims(tmp_path):
    (tmp_path / "report.json").write_text('{"status":"ready"}', encoding="utf-8")
    checks = [{"criterion_id": "criterion-one", "path": "report.json",
               "kind": "json", "expected": ""}]
    result = run_gate(tmp_path, checks=[], artifacts=checks)
    assert result.returncode == 0, result.stderr
    evidence = json.loads(result.stdout)["evidence"][0]
    assert evidence["status"] == "declared"
    assert "artifact json passed" in evidence["summary"]
    (tmp_path / "report.json").write_text("not-json", encoding="utf-8")
    failed = run_gate(tmp_path, checks=[], artifacts=checks)
    assert failed.returncode != 0
    assert failed.stdout == ""
    diagnostic = next(line for line in failed.stderr.splitlines()
                      if line.startswith("AGENTFLOW_GATE_DIAGNOSTIC:"))
    failure = json.loads(diagnostic.removeprefix("AGENTFLOW_GATE_DIAGNOSTIC:"))
    assert failure["effects"] == [{"criterion_id": "criterion-one", "path": "report.json",
                                    "effect_status": "missing"}]


def test_contains_casefolded_matches_utf8_without_changing_literal_contains(tmp_path):
    (tmp_path / "report.txt").write_text("Status: RÉSUMÉ ready", encoding="utf-8")
    artifacts = [{"criterion_id": "criterion-one", "path": "report.txt",
                  "kind": "contains_casefolded", "expected": "résumé READY"}]
    result = run_gate(tmp_path, checks=[], artifacts=artifacts)
    assert result.returncode == 0, result.stderr

    (tmp_path / "report.txt").write_text("Input encoding: utf-8", encoding="utf-8")
    case_contract = [{"criterion_id": "criterion-one", "path": "report.txt",
                      "kind": "contains_casefolded", "expected": "UTF-8"}]
    assert run_gate(tmp_path, checks=[], artifacts=case_contract).returncode == 0
    case_contract[0]["kind"] = "contains"
    assert run_gate(tmp_path, checks=[], artifacts=case_contract).returncode != 0

    artifacts[0]["kind"] = "contains"
    result = run_gate(tmp_path, checks=[], artifacts=artifacts)
    assert result.returncode != 0
    diagnostic = next(line for line in result.stderr.splitlines()
                      if line.startswith("AGENTFLOW_GATE_DIAGNOSTIC:"))
    assert json.loads(diagnostic.removeprefix("AGENTFLOW_GATE_DIAGNOSTIC:"))["kind"] == "artifact_check_failed"


def test_text_contains_predicates_fail_on_invalid_utf8(tmp_path):
    (tmp_path / "report.txt").write_bytes(b"status: \xff")
    for kind in ("contains", "contains_casefolded"):
        result = run_gate(tmp_path, checks=[], artifacts=[{
            "criterion_id": "criterion-one", "path": "report.txt",
            "kind": kind, "expected": "status",
        }])
        assert result.returncode != 0
        diagnostic = next(line for line in result.stderr.splitlines()
                          if line.startswith("AGENTFLOW_GATE_DIAGNOSTIC:"))
        assert json.loads(diagnostic.removeprefix("AGENTFLOW_GATE_DIAGNOSTIC:"))["kind"] == "artifact_check_failed"


def test_gate_rejects_inline_shell_or_code_arguments(tmp_path):
    check = unittest_check()
    check["arguments"] = ["-c", "print('should not run')"]
    artifacts = [{"criterion_id": "criterion-one", "path": "script-ran.txt",
                  "kind": "exists", "expected": ""}]
    result = run_gate(tmp_path, checks=[check], artifacts=artifacts)
    assert result.returncode == 64
    assert "project_check_arguments_invalid" in result.stderr


def test_npm_script_must_match_the_planned_definition_before_execution(tmp_path):
    package = {"scripts": {"test": "synthetic test action"}}
    (tmp_path / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (tmp_path / "fake_npm.py").write_text(
        "import json, pathlib, sys\n"
        "assert sys.argv[-2:] == ['run', 'test']\n"
        "scripts=json.loads(pathlib.Path('package.json').read_text())['scripts']\n"
        "assert scripts['test'] == 'synthetic test action'\n"
        "pathlib.Path('script-ran.txt').write_text('ran')\n", encoding="utf-8")
    executable = Path(sys.executable).resolve()
    script_digest = "sha256:" + hashlib.sha256(package["scripts"]["test"].encode()).hexdigest()
    check = {"id": "npm-test", "label": "npm run test", "executable": str(executable),
             "sha256": "sha256:" + hashlib.sha256(executable.read_bytes()).hexdigest(),
             "arguments": ["fake_npm.py", "--ignore-scripts", "run", "test"],
             "version": "synthetic", "package_directory": "",
             "script_name": "test", "script_sha256": script_digest}
    (tmp_path / "package.json").write_text(json.dumps(package), encoding="utf-8")
    artifacts = [{"criterion_id": "criterion-one", "path": "script-ran.txt",
                  "kind": "exists", "expected": ""}]
    result = run_gate(tmp_path, checks=[check], artifacts=artifacts)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "script-ran.txt").read_text(encoding="utf-8") == "ran"

    (tmp_path / "script-ran.txt").unlink()
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"test": "changed after planning"}}), encoding="utf-8")
    changed = run_gate(tmp_path, checks=[check], artifacts=artifacts)
    assert changed.returncode == 65
    assert not (tmp_path / "script-ran.txt").exists()
