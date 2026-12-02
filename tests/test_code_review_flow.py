from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from agentflow import cli
from agentflow.agents.contracts import AgentResult, ProcessSpec
from agentflow.apl.initial_planning import create_context
from agentflow.apl.failure_recovery import QualityResult
from agentflow.apl.code_review import ReviewAcceptanceValidator
from agentflow.apl.contracts import ExecutionOutcome, JobProposal
from agentflow.git.change_tracker import GitChangeTracker
from agentflow.state.review import ReviewStore, inspect_review
from agentflow.state.roles import RoleConfigurationStore
from test_execution_roles import fake_registry, report, workspace
from test_apl_initial_planning import proposed


def test_focused_gate_recovery_requires_approved_unpublished_missing_artifact():
    operation_id = "apl-op-example"
    fingerprint = "sha256:" + "a" * 64
    gate = {"status": "fail", "gate_id": "gate-x", "failure_diagnostic": {
        "kind": "artifact_check_failed", "effects": [{"effect_status": "missing",
            "path": "tests/test_x.py", "criterion_id": "criterion-x"}]}}
    final = {"state": "FAILED", "gate_quality": "FAIL", "fingerprint": fingerprint,
             "gate_evidence": [{"kind": "acceptance_evaluation", "gate_receipts": [gate]}]}
    session = {"cycle_id": "cycle", "job_id": "task",
        "binding": {"scope": ["tests"]}, "events": [
            {"key": "analysis-0", "payload": {"response": {"state": "APPROVED"}}},
            {"key": "snapshot-0", "payload": {"changes": [
                {"path": "tests/test_x.py", "attribution": "executor_candidate"}]}},
            {"key": "final", "payload": final}]}

    class Journal:
        def load(self, requested):
            return session if requested == operation_id else None

    class Tracker:
        def capture(self):
            return {"fingerprint": fingerprint}

    validator = ReviewAcceptanceValidator(object(), Tracker(), Journal())
    job = JobProposal("task", "implement", (), ("tests",), ("criterion-x",))
    outcome = ExecutionOutcome("succeeded", "completed", ({"kind": "git_review",
        "operation_id": operation_id, "state": "FAILED"},))
    proof = validator.reconcile_focused_gate_failure("cycle", job, outcome)
    assert proof and proof["effect_state"] == "reconciled_safe"
    session["events"].append({"key": "publication", "payload": {"state": "published"}})
    assert validator.reconcile_focused_gate_failure("cycle", job, outcome) is None


def test_focused_gate_recovery_recognizes_missing_plan_declared_pytest_module(tmp_path):
    from types import SimpleNamespace
    import hashlib

    operation_id = "apl-op-missing-test-module"
    fingerprint = "sha256:" + "b" * 64
    root = tmp_path
    evidence = root / ".agentflow" / "acceptance-evidence" / "gate" / "stderr.log"
    evidence.parent.mkdir(parents=True)
    evidence.write_text(
        "ERROR: file or directory not found: tests/test_init_plan_start.py\n"
        "\nno tests ran in 0.01s\n", encoding="utf-8")
    artifact = {"criterion_id": "start-choice", "path": "tests/test_init_plan_start.py",
                "kind": "contains_casefolded", "expected": "def test_start_choice"}
    command = SimpleNamespace(command_id="python-pytest",
                              arguments=("--artifacts-json", json.dumps([artifact])))
    planned_task = SimpleNamespace(id="task", gates=(SimpleNamespace(
        gate_id="gate-start", command_id="python-pytest"),))
    plan = SimpleNamespace(tasks=(planned_task,), specification=SimpleNamespace(
        validation_commands=(command,)))
    gate = {"status": "fail", "gate_id": "gate-start", "exit_code": 4,
        "stderr_path": str(evidence),
        "stderr_digest": "sha256:" + hashlib.sha256(evidence.read_bytes()).hexdigest(),
        "failure_diagnostic": {"kind": "check_failed", "check_id": "python-pytest"}}
    final = {"state": "FAILED", "gate_quality": "FAIL", "fingerprint": fingerprint,
             "gate_evidence": [{"kind": "acceptance_evaluation", "gate_receipts": [gate]}]}
    session = {"cycle_id": "cycle", "job_id": "task", "binding": {"scope": ["tests"]},
        "events": [{"key": "analysis-0", "payload": {"response": {"state": "APPROVED"}}},
                   {"key": "snapshot-0", "payload": {"changes": []}},
                   {"key": "final", "payload": final}]}

    class Journal:
        def load(self, requested):
            return session if requested == operation_id else None

    class Tracker:
        root = tmp_path
        def capture(self):
            return {"fingerprint": fingerprint}

    validator = ReviewAcceptanceValidator(
        SimpleNamespace(plan=plan, workspace=root), Tracker(), Journal())
    job = JobProposal("task", "implement", (), ("tests",), ("start-choice",))
    outcome = ExecutionOutcome("succeeded", "completed", ({"kind": "git_review",
        "operation_id": operation_id},))
    proof = validator.reconcile_focused_gate_failure("cycle", job, outcome)
    assert proof and proof["missing"] == [{"path": "tests/test_init_plan_start.py",
        "criterion_id": "start-choice", "gate_id": "gate-start"}]

    gate["stderr_digest"] = "sha256:" + "0" * 64
    assert validator.reconcile_focused_gate_failure("cycle", job, outcome) is None


