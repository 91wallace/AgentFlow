import hashlib
import base64
import json
import subprocess
from pathlib import Path

import pytest

from agentflow.apl.initial_planning import (
    InitialPlanningError, create_context, load_plan_manifest, plan_toml_documents,
    prepare_objective_plan, validate_initial_plan,
)
from agentflow.planning import load_plan


def workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_existing.py").write_text("def test_marker():\n    assert True\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    return root


def proposed(context):
    paths = ["src", "tests"]
    return {
        "schema_version": 1,
        "title": "Add the requested behavior",
        "rationale": "The workspace is a Python project with pytest available.",
        "completion_condition": "The project pytest suite passes.",
        "tasks": [
            {"id": "implementation", "title": "Implement behavior",
             "description": "Implement the behavior and add focused tests.",
             "depends_on": [], "paths": paths,
             "acceptance_criteria": [{"id": "behavior-tests",
                                      "description": "Focused tests verify the behavior."}],
             "artifact_checks": [{"criterion_id": "behavior-tests",
                                  "path": "tests/test_requested.py", "kind": "exists", "expected": ""}]},
            {"id": "verification", "title": "Verify behavior",
             "description": "Run and review the focused project tests.",
             "depends_on": ["implementation"], "paths": ["tests"],
             "acceptance_criteria": [{"id": "suite-passes",
                                      "description": "The project test suite exits successfully."}],
             "artifact_checks": [{"criterion_id": "suite-passes",
                                  "path": "tests/test_requested.py", "kind": "exists", "expected": ""}]},
        ],
    }


class Planner:
    def __init__(self):
        self.calls = 0

    def plan_initial(self, context):
        self.calls += 1
        return validate_initial_plan(proposed(context), context)