def install_agents(monkeypatch, root, trace, *, correction="VALUE=2\n", invented=False,
                   expand=False, mutate=False, goldfish=False, goldfish_prompts=None,
                   goldfish_workspaces=None, correction_prompts=None, foreign_write=False,
                   empty_correction_edits=False):
    monkeypatch.delenv("AGENTFLOW_MANAGED_EXECUTION", raising=False)
    data = proposed(create_context(root, "Set VALUE to 2"))
    data["tasks"] = data["tasks"][:1]
    data["tasks"][0]["description"] = "Set src/example.py VALUE to 2 and retain all existing tests."
    registry = fake_registry(data, trace, foreign_write=foreign_write)
    executor = registry.resolve("gemini")
    original_prepare = executor.prepare
    def prepare(request):
        if goldfish and request.task_id == "implementation":
            spec = original_prepare(request)
            args = list(spec.arguments)
            args[1] = args[1].replace("assert True", "from src.example import VALUE; assert VALUE == 2")
            return ProcessSpec(spec.executable, tuple(args), spec.cwd, spec.stdin,
                               spec.environment, spec.adapter_name, spec.adapter_version,
                               spec.effective_sandbox, spec.effective_approval, spec.capabilities,
                               spec.adapter_api_version, spec.provider_id, spec.model_id)
        if request.task_id != "code-correction":
            return original_prepare(request)
        trace.append(("gemini", request.task_id))
        if correction_prompts is not None:
            correction_prompts.append(request.instruction)
        packet = json.loads(request.instruction.split("\n", 1)[1])
        content = packet["context"]["context"]["src/example.py"]
        answer = {"schema_version": 1, "edits": ([] if empty_correction_edits else [{"path": "src/example.py",
                  "before_sha256": content["sha256"], "content": correction}])}
        event = {"type": "message", "role": "assistant", "content": json.dumps(answer)}
        program = "import sys; sys.stdin.read(); print(" + repr(json.dumps(event)) + ")"
        return ProcessSpec(Path(sys.executable).resolve(), ("-c", program), request.workspace,
            request.instruction, (), "gemini", "1.0.0", "unknown", "unknown")
    executor.prepare = prepare

    class Reviewer:
        adapter_id = "claude-code"
        api_version = "1"
        executable = Path(sys.executable).resolve()
        def _native(self):
            return self
        def discover(self):
            return report("claude-code").availability
        def prepare(self, request):
            assert request.task_id == ("goldfish-review" if goldfish else "code-review")
            trace.append(("claude-code", request.task_id))
            if goldfish:
                if goldfish_workspaces is not None:
                    goldfish_workspaces.append(request.workspace.resolve())
                prompt, _, encoded = request.instruction.partition("\n")
                packet_text = encoded.split("\n", 1)[0]
                packet = json.loads(packet_text)
                if goldfish_prompts is not None:
                    goldfish_prompts.append(request.instruction)
                source = packet["sources"]["src/example.py"]["text"]
                if source == "VALUE=2\n":
                    answer = {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
                              "state": "APPROVED", "findings": []}
                else:
                    answer = {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
                              "state": "CHANGES_REQUIRED", "findings": [{
                        "id": "goldfish-value-mismatch", "path": "src/example.py", "line": 1,
                        "severity": "high", "evidence": source.splitlines()[0],
                        "description": "VALUE does not satisfy the requested value.",
                        "impact": "The public value is incorrect.", "suggestion": "Set VALUE to 2.",
                        "confidence": 0.99,
                        "resolution_condition": "The file contains VALUE=2 and the acceptance test passes."}]}
            else:
                packet = json.loads(request.instruction.split("\n", 1)[1])
                if "code_graph_impact" in packet:
                    trace.append(("code-graph-impact", packet["code_graph_impact"].get("api_version")))
                source = packet["context"]["src/example.py"]["text"]
                if expand and "tests/test_existing.py" not in packet["context"]:
                    answer = {"schema_version": 1, "state": "INCOMPLETE", "findings": [], "context_requests": ["tests/test_existing.py"]}
                elif source == "VALUE=2\n":
                    answer = {"schema_version": 1, "state": "APPROVED", "findings": [], "context_requests": []}
                else:
                    answer = {"schema_version": 1, "state": "CORRECTIONS_REQUIRED", "context_requests": [], "findings": [{
                        "id": "model-id", "path": "src/example.py", "line": 1, "end_line": 1,
                        "severity": "high", "evidence": "INVENTED" if invented else "VALUE",
                        "description": "VALUE differs from the explicitly required value 2.",
                        "impact": "Consumers receive an incorrect value.", "suggestion": "Set VALUE to 2.",
                        "confidence": 0.99, "resolution": "open"}]}
            event = {"type": "result", "result": json.dumps(answer)}
            program = "import sys; sys.stdin.read(); "
            if mutate:
                program += "from pathlib import Path; Path(" + repr(str(root / "notes/user-note.txt")) + ").write_text('external edit'); "
            if goldfish:
                init_event = {"type": "system", "subtype": "init", "session_id": f"goldfish-{len(trace)}"}
                program += "print(" + repr(json.dumps(init_event)) + "); "
            program += "print(" + repr(json.dumps(event)) + ")"
            return ProcessSpec(self.executable, ("-c", program), request.workspace,
                               request.instruction, (), self.adapter_id, "1.0.0", "unknown", "unknown")
        def interpret(self, result):
            return AgentResult(result.status, "review response")
    registry.register(report("claude-code").descriptor, Reviewer())
    monkeypatch.setattr("agentflow.agents.factory.create_registry", lambda: registry)
    return ["start", "Set VALUE to 2", "--path", str(root), "--orchestrator-agent", "antigravity",
            "--executor-agent", "gemini", "--reviewer-agent", "claude-code", "--operation-id", "review-demo"]


def session(root):
    path = root / ".agentflow/state.sqlite3"
    with ReviewStore(path) as store:
        operation = store.db.execute("SELECT operation_id FROM review_sessions").fetchone()[0]
        return operation, store.load(operation)


def test_real_runtime_end_to_end_review_correct_gates_re_review_and_orchestrator(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    (root / "notes").mkdir()
    (root / "notes/user-note.txt").write_text("pre-existing user note")
    trace = []
    args = install_agents(monkeypatch, root, trace)
    assert cli.main(args) == 0, capsys.readouterr()
    assert (root / "src/example.py").read_text() == "VALUE=2\n"
    assert (root / "notes/user-note.txt").read_text() == "pre-existing user note"
    assert trace.count(("claude-code", "code-review")) == 2
    assert trace.count(("gemini", "code-correction")) == 1
    assert trace.index(("gemini", "code-correction")) < trace.index(("antigravity", "result-decision"))
    operation, review = session(root)
    final = review["events"][-1]
    assert final["state"] == "APPROVED"
    assert final["payload"]["usage"]["calls"] == 3
    assert len([event for event in review["events"] if event["key"].startswith("gates-") and event["state"] == QualityResult.PASS.value]) == 2
    first_gates = next(event for event in review["events"] if event["key"] == "gates-0")
    assert first_gates["payload"]["effect_verification"]["status"] == "confirmed"
    assert first_gates["payload"]["effect_verification"]["execution_status"] == "succeeded"
    assert first_gates["payload"]["effect_verification"]["evidence_digest"].startswith("sha256:")
    first_review = next(event for event in review["events"] if event["key"] == "analysis-0")
    assert first_review["payload"]["context"]["effect_verification"] == first_gates["payload"]["effect_verification"]
    isolation = [event["payload"] for event in review["events"]
                 if event["key"].startswith("session-evidence-")]
    assert isolation and all(item["status"] == "unverified" for item in isolation)
    assert all("session_id" not in item for item in isolation)
    assert next(event for event in review["events"] if event["key"] == "resolution")["payload"]["resolved_findings"]
    initial_count = len(trace)
    assert cli.main(args) == 0
    assert len(trace) == initial_count
    assert cli.main(["review-status", "--path", str(root), "--operation-id", operation]) == 0
    assert inspect_review(root / ".agentflow/state.sqlite3", operation)["pending_or_unknown"] is False
    assert review["binding"]["roles"]["reviewer"]["agent_id"] == "claude-code"
    baseline = review["baseline"]
    assert baseline["head"] and baseline["head_ref"]
    assert baseline["root_identity"] and baseline["index_sha256"]
    assert baseline["dirty"] == ["notes/user-note.txt"]
    assert review["run_id"] and review["cycle_id"] and review["job_id"] == "implementation"
    assert review["attempt_id"]
    executor_event = next(event for event in review["events"] if event["key"] == "executor_result")
    receipt = next(item for item in executor_event["payload"]["evidence"]
                   if item.get("kind") in {"agent_process_receipt", "codex_process_receipt"})
    assert receipt["operation_id"] == operation
    snapshot_event = next(event for event in review["events"] if event["key"] == "snapshot-0")
    source_change = next(item for item in snapshot_event["payload"]["changes"]
                         if item["path"] == "src/example.py")
    assert source_change["attribution"] == "executor_candidate"
    assert source_change["before"] is None  # new file in this test's committed baseline
    assert source_change["after"]["sha256"]
    assert snapshot_event["payload"]["snapshot"]["head"] == baseline["head"]
    assert snapshot_event["payload"]["snapshot"]["index_sha256"] == baseline["index_sha256"]
    with sqlite3.connect(root / ".agentflow/state.sqlite3") as db:
        task = db.execute(
            "SELECT t.run_id,t.job_id,t.operation_id FROM apl_authorized_run_tasks t WHERE t.operation_id=?",
            (operation,)).fetchone()
    assert task == (review["run_id"], review["job_id"], operation)


def test_goldfish_finding_flows_through_apl_correction_gates_and_focused_review(
        tmp_path, monkeypatch, capsys):
    from agentflow.global_config import GlobalConfig, RoleModelConfig

    root = workspace(tmp_path)
    notes = root / "notes"
    notes.mkdir()
    staged = notes / "staged.txt"
    staged.write_text("staged original\n")
    subprocess.run(["git", "add", str(staged.relative_to(root))], cwd=root, check=True)
    mixed = notes / "mixed.txt"
    mixed.write_text("staged base\n")
    subprocess.run(["git", "add", str(mixed.relative_to(root))], cwd=root, check=True)
    mixed.write_text("unstaged user edit\n")
    untracked = notes / "untracked.txt"
    untracked.write_text("untracked user data\n")
    status_before = subprocess.run(["git", "status", "--porcelain"], cwd=root,
                                   capture_output=True, text=True, check=True).stdout

    trace, goldfish_prompts, goldfish_workspaces, correction_prompts = [], [], [], []
    args = install_agents(monkeypatch, root, trace, goldfish=True,
                          goldfish_prompts=goldfish_prompts,
                          goldfish_workspaces=goldfish_workspaces,
                          correction_prompts=correction_prompts)
    config = GlobalConfig(worker_default=RoleModelConfig(agent="gemini"),
                          adversarial_enabled=True, adversarial_independent=True,
                          adversarial=RoleModelConfig(agent="claude-code"))
    monkeypatch.setattr("agentflow.global_config.load_global_config", lambda: config)

    assert cli.main(args) == 0, capsys.readouterr()
    assert (root / "src/example.py").read_text() == "VALUE=2\n"
    assert staged.read_text() == "staged original\n"
    assert mixed.read_text() == "unstaged user edit\n"
    assert untracked.read_text() == "untracked user data\n"
    status_after = subprocess.run(["git", "status", "--porcelain"], cwd=root,
                                  capture_output=True, text=True, check=True).stdout
    user_paths = {"notes/staged.txt", "notes/mixed.txt", "notes/untracked.txt"}
    before_user_status = {line[3:]: line[:2] for line in status_before.splitlines()
                          if line[3:] in user_paths}
    after_user_status = {line[3:]: line[:2] for line in status_after.splitlines()
                         if line[3:] in user_paths}
    assert after_user_status == before_user_status == {
        "notes/staged.txt": "A ", "notes/mixed.txt": "AM", "notes/untracked.txt": "??"}

    assert trace.count(("claude-code", "goldfish-review")) == 2
    assert trace.count(("gemini", "code-correction")) == 1
    assert len(correction_prompts) == 1
    assert "satisfy its resolution_condition" in correction_prompts[0]
    assert "context.context[path]" in correction_prompts[0]
    assert "copy that exact sha256 into before_sha256" in correction_prompts[0]
    assert "an empty edits array is an explicit inability to correct" in correction_prompts[0]
    correction_packet = json.loads(correction_prompts[0].split("\n", 1)[1])
    assert set(correction_packet["context"]["context"]) == {"src/example.py"}
    nested_context = correction_packet["context"]["context"]["src/example.py"]
    assert nested_context["sha256"] == "sha256:" + hashlib.sha256(
        nested_context["text"].encode("utf-8")).hexdigest()
    assert [item["path"] for item in correction_packet["context"]["changes"]] == ["src/example.py"]
    assert set(correction_packet["context"]["changes"][0]) == {"path", "diff", "attribution"}
    assert len(goldfish_workspaces) == 2
    assert len(set(goldfish_workspaces)) == 2
    assert all(path != root.resolve() and not path.exists()
               for path in goldfish_workspaces)
    assert all(str(root.resolve()) not in prompt for prompt in goldfish_prompts)
    assert "findings from the prior independent Goldfish review" not in goldfish_prompts[0]
    assert "goldfish-value-mismatch" in goldfish_prompts[1]
    assert all("executor conclusion" not in prompt.casefold() for prompt in goldfish_prompts)

    operation, review = session(root)
    assert review["events"][-1]["state"] == "APPROVED"
    assert review["events"][-1]["payload"]["usage"]["calls"] == 3
    assert [event["state"] for event in review["events"] if event["key"].startswith("gates-")] == [
        QualityResult.FAIL.value, QualityResult.PASS.value]
    analyses = [event for event in review["events"] if event["key"].startswith("analysis-")]
    assert len(analyses) == 2
    first_report = analyses[0]["payload"]["goldfish_report"]
    finding = first_report["findings"][0]
    assert finding["id"] == "goldfish-value-mismatch"
    adapted = analyses[0]["payload"]["response"]["findings"][0]
    assert adapted["reported_id"] == finding["id"]
    assert adapted["severity"] == finding["severity"]
    assert adapted["confidence"] == finding["confidence"]
    assert adapted["evidence"] == finding["evidence"]
    assert adapted["resolution_condition"] == finding["resolution_condition"]
    assert any(event["key"].startswith("triage-") for event in review["events"])
    assert any(event["key"].startswith("correction-") for event in review["events"])
    assert next(event for event in review["events"] if event["key"] == "resolution")["payload"]["resolved_findings"]
    assert inspect_review(root / ".agentflow/state.sqlite3", operation)["pending_or_unknown"] is False
    call_count = len(trace)
    assert cli.main(args) == 0
    assert len(trace) == call_count
    _, recovered = session(root)
    assert len([event for event in recovered["events"] if event["key"].startswith("analysis-")]) == 2


def test_goldfish_empty_correction_edits_fail_closed(tmp_path, monkeypatch, capsys):
    from agentflow.global_config import GlobalConfig, RoleModelConfig

    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace, goldfish=True,
                          empty_correction_edits=True)
    config = GlobalConfig(worker_default=RoleModelConfig(agent="gemini"),
                          adversarial_enabled=True, adversarial_independent=True,
                          adversarial=RoleModelConfig(agent="claude-code"))
    monkeypatch.setattr("agentflow.global_config.load_global_config", lambda: config)

    assert cli.main(args) != 0
    assert (root / "src/example.py").read_text() == "VALUE=1\n"
    assert trace.count(("gemini", "code-correction")) == 1