def test_initial_plan_generates_loadable_plan_with_dependent_tasks(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Add a useful feature")
    checked = validate_initial_plan(proposed(context), context)
    plan = prepare_objective_plan(root, context.objective, "req-1", Planner())
    loaded, plan_dir, _ = plan
    assert loaded.tasks[1].depends_on == ("implementation",)
    assert loaded.tasks[0].gates[0].command_id == "verify-implementation"
    assert "pyproject.toml" in loaded.tasks[0].versioned_paths
    assert plan_dir == root / ".agentflow"
    assert (plan_dir / "spec.toml").is_file()
    assert (plan_dir / "tasks.toml").is_file()
    assert checked["title"] == loaded.specification.title


def test_rehydrated_recovery_context_is_forwarded_to_initial_planner(tmp_path):
    from dataclasses import replace
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter

    root = workspace(tmp_path)
    context = create_context(root, "Continue the authorized project plan")
    recovery = "Recovery context (authoritative AgentFlow state): durable-memory-sentinel"
    context = replace(context, recovery_prefix=recovery)
    planner = object.__new__(CodexCLIPlannerAdapter)
    planner._initial_plan_with_repair = lambda _context, prompt, *_args, **_kwargs: prompt

    prompt = planner.plan_initial(context)

    assert recovery in prompt
    assert "durable-memory-sentinel" not in json.dumps(context.to_mapping())


def test_empty_inventory_still_blocks_initial_planning(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    with pytest.raises(InitialPlanningError, match="workspace_has_no_safe_files_to_plan"):
        create_context(root, "Create a project")


def test_existing_workspace_tomls_are_preserved_for_new_objective(tmp_path):
    root = workspace(tmp_path)
    original_spec = '[spec]\n'
    original_tasks = '[tasks]\n'
    control = root / ".agentflow"
    control.mkdir()
    (control / "spec.toml").write_text(original_spec, encoding="utf-8")
    (control / "tasks.toml").write_text(original_tasks, encoding="utf-8")
    context = create_context(root, "A different objective")
    plan, directory, _ = prepare_objective_plan(root, context.objective, "req-new", Planner())
    assert plan.specification.objective == context.objective
    assert directory == control / "objective-plans" / "req-new"
    assert (control / "spec.toml").read_text(encoding="utf-8") == original_spec
    assert (control / "tasks.toml").read_text(encoding="utf-8") == original_tasks


def test_plan_generation_is_recovered_without_second_planner_call(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Recover interrupted planning")
    planner = Planner()
    first, directory, _ = prepare_objective_plan(root, context.objective, "req-recover", planner)
    manifest = load_plan_manifest(root, "req-recover")
    assert manifest["status"] == "planned"
    recovered, recovered_dir, _ = prepare_objective_plan(
        root, context.objective, "req-recover", planner)
    assert recovered.spec_digest == first.spec_digest
    assert recovered_dir == directory
    assert planner.calls == 1


def test_complete_staging_plan_is_published_after_interruption_without_replanning(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Recover staged planning")
    data = validate_initial_plan(proposed(context), context)
    spec, tasks = plan_toml_documents(data, context)
    target = root / ".agentflow"
    target.mkdir()
    stage_name = ".initial-plan-stage-" + hashlib.sha256(
        (context.objective + context.workspace_digest).encode()).hexdigest()[:12]
    stage = target / stage_name
    stage.mkdir()
    (stage / "spec.toml").write_text(spec, encoding="utf-8")
    (stage / "tasks.toml").write_text(tasks, encoding="utf-8")
    planner = Planner()
    plan, directory, _ = prepare_objective_plan(
        root, context.objective, "req-staged", planner)
    assert plan.specification.objective == context.objective
    assert directory == target
    assert planner.calls == 0


def test_planner_output_outside_detected_scope_is_rejected(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Implement local change")
    mapping = proposed(context)
    mapping["tasks"][0]["paths"] = ["outside-workspace"]
    with pytest.raises(InitialPlanningError, match="scope"):
        validate_initial_plan(mapping, context)


def test_scope_contract_accepts_only_exact_roots_and_keeps_file_paths_in_artifact_checks(tmp_path):
    from agentflow.apl.initial_planning import initial_plan_contract
    root = workspace(tmp_path)
    (root / "src").mkdir()
    context = create_context(root, "Implement a retry policy")
    contract = initial_plan_contract(context)
    assert contract["scope_rule"].startswith("tasks[].paths entries must exactly match")
    assert contract["reserved_historical_task_ids"] == []
    assert contract["artifact_checks"]["kind_values"] == [
        "exists", "nonempty", "json", "contains", "contains_casefolded"]
    assert "artifact_checks" not in contract["task_required"]
    assert "artifact_checks" in contract["task_optional"]
    mapping = proposed(context)
    mapping["tasks"][0]["paths"] = ["src"]
    mapping["tasks"][0]["artifact_checks"][0]["path"] = "src/retry_policy.py"
    assert validate_initial_plan(mapping, context)["tasks"][0]["paths"] == list(context.allowed_paths)
    mapping["tasks"][0]["paths"] = ["src/retry_policy.py"]
    with pytest.raises(InitialPlanningError, match="scope_invalid"):
        validate_initial_plan(mapping, context)


def test_initial_planning_prompt_scales_effort_and_proceeds_without_spec_phase(tmp_path, monkeypatch):
    from agentflow.apl import codex_planner
    root = workspace(tmp_path)
    context = create_context(root, "Fix the retry off-by-one bug")
    prompts = []

    def capture(_self, _context, prompt, *_args):
        prompts.append(prompt)
        return {}

    monkeypatch.setattr(codex_planner.CodexCLIPlannerAdapter,
                        "_initial_plan_with_repair", capture)
    planner = object.__new__(codex_planner.CodexCLIPlannerAdapter)
    planner.plan_initial(context)

    prompt = prompts[0]
    assert "Scale planning effort and task count to the objective" in prompt
    assert "Do not introduce a separate discovery, brainstorming, requirements, or specification phase" in prompt
    assert "resolve low-risk ambiguity using established workspace conventions and proceed directly" in prompt
    assert "Raise only material ambiguity that changes scope, safety, or an irreversible product decision" in prompt


def test_normalize_operational_ids_preserves_dependencies_and_artifact_references(tmp_path):
    from agentflow.apl.initial_planning import normalize_initial_plan_ids
    root = workspace(tmp_path)
    context = create_context(root, "Implement and verify")
    mapping = proposed(context)
    mapping["tasks"][0]["id"] = "Implement Retry Policy"
    mapping["tasks"][1]["depends_on"] = ["Implement Retry Policy"]
    mapping["tasks"][0]["acceptance_criteria"][0]["id"] = "1-behavior"
    mapping["tasks"][0]["artifact_checks"][0]["criterion_id"] = "1-behavior"
    mapping["tasks"][0]["artifact_checks"][0]["expected"] = "unexpected"
    normalized, changes = normalize_initial_plan_ids(mapping, root)
    assert normalized["tasks"][0]["id"] == "implement-behavior"
    assert normalized["tasks"][1]["depends_on"] == ["implement-behavior"]
    criterion = normalized["tasks"][0]["acceptance_criteria"][0]["id"]
    assert criterion.startswith("focused-tests-")
    assert normalized["tasks"][0]["artifact_checks"][0]["criterion_id"] == criterion
    assert normalized["tasks"][0]["artifact_checks"][0]["expected"] == ""
    assert len(changes) == 3
    validate_initial_plan(normalized, context)


def test_malformed_fields_remain_for_contract_validator_without_normalizer_crash(tmp_path):
    from agentflow.apl.initial_planning import normalize_initial_plan_ids
    root = workspace(tmp_path)
    context = create_context(root, "Keep malformed schema visible")
    mapping = proposed(context)
    mapping["tasks"][0]["id"] = "0-invalid"
    mapping["tasks"][0]["title"] = 42
    mapping["tasks"][0]["depends_on"] = [[]]
    mapping["tasks"][0]["artifact_checks"][0]["kind"] = []
    normalized, _changes = normalize_initial_plan_ids(mapping, root)
    assert normalized["tasks"][0]["id"] == "task-1"
    assert normalized["tasks"][0]["depends_on"] == [[]]
    with pytest.raises(InitialPlanningError, match="title_invalid|dependencies_invalid|artifact_kind_invalid"):
        validate_initial_plan(normalized, context)


def test_normalized_ids_avoid_ids_in_historical_accepted_plans(tmp_path):
    from agentflow.apl.initial_planning import normalize_initial_plan_ids
    root = workspace(tmp_path)
    context = create_context(root, "Historical collision")
    plan, directory, _ = prepare_objective_plan(root, context.objective, "old-plan", Planner())
    existing_id = plan.tasks[0].id
    mapping = proposed(context)
    mapping["tasks"][0]["id"] = existing_id
    normalized, changes = normalize_initial_plan_ids(mapping, root)
    assert normalized["tasks"][0]["id"] != existing_id
    assert normalized["tasks"][1]["depends_on"] == [normalized["tasks"][0]["id"]]
    assert changes[0]["from"] == existing_id


def test_removed_historical_task_ids_are_reserved_without_mutating_history(tmp_path):
    from agentflow.apl.initial_planning import normalize_initial_plan_ids
    root = workspace(tmp_path)
    old_context = create_context(root, "Previously accepted work")
    historical_data = proposed(old_context)
    historical_data["tasks"][0]["id"] = "documentation"
    historical_data["tasks"][1]["id"] = "focused-tests"
    historical_data["tasks"][1]["depends_on"] = ["documentation"]
    historical_data["tasks"].append({
        **historical_data["tasks"][1], "id": "installer",
        "depends_on": ["focused-tests"],
    })

    class HistoricalPlanner:
        def plan_initial(self, context):
            return validate_initial_plan(historical_data, context)

    prior, _, _ = prepare_objective_plan(root, old_context.objective, "historical", HistoricalPlanner())
    assert {task.id for task in prior.tasks} == {"documentation", "focused-tests", "installer"}
    context = create_context(root, "New work with previously used labels")
    candidate = proposed(context)
    candidate["tasks"][0]["id"] = "documentation"
    candidate["tasks"][1]["id"] = "focused-tests"
    candidate["tasks"][1]["depends_on"] = ["documentation"]
    normalized, _changes = normalize_initial_plan_ids(candidate, root)
    ids = {task["id"] for task in normalized["tasks"]}
    assert not ids.intersection({"documentation", "focused-tests", "installer"})
    assert normalized["tasks"][1]["depends_on"] == [normalized["tasks"][0]["id"]]
    reloaded = load_plan(root / ".agentflow")
    assert {task.id for task in reloaded.tasks} == {"documentation", "focused-tests", "installer"}


def test_initial_plan_repairs_scope_invalid_response_and_journals_safe_diagnostic(tmp_path):
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter
    root = workspace(tmp_path)
    (root / "src").mkdir()
    context = create_context(root, "Implement local behavior")
    invalid = proposed(context)
    invalid["tasks"][0]["paths"] = ["src/retry_policy.py"]
    valid = proposed(context)
    subject = object.__new__(CodexCLIPlannerAdapter)
    responses = iter([json.dumps(invalid), json.dumps(valid)])
    subject._invoke_structured = lambda _prompt, _task: next(responses)
    attempts = []
    result = subject.plan_initial(context, record_rejected=lambda *args, **kwargs: attempts.append((args, kwargs)))
    assert result["tasks"][0]["paths"] == list(context.allowed_paths)
    assert len(attempts) == 1
    assert "scope_invalid" in attempts[0][0][2]
    assert len(attempts[0][0][1]) == 64
    assert "tasks" not in json.dumps(attempts[0])


def test_initial_planner_prompt_scales_effort_and_resolves_low_risk_ambiguity(tmp_path):
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter

    root = workspace(tmp_path)
    context = create_context(root, "Make a small focused change")
    response = proposed(context)
    captured = {}
    subject = object.__new__(CodexCLIPlannerAdapter)
    def invoke(prompt, _task):
        captured["prompt"] = prompt
        return json.dumps(response)
    subject._invoke_structured = invoke
    subject.plan_initial(context)
    prompt = captured["prompt"].casefold()
    assert "scale planning effort and task count" in prompt
    assert "resolve low-risk ambiguity" in prompt
    assert "do not introduce a separate discovery" in prompt
    assert "proceed directly to implementation" in prompt
    assert "substantiate its own acceptance criterion" in prompt
    assert "do not point to a similarly named neighboring module" in prompt


def test_initial_plan_repair_stops_on_repeated_response_and_preserves_block(tmp_path):
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter
    root = workspace(tmp_path)
    context = create_context(root, "Implement local behavior")
    invalid = proposed(context)
    invalid["tasks"][0]["paths"] = ["outside"]
    subject = object.__new__(CodexCLIPlannerAdapter)
    calls = []
    subject._invoke_structured = lambda _prompt, _task: calls.append(True) or json.dumps(invalid)
    with pytest.raises(InitialPlanningError, match="repair_exhausted"):
        subject.plan_initial(context)
    assert len(calls) == 2
    subject._invoke_structured = lambda _prompt, _task: json.dumps(
        {"schema_version": 1, "decision": "BLOCK", "reason": "scope cannot satisfy objective"})
    with pytest.raises(InitialPlanningError, match="orchestrator_blocked_plan"):
        subject.plan_initial(context)


def test_initial_plan_repair_stops_when_validation_error_does_not_progress(tmp_path):
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter
    root = workspace(tmp_path)
    context = create_context(root, "Implement local behavior")
    responses = []
    for path in ("outside-one", "outside-two"):
        invalid = proposed(context)
        invalid["tasks"][0]["paths"] = [path]
        responses.append(json.dumps(invalid))
    subject = object.__new__(CodexCLIPlannerAdapter)
    subject._invoke_structured = lambda _prompt, _task: responses.pop(0)
    with pytest.raises(InitialPlanningError, match="repair_exhausted"):
        subject.plan_initial(context)
    assert len(responses) == 0  # initial response plus one changed but unproductive repair


def test_initial_plan_malformed_json_is_journaled_and_stops_without_progress(tmp_path):
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter
    root = workspace(tmp_path)
    context = create_context(root, "Recover malformed JSON")
    responses = iter(["not-json-one", "not-json-two"])
    subject = object.__new__(CodexCLIPlannerAdapter)
    subject._invoke_structured = lambda _prompt, _task: next(responses)
    rejected = []
    with pytest.raises(InitialPlanningError, match="repair_exhausted"):
        subject.plan_initial(context,
            record_rejected=lambda *args, **kwargs: rejected.append((args, kwargs)))
    assert [entry[0][2] for entry in rejected] == [
        "initial_plan_response_json_invalid", "initial_plan_response_json_invalid"]
    assert rejected[0][0][1] != rejected[1][0][1]


def test_apb_persists_plan_and_requires_confirmation_before_start(tmp_path):
    import subprocess
    from agentflow.direct_planning import run_direct_planning

    root = tmp_path / "workspace"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    started = []
    answers = iter(["Objetivo", "Limites", "Aceite", "Decisões", "n"])
    assert run_direct_planning(root, input_fn=lambda _prompt: next(answers),
                               start_fn=started.append) == 0
    saved_plan = (root / "plan.md").read_text(encoding="utf-8")
    state_path = root / ".agentflow-plan-state.json"
    assert '"completed": true' in state_path.read_text(encoding="utf-8")
    assert "Objetivo" in saved_plan
    assert started == []

    answers = iter(["c", "s"])
    assert run_direct_planning(root, input_fn=lambda _prompt: next(answers),
                               start_fn=started.append) == 0
    assert started == ["Objetivo"]
    resumed_plan = (root / "plan.md").read_text(encoding="utf-8")
    for section in ("## Objective\n\nObjetivo", "## Constraints\n\nLimites",
                    "## Acceptance\n\nAceite", "## Decisions\n\nDecisões"):
        assert section in resumed_plan


def test_apb_edit_preserves_each_existing_plan_backup(tmp_path):
    import subprocess
    from agentflow.direct_planning import run_direct_planning

    root = tmp_path / "workspace"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    original = "# Existing plan\n"
    first_backup = "# Earlier backup\n"
    (root / "plan.md").write_text(original, encoding="utf-8")
    (root / "plan.md.bak").write_text(first_backup, encoding="utf-8")
    (root / "plan.md.bak.1").write_text("# Older backup\n", encoding="utf-8")
    (root / ".agentflow-plan-state.json").write_text(json.dumps({
        "objective": "Objetivo antigo", "constraints": "Limites",
        "acceptance": "Aceite", "decisions": "Decisões", "completed": True,
    }), encoding="utf-8")
    answers = iter(["ed", "objective", "Objetivo atualizado", "n"])
    assert run_direct_planning(root, input_fn=lambda _prompt: next(answers)) == 0
    assert original == (root / "plan.md.bak.2").read_text(encoding="utf-8")
    assert first_backup == (root / "plan.md.bak").read_text(encoding="utf-8")
    assert "# Older backup" in (root / "plan.md.bak.1").read_text(encoding="utf-8")
    assert "Objetivo atualizado" in (root / "plan.md").read_text(encoding="utf-8")


def test_planner_dependency_cycle_is_rejected_before_persistence(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Implement a dependency cycle")
    mapping = proposed(context)
    mapping["tasks"][0]["depends_on"] = ["verification"]
    with pytest.raises(InitialPlanningError, match="dependency_cycle"):
        validate_initial_plan(mapping, context)


def test_project_without_framework_uses_objective_artifact_checks(tmp_path):
    root = tmp_path / "unsupported"
    root.mkdir()
    (root / "README.md").write_text("Generated output: report.json\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    context = create_context(root, "Create a report")
    assert context.strategy.checks == ()
    mapping = {
        "schema_version": 1, "title": "Create a report", "rationale": "No framework was detected.",
        "completion_condition": "The README describes the report.",
        "tasks": [{"id": "write-report", "title": "Write report", "description": "Create output.",
                   "depends_on": [], "paths": ["README.md"],
                   "acceptance_criteria": [{"id": "report-created", "description": "Report exists."}],
                   "artifact_checks": [{"criterion_id": "report-created", "path": "README.md",
                                        "kind": "contains", "expected": "report.json"}]}],
    }
    assert validate_initial_plan(mapping, context)["tasks"][0]["artifact_checks"][0]["kind"] == "contains"


def test_unknown_technology_with_safe_files_can_prepare_initial_plan(tmp_path):
    from agentflow.apl import initial_planning

    root = tmp_path / "unknown-tech"
    root.mkdir()
    (root / "README.md").write_text("Project notes\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    context = create_context(root, "Document the project")
    assert context.technologies == ()
    assert context.allowed_paths == ("README.md",)

    class SyntheticPlanner:
        def plan_initial(self, fresh_context):
            return validate_initial_plan({
                "schema_version": 1,
                "title": "Document the project",
                "rationale": "The inventory has no recognized technology markers.",
                "completion_condition": "The README describes the project.",
                "tasks": [{
                    "id": "document-project", "title": "Document project",
                    "description": "Update the existing project notes.", "depends_on": [],
                    "paths": ["README.md"],
                    "acceptance_criteria": [{"id": "notes", "description": "README contains project notes."}],
                    "artifact_checks": [{"criterion_id": "notes", "path": "README.md",
                                         "kind": "contains", "expected": "Project notes"}],
                }],
            }, fresh_context)

    plan, _directory, _ = initial_planning.prepare_objective_plan(
        root, "Document the project", "unknown-tech-plan", SyntheticPlanner())
    assert plan.specification.objective == "Document the project"
    assert context.technologies == ()


def test_planning_context_selects_canonical_references_without_indexing_ccg(tmp_path):
    from agentflow.apl.initial_planning import _planning_context

    root = workspace(tmp_path)
    (root / "docs/requirements").mkdir(parents=True)
    (root / "docs/requirements/index.md").write_text(
        "# Requirements\nAF-VER-01 acceptance predicates\n", encoding="utf-8")
    (root / "docs/requirements/verification.md").write_text(
        "# Verification\nGate requirements and acceptance criteria\n", encoding="utf-8")
    inventory = ("README.md", "pyproject.toml", "tests/test_existing.py",
                 "docs/requirements/index.md", "docs/requirements/verification.md")
    candidates, excerpts, graph = _planning_context(
        root, "Corrija o gate de validação UTF-8", inventory)
    assert "docs/requirements/index.md" in candidates
    assert "docs/requirements/verification.md" in candidates
    assert any(item["path"] == "docs/requirements/verification.md" for item in excerpts)
    assert graph is None or graph["status"] in {"fresh", "stale", "stale_or_unknown"}
    assert not (root / ".agentflow" / "codegraph" / "graph.db").exists()


def test_tests_directory_without_test_module_can_plan_future_pytest_gate(tmp_path):
    root = tmp_path / "empty-tests"
    root.mkdir()
    (root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "fixtures.json").write_text("{}", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    context = create_context(root, "Add an objective")
    assert {check.check_id for check in context.strategy.checks} == {"python-pytest"}


def test_javascript_next_scripts_are_discovered_without_running_them(tmp_path, monkeypatch):
    import sys
    from agentflow.apl import initial_planning

    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(json.dumps({
        "name": "web", "dependencies": {"next": "1", "react": "1"},
        "scripts": {"test": "touch should-not-run", "lint": "exit 0",
                    "typecheck": "exit 0", "build": "exit 0", "unknown": "exit 1"},
    }), encoding="utf-8")
    (root / "tsconfig.json").write_text("{}", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "page.test.tsx").write_text("// synthetic test file", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    monkeypatch.setattr(initial_planning, "_npm_runtime",
                        lambda _root: (Path(sys.executable), (), "npm 10.synthetic"))
    context = create_context(root, "Add a page")
    assert {"node", "react", "next", "typescript"} <= set(context.technologies)
    assert context.to_mapping()["validation"]["objective_artifacts_required"] is False
    assert {item.label for item in context.strategy.checks} == {
        "npm run test", "npm run lint", "npm run typecheck", "npm run build"}
    assert not (root / "should-not-run").exists()
    task = {"id": "page", "title": "Build page", "description": "Implement and test page.",
            "depends_on": [], "paths": ["src"],
            "acceptance_criteria": [{"id": "page-test", "description": "Page behavior passes tests."}],
            "artifact_checks": [{"criterion_id": "page-test", "path": "src/page.test.tsx",
                                 "kind": "exists", "expected": ""}]}
    mapping = {"schema_version": 1, "title": "Add a page", "rationale": "Next project",
               "completion_condition": "Configured project checks pass.", "tasks": [task]}
    generated = validate_initial_plan(mapping, context)
    spec, _ = plan_toml_documents(generated, context)
    command_args = [line for line in spec.splitlines() if line.startswith('arguments = ')]
    assert len(command_args) == 1 and "--checks-b64" in command_args[0]
    encoded = command_args[0].split('"--checks-b64", "', 1)[1].split('"', 1)[0]
    checks = json.loads(base64.urlsafe_b64decode(encoded))
    assert {"npm run test", "npm run build"} <= {item["label"] for item in checks}
    assert "touch should-not-run" not in spec

    class SyntheticPlanner:
        def plan_initial(self, fresh_context):
            return validate_initial_plan(mapping, fresh_context)

    plan, plan_directory, _ = initial_planning.prepare_objective_plan(
        root, "Add a page", "web-plan", SyntheticPlanner())
    assert plan.specification.objective == "Add a page"
    assert plan_directory == root / ".agentflow"


def test_objective_criterion_can_use_functional_evidence_without_artifact_check(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Add a useful feature")
    mapping = proposed(context)
    mapping["tasks"][0]["artifact_checks"] = []
    result = validate_initial_plan(mapping, context)
    assert result["tasks"][0]["artifact_checks"] == []


def test_new_objective_plan_toml_does_not_accept_model_commands(tmp_path):
    root = workspace(tmp_path)
    context = create_context(root, "Write a feature")
    data = validate_initial_plan(proposed(context), context)
    spec, tasks = plan_toml_documents(data, context)
    assert "agentflow.validation.objective_gate" in spec
    assert "pytest" in spec
    assert "shell" not in spec.lower()
    assert "depends_on = [\"implementation\"]" in tasks


def test_validation_checks_are_task_focused_and_inspection_skips_pytest(tmp_path):
    from agentflow.apl.initial_planning import _task_validation_checks

    root = workspace(tmp_path)
    (root / "tests" / "test_observability_v2.py").write_text("def test_event(): pass\n", encoding="utf-8")
    context = create_context(root, "Implement event checklist")
    inspect_task = {"id": "inspect-infrastructure", "title": "Inspect architecture",
                    "acceptance_criteria": [{"id": "inspect", "description": "Inspect current design."}],
                    "artifact_checks": [{"path": "docs/architecture.md"}]}
    assert _task_validation_checks(context.strategy.checks, inspect_task,
                                   context.inventory) == ()

    implementation = {"id": "event-checklist", "title": "Implement event checklist",
                      "acceptance_criteria": [{"id": "event-tests", "description": "Focused tests."}],
                      "artifact_checks": [{"path": "tests/test_observability_v2.py"}]}
    selected = _task_validation_checks(context.strategy.checks, implementation,
                                       context.inventory)
    assert len(selected) == 1
    assert selected[0].arguments == ("-m", "pytest", "-q", "tests/test_observability_v2.py")
    assert selected[0].criterion_ids == ("event-tests",)


def test_ati_uses_transitive_python_imports_for_task_test_selection(tmp_path):
    from agentflow.apl.initial_planning import _task_validation_checks

    root = workspace(tmp_path)
    (root / "src" / "a.py").parent.mkdir(parents=True, exist_ok=True)
    (root / "src" / "a.py").write_text("import b\n", encoding="utf-8")
    (root / "src" / "b.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "tests" / "test_alpha.py").write_text(
        "import a\ndef test_alpha(): assert a.b.VALUE == 1\n", encoding="utf-8")
    (root / "tests" / "test_beta.py").write_text(
        "import b\ndef test_beta(): assert b.VALUE == 1\n", encoding="utf-8")
    context = create_context(root, "Test alpha and beta behavior")
    task = {"id": "change-a", "title": "Test alpha and beta behavior", "paths": ["src/a.py"],
            "acceptance_criteria": [{"id": "alpha-result", "description": "Alpha behavior works."}],
            "artifact_checks": [{"path": "src/driver.py"}]}

    selected = _task_validation_checks(context.strategy.checks, task,
                                       context.inventory, root=root)

    assert len(selected) == 1
    assert "tests/test_alpha.py" in selected[0].arguments
    assert "tests/test_beta.py" not in selected[0].arguments
    assert selected[0].criterion_ids == ("alpha-result",)

    conservative = _task_validation_checks(context.strategy.checks, task,
                                          context.inventory)
    assert "tests/test_alpha.py" in conservative[0].arguments
    assert "tests/test_beta.py" in conservative[0].arguments


def test_plan_generation_propagates_functional_criterion_ids_without_artifacts(tmp_path):
    root = workspace(tmp_path)
    (root / "tests" / "test_status.py").write_text(
        "def test_status():\n    assert True\n", encoding="utf-8")
    context = create_context(root, "Add a useful feature")
    mapping = proposed(context)
    mapping["tasks"][0]["artifact_checks"] = []
    mapping["tasks"][0]["acceptance_criteria"] = [
        {"id": "status-tests", "description": "Focused tests verify status output."}]
    data = validate_initial_plan(mapping, context)
    spec, _tasks = plan_toml_documents(data, context)
    encoded = spec.split('"--checks-b64", "', 1)[1].split('"', 1)[0]
    checks = json.loads(base64.urlsafe_b64decode(encoded))
    assert checks
    assert checks[0]["criterion_ids"] == ["status-tests"]


def test_multiple_criteria_require_relevant_functional_checks_or_artifacts(tmp_path):
    root = workspace(tmp_path)
    (root / "tests" / "test_status.py").write_text(
        "def test_status():\n    assert True\n", encoding="utf-8")
    (root / "tests" / "test_export.py").write_text(
        "def test_export():\n    assert True\n", encoding="utf-8")
    context = create_context(root, "Add status and export behavior")
    mapping = proposed(context)
    task = mapping["tasks"][0]
    task["artifact_checks"] = []
    task["acceptance_criteria"] = [
        {"id": "status-result", "description": "Status output is correct."},
        {"id": "export-result", "description": "Export file is valid."},
    ]
    data = validate_initial_plan(mapping, context)
    spec, _tasks = plan_toml_documents(data, context)
    encoded = spec.split('"--checks-b64", "', 1)[1].split('"', 1)[0]
    checks = json.loads(base64.urlsafe_b64decode(encoded))
    assert len(checks) == 1
    assert set(checks[0]["criterion_ids"]) == {"export-result", "status-result"}


def test_new_project_plans_future_tests_for_multiple_criteria(tmp_path):
    root = workspace(tmp_path)
    (root / "tests" / "test_existing.py").unlink()
    context = create_context(root, "Add status and export behavior")
    mapping = proposed(context)
    mapping["tasks"][0]["artifact_checks"] = []
    mapping["tasks"][0]["acceptance_criteria"] = [
        {"id": "status-result", "description": "Status output is correct."},
        {"id": "export-result", "description": "Export file is valid."},
    ]
    data = validate_initial_plan(mapping, context)
    spec, _tasks = plan_toml_documents(data, context)
    encoded = spec.split('"--checks-b64", "', 1)[1].split('"', 1)[0]
    check = json.loads(base64.urlsafe_b64decode(encoded))[0]
    assert check["criterion_ids"] == ["status-result", "export-result"]
    assert "tests/test_status_result.py" in check["arguments"]
    assert "tests/test_export_result.py" in check["arguments"]
    assert "Create these planned functional tests" in _tasks
    assert "status-result" in _tasks and "tests/test_status_result.py" in _tasks
    assert "export-result" in _tasks and "tests/test_export_result.py" in _tasks


def test_documentation_only_task_does_not_invent_application_tests():
    from agentflow.apl.initial_planning import ValidationCheck, _task_validation_checks
    pytest_check = ValidationCheck("python-pytest", "pytest", "python", "sha256:" + "a" * 64,
                                   ("-m", "pytest"), "3.13", package_directory="src")
    task = {"id": "docs", "title": "Update requirements", "paths": ["docs"],
            "artifact_checks": [{"path": "docs/requirements/gateway.md"}],
            "criteria": [("requirements-current", "The gateway requirements are current.")]}
    assert _task_validation_checks((pytest_check,), task, ("tests/test_gateway.py",)) == ()