def test_goldfish_recurring_finding_stops_after_one_correction_and_keeps_residual_risk(
        tmp_path, monkeypatch, capsys):
    from agentflow.global_config import GlobalConfig, RoleModelConfig

    root = workspace(tmp_path)
    trace, goldfish_prompts = [], []
    args = install_agents(monkeypatch, root, trace, correction="VALUE=3\n", goldfish=True,
                          goldfish_prompts=goldfish_prompts)
    config = GlobalConfig(worker_default=RoleModelConfig(agent="gemini"),
                          adversarial_enabled=True, adversarial_independent=True,
                          adversarial=RoleModelConfig(agent="claude-code"))
    monkeypatch.setattr("agentflow.global_config.load_global_config", lambda: config)

    assert cli.main(args) == 2, capsys.readouterr()
    assert (root / "src/example.py").read_text() == "VALUE=3\n"
    assert trace.count(("gemini", "code-correction")) == 1
    assert trace.count(("claude-code", "goldfish-review")) == 2
    _, review = session(root)
    residual = next(event["payload"] for event in review["events"]
                    if event["key"].startswith("residual-risk-"))
    assert residual["reason"] == "review_recurring_findings_limit"
    assert residual["attempted_corrections"] == 1
    assert residual["pending_findings"][0]["resolution_condition"].startswith("The file contains VALUE=2")
    assert review["events"][-1]["state"] == "BLOCKED"


def test_git_aware_review_receives_optional_ccg_impact_context(tmp_path, monkeypatch, capsys):
    from agentflow.ccg_integration import CodeGraphService

    root = workspace(tmp_path)
    trace = []
    CodeGraphService(root).index()
    args = install_agents(monkeypatch, root, trace)
    assert cli.main(args) == 0, capsys.readouterr()
    assert ("code-graph-impact", "1.0") in trace


@pytest.mark.parametrize("options", [
    ["--review-max-corrections", "0"], ["--review-max-calls", "1"],
    ["--review-max-payload-bytes", "1024"]])
def test_limits_block_without_looping_and_send_pending_to_orchestrator(tmp_path, monkeypatch, capsys, options):
    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace)
    assert cli.main(args + options) == 2
    assert (root / "src/example.py").read_text() == "VALUE=1\n"
    assert trace.count(("gemini", "code-correction")) == 0
    assert ("antigravity", "result-decision") in trace
    _, review = session(root)
    assert review["events"][-1]["state"] == "BLOCKED"
    assert "limit" in review["events"][-1]["payload"]["reason"]
    with RoleConfigurationStore(root / ".agentflow/state.sqlite3") as store:
        envelope = json.loads(store.db.execute("SELECT input_json FROM role_calls WHERE kind='result_decision'").fetchone()[0])
        receipt = next(item for item in envelope["outcome"]["evidence"] if item["kind"] == "git_review")
        assert receipt["state"] == "BLOCKED"
        assert "limit" in receipt["reason"]


def test_invented_evidence_never_triggers_correction(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace, invented=True)
    assert cli.main(args) == 2
    assert not any(task == "code-correction" for _, task in trace)
    assert (root / "src/example.py").read_text() == "VALUE=1\n"
    _, review = session(root)
    assert "evidence_not_in_snapshot" in review["events"][-1]["payload"]["reason"]


@pytest.mark.parametrize("correction", ["VALUE=1\n", "VALUE=3\n"])
def test_no_progress_stops_corrections(tmp_path, monkeypatch, capsys, correction):
    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace, correction=correction)
    assert cli.main(args) == 2
    assert trace.count(("gemini", "code-correction")) == 1
    _, review = session(root)
    reason = review["events"][-1]["payload"]["reason"]
    assert "progress" in reason or "recurring" in reason


def test_context_expansion_is_bounded_and_recovers_supported_context(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace, expand=True)
    assert cli.main(args) == 0, capsys.readouterr()
    assert trace.count(("claude-code", "code-review")) == 3


def test_external_writer_invalidates_review_without_overwriting_user_content(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    (root / "notes").mkdir()
    (root / "notes/user-note.txt").write_text("original user note")
    trace = []
    args = install_agents(monkeypatch, root, trace, mutate=True)
    assert cli.main(args) == 2
    assert trace.count(("gemini", "code-correction")) == 0
    assert (root / "notes/user-note.txt").read_text() == "external edit"
    _, review = session(root)
    assert "changed_during_analysis" in review["events"][-1]["payload"]["reason"]


@pytest.mark.parametrize("goldfish", [False, True])
def test_interruption_after_publication_never_reexecutes_or_republishes(
        tmp_path, monkeypatch, capsys, goldfish):
    from agentflow.global_config import GlobalConfig, RoleModelConfig
    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace, goldfish=goldfish)
    if goldfish:
        config = GlobalConfig(worker_default=RoleModelConfig(agent="gemini"),
                              adversarial_enabled=True, adversarial_independent=True,
                              adversarial=RoleModelConfig(agent="claude-code"))
        monkeypatch.setattr("agentflow.global_config.load_global_config", lambda: config)
    original = GitChangeTracker.publish
    def interrupted(self, *values):
        original(self, *values)
        raise KeyboardInterrupt()
    monkeypatch.setattr(GitChangeTracker, "publish", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cli.main(args)
    assert (root / "src/example.py").read_text() == "VALUE=2\n"
    operation, review = session(root)
    count = len(trace)
    monkeypatch.setattr(GitChangeTracker, "publish", original)
    assert cli.main(["apl", "run-resume", "--path", str(root), "--run-id", review["run_id"]]) == 2
    assert len(trace) == count
    status = inspect_review(root / ".agentflow/state.sqlite3", operation)
    assert status["pending_or_unknown"] is True
    assert (root / "src/example.py").read_text() == "VALUE=2\n"
    if goldfish:
        durable = next(event for event in review["events"] if event["key"] == "analysis-0")
        assert durable["payload"]["goldfish_report"]["findings"][0]["id"] == "goldfish-value-mismatch"


def test_v9_migration_rolls_back_and_keeps_history(tmp_path, monkeypatch):
    import agentflow.state.sqlite as state_module
    from agentflow.state.contracts import IntegrityError
    path = tmp_path / "state.sqlite3"
    with RoleConfigurationStore(path) as store:
        store.request("pending-request", {"objective": "preserve"})
    monkeypatch.setattr(state_module, "REVIEW_SCHEMA", state_module.REVIEW_SCHEMA + ("INVALID SQL",))
    with pytest.raises(IntegrityError, match="v9"):
        ReviewStore(path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 8
        assert db.execute("SELECT request_id FROM role_requests").fetchone()[0] == "pending-request"
        assert db.execute("SELECT name FROM sqlite_master WHERE name='review_sessions'").fetchone() is None
    assert list(tmp_path.glob("state.sqlite3.*.bak"))


def test_approved_cache_is_invalidated_by_content_or_engine_identity(tmp_path, monkeypatch, capsys):
    from agentflow.apl.code_review import ReviewAcceptanceValidator, _outcome
    from agentflow.git.provider import GitLocalProvider
    from agentflow.state.review import ReviewJournal
    from agentflow.apl.contracts import JobProposal
    root = workspace(tmp_path)
    args = install_agents(monkeypatch, root, [])
    assert cli.main(args) == 0, capsys.readouterr()
    _, review = session(root)
    final = review["events"][-1]["payload"]
    outcome = _outcome(final["outcome"])
    job = JobProposal(review["job_id"], "work")
    with GitLocalProvider() as provider:
        tracker = GitChangeTracker(provider, root)
        journal = ReviewJournal(root / ".agentflow/state.sqlite3")
        validator = ReviewAcceptanceValidator(None, tracker, journal, implementation=review["binding"]["implementation"])
        assert validator.evaluate(review["cycle_id"], job, outcome).quality is QualityResult.PASS
        changed_contract = ReviewAcceptanceValidator(None, tracker, journal, implementation="different-contract")
        assert changed_contract.evaluate(review["cycle_id"], job, outcome).quality is QualityResult.INCONCLUSIVE
        (root / "src/example.py").write_text("VALUE=999\n")
        assert validator.evaluate(review["cycle_id"], job, outcome).quality is QualityResult.INCONCLUSIVE


def test_existing_v8_request_keeps_immutable_policy_and_does_not_enable_review_silently(tmp_path, monkeypatch, capsys):
    import hashlib
    from agentflow.init import initialize
    from test_execution_roles import configuration
    from test_apl_initial_planning import workspace as uncommitted_workspace
    root = uncommitted_workspace(tmp_path)
    initialize(root)
    objective = "Legacy behavior"
    operation = "legacy-v8-request"
    request_id = hashlib.sha256((str(root.resolve()) + "\0" + operation).encode()).hexdigest()[:32]
    data = {"workspace": str(root.resolve()), "objective": objective, "ready_plan": None, "master_plan": None,
        "limits": {"max_seconds": 3600, "max_estimated_cost": 0.10, "max_attempts_per_job": 3,
                   "task_timeout": 1800, "planner_timeout": 240, "planner_max_plan_reads": 8, "idle_seconds": 300}}
    with RoleConfigurationStore(root / ".agentflow/state.sqlite3") as store:
        store.request(request_id, data)
        store.configure(request_id, configuration())
    trace = []
    plan = proposed(create_context(root, objective))
    monkeypatch.setattr("agentflow.agents.factory.create_registry", lambda: fake_registry(plan, trace))
    assert cli.main(["start", objective, "--path", str(root), "--operation-id", operation]) == 0, capsys.readouterr()
    assert not any(task in {"code-review", "code-correction"} for _, task in trace)
    with RoleConfigurationStore(root / ".agentflow/state.sqlite3") as store:
        assert store.db.execute("PRAGMA user_version").fetchone()[0] == 10
        assert store.input_data(request_id) == data


def test_dirty_user_file_in_scope_is_preserved_while_isolated_changes_publish(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    target = root / "tests/test_existing.py"
    target.write_text("# user change\ndef test_marker():\n    assert True\n")
    before = target.read_bytes()
    trace = []
    args = install_agents(monkeypatch, root, trace)
    assert cli.main(args) == 0, capsys.readouterr()
    assert any(agent == "gemini" for agent, _ in trace)
    assert target.read_bytes() == before
    _, review = session(root)
    assert review["events"][-1]["state"] == "APPROVED"
    publication = next(event["payload"] for event in review["events"]
                       if event["key"] == "publication")
    assert publication["state"] == "published"
    assert "tests/test_existing.py" not in publication["paths"]


def test_ignored_user_source_in_scope_blocks_before_executor(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    (root / ".gitignore").write_text("src/private.py\n")
    (root / "src").mkdir()
    target = root / "src/private.py"
    target.write_text("# existing ignored user source\n")
    before = target.read_bytes()
    trace = []
    args = install_agents(monkeypatch, root, trace)
    assert cli.main(args) == 2
    assert not any(agent == "gemini" for agent, _ in trace)
    assert target.read_bytes() == before
    _, review = session(root)
    assert "ignored_source" in review["events"][-1]["payload"]["reason"]


def test_in_scope_executor_candidate_does_not_hide_out_of_scope_ambiguous_files(tmp_path):
    from agentflow.git.provider import GitLocalProvider

    root = workspace(tmp_path)
    target = root / "src/example.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("VALUE=0\n")
    subprocess.run(["git", "add", "src/example.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "tracked attribution baseline"], cwd=root, check=True)
    tracker_context = GitLocalProvider()
    with tracker_context as provider:
        tracker = GitChangeTracker(provider, root)
        baseline = tracker.capture()
        assert baseline["dirty"] == []
        target.write_text("VALUE=2\n")
        foreign = root / "%SystemDrive%/ProgramData/Microsoft/Windows/Caches"
        foreign.mkdir(parents=True)
        (foreign / "cache.db").write_bytes(b"opaque external cache")
        after = tracker.capture()
        changes = tracker.changes(baseline, after, ("src",))

    source = next(item for item in changes if item["path"] == "src/example.py")
    external = next(item for item in changes if item["path"].endswith("Caches/cache.db"))
    assert source["attribution"] == "executor_candidate"
    assert source["before"]["sha256"] != source["after"]["sha256"]
    assert external["attribution"] == "ambiguous"
    assert external["before"] is None
    assert after["head"] == baseline["head"]
    assert after["index_sha256"] == baseline["index_sha256"]


def test_out_of_scope_external_file_keeps_real_executor_review_blocked(tmp_path, monkeypatch, capsys):
    root = workspace(tmp_path)
    trace = []
    args = install_agents(monkeypatch, root, trace, foreign_write=True)
    assert cli.main(args) == 2
    _, review = session(root)
    snapshot = next(event["payload"] for event in review["events"]
                   if event["key"] == "snapshot-0")
    source = next(item for item in snapshot["changes"] if item["path"] == "src/example.py")
    foreign = next(item for item in snapshot["changes"]
                   if item["path"].endswith("Caches/cache.db"))
    assert source["attribution"] == "executor_candidate"
    assert foreign["attribution"] == "ambiguous"
    assert review["events"][-1]["state"] == "BLOCKED"
    assert review["events"][-1]["payload"]["reason"].endswith("review_ambiguous_authorship")
    assert not any(agent == "claude-code" for agent, task in trace if task in {"code-review", "goldfish-review"})
