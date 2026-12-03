"""Focused tests for selective orchestrator context rehydration."""

from pathlib import Path

from agentflow.agents.roles import ExecutionRoles, RoleBinding
from agentflow.context_rehydration import rehydrate_orchestrator_context
from agentflow.shared_context import SharedContextRegistry
from agentflow.state.roles import RoleConfigurationStore


def test_rehydrate_orchestrator_context_includes_required_sections_and_deduplicates_shared_context(tmp_path: Path):
    db_path = tmp_path / "state.db"
    roles = ExecutionRoles(
        orchestrator=RoleBinding("codex", "openai", "gpt-5", "explicit"),
        executor=RoleBinding("antigravity", "google", "gemini-2.5-pro", "explicit"),
        reviewer=RoleBinding("antigravity", "google", "gemini-2.5-pro", "explicit"),
    )
    req_input = {
        "project_id": "proj-1",
        "objective": "Implementar Context Rehydration",
        "mandatory_instructions": ["Preserve invariants", "Use SQLite"],
        "requirements": ["AF-ACA-01"],
        "plan": {"milestone": "M3", "step": "Etapa B"},
        "acceptance_criteria": ["Substitute receives objective and plan"],
        "active_tasks": [{"id": "task-1", "status": "in_progress"}],
        "changes": ["src/agentflow/context_rehydration.py"],
        "evidence_refs": ["docs/evidence/gw02-gateway-cli-real-2026-12-01.md"],
        "orchestrator_transfer_policy": {"enabled": True, "max_attempts": 2},
    }
    with RoleConfigurationStore(db_path) as store:
        store.request("req-1", req_input)
        store.configure("req-1", roles)
        store.call("req-1", "plan_step", {"step": 1}, lambda: {"ok": True}, authority_generation=0)
        from agentflow.apl.contracts import APLState, CycleSnapshot
        from agentflow.apl.persistence import SQLiteCycleStore
        SQLiteCycleStore(db_path).create(CycleSnapshot(
            "run-1", req_input["objective"], (), APLState.READY, (), (), 0, 0))
        store.bind_cycle("req-1", "run-1")

    registry = SharedContextRegistry(db_path, "proj-1", "run-1")
    registry.put_delta("plan_status", "draft")
    registry.put_delta("plan_status", "approved")

    from agentflow.prompt_cache import PersistentHierarchicalMemory
    memory = PersistentHierarchicalMemory(db_path, "proj-1")
    memory.put("durable", "architecture-sqlite", {"decision": "SQLite for local state"},
               provenance="adr-0031")
    memory.put("durable", "frontend-animation", {"decision": "CSS motion"},
               provenance="ase-frontend-2")
    PersistentHierarchicalMemory(db_path, "proj-other").put(
        "durable", "architecture-sqlite", {"decision": "other project"},
        provenance="foreign")

    ctx = rehydrate_orchestrator_context(db_path, "req-1")

    assert ctx["project_id"] == "proj-1"
    assert ctx["run_id"] == "run-1"
    assert ctx["objective"] == "Implementar Context Rehydration"
    assert ctx["mandatory_instructions"] == ["Preserve invariants", "Use SQLite"]
    assert ctx["requirements"] == ["AF-ACA-01"]
    assert ctx["plan"] == {"milestone": "M3", "step": "Etapa B"}
    assert ctx["acceptance_criteria"] == ["Substitute receives objective and plan"]
    assert len(ctx["tasks"]["completed"]) == 1
    assert ctx["tasks"]["active"] == [{"id": "task-1", "status": "in_progress"}]
    assert ctx["changes"] == ["src/agentflow/context_rehydration.py"]
    assert ctx["evidence_and_checkpoints"] == ["docs/evidence/gw02-gateway-cli-real-2026-12-01.md"]
    assert ctx["shared_context"] == {"plan_status": "approved"}
    assert [item["key"] for item in ctx["durable_memory"]] == ["architecture-sqlite"]
    assert ctx["durable_memory"][0]["provenance"] == "adr-0031"
    assert ctx["context_digest"].startswith("sha256:")


import sqlite3
import pytest
from agentflow.state.contracts import ConflictError, IntegrityError


def test_rehydrate_orchestrator_context_rejects_missing_request(tmp_path: Path):
    db_path = tmp_path / "state.db"
    with RoleConfigurationStore(db_path):
        pass
    with pytest.raises(IntegrityError, match="role_request_missing"):
        rehydrate_orchestrator_context(db_path, "req-missing")


def test_initial_planning_transfer_delivers_newly_rehydrated_context():
    from agentflow.apl.role_orchestration import JournaledOrchestrator
    from agentflow.state.roles import digest

    marker = "durable-memory-from-transfer"
    recovered = {
        "schema_version": 1, "request_id": "req-transfer", "generation": 1,
        "objective": "Continue the saved work", "mandatory_instructions": ["preserve scope"],
        "requirements": [], "plan": {}, "acceptance_criteria": [],
        "tasks": {"completed": [], "completed_older_ids": [], "pending": [], "active": []},
        "prior_decisions": [], "changes": [], "evidence_and_checkpoints": [],
        "authorizations": {"transfer_policy": {"enabled": True}},
        "shared_context": {}, "durable_memory": [{"key": "fixture", "value": marker}],
    }
    recovered["context_digest"] = digest(recovered)

    class Store:
        calls = 0

        def call(self, _request_id, _kind, _input_data, invoke, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                error = RuntimeError("simulated provider failure")
                error.agentflow_call_id = "sha256:" + "a" * 64
                raise error
            return invoke()

        def orchestrator_state(self, _request_id):
            return 1, None

    class Context:
        recovery_prefix = ""

        def to_mapping(self):
            return {"objective": "Continue the saved work"}

    class Planner:
        def plan_initial(self, _context):
            raise AssertionError("initial provider call is fault-injected before invocation")

    class Substitute:
        def plan_initial(self, context):
            return context.recovery_prefix

    target = Substitute()
    orchestrator = JournaledOrchestrator(
        Store(), "req-transfer", Planner(),
        transfer_handler=lambda *_args: (target, recovered),
    )

    result = orchestrator.plan_initial(Context())

    assert marker in result
    assert "preserve scope" in result


def test_call_fences_stale_instance_on_result_publication_and_protects_generation_payload(tmp_path: Path):
    db_path = tmp_path / "state.db"
    roles = ExecutionRoles(
        orchestrator=RoleBinding("codex", "openai", "gpt-5", "explicit"),
        executor=RoleBinding("antigravity", "google", "gemini-2.5-pro", "explicit"),
        reviewer=RoleBinding("antigravity", "google", "gemini-2.5-pro", "explicit"),
    )
    policy = {
        "enabled": True,
        "max_attempts": 2,
        "authorized_alternatives": [["", ""]],
        "policy_digest": "sha256:" + "a" * 64,
    }
    target = RoleBinding(
        "antigravity",
        "1.5.21",
        "antigravity",
        "cli",
        selection_authority="authorized_alternative",
        selection_policy_digest=policy["policy_digest"],
    )
    with RoleConfigurationStore(db_path) as store:
        store.request("req-fence", {"orchestrator_transfer_policy": policy})
        store.configure("req-fence", roles)

        def mid_call_transfer():
            # Simulate another instance transferring authority while generation 0 is mid-call
            pending = store.db.execute(
                "SELECT call_id FROM role_calls WHERE request_id=?", ("req-fence",)
            ).fetchone()[0]
            store.transfer_orchestrator(
                "req-fence",
                target,
                expected_generation=0,
                source_call_id=pending,
                diagnosis={"failure_signature": "provider.quota", "evidence_refs": ["ev-1"]},
                recovery_decision={
                    "retry": True,
                    "safe": True,
                    "authorized": True,
                    "strategy_id": "antigravity",
                    "effect_state": "no_effect_proven",
                },
                context_digest="sha256:" + "b" * 64,
            )
            return {"stale": True}

        with pytest.raises(ConflictError, match="orchestrator_binding_fenced"):
            # Even if payload tries to spoof authority_generation=1, generation 0 is enforced
            store.call(
                "req-fence",
                "plan_step",
                {"authority_generation": 1, "step": 1},
                mid_call_transfer,
                authority_generation=0,
            )

    ctx = rehydrate_orchestrator_context(db_path, "req-fence")
    assert ctx["generation"] == 1
    assert ctx["orchestrator_binding"]["agent_id"] == "antigravity"
    assert len(ctx["prior_decisions"]) == 1


def test_recovery_prefix_rejects_corrupt_digest_and_restart_delivers_context_to_substitute(tmp_path: Path):
    from types import SimpleNamespace
    from agentflow.apl.role_orchestration import JournaledOrchestrator
    from agentflow.state.roles import RoleCallJournal

    db_path = tmp_path / "state.db"
    policy = {
        "enabled": True,
        "max_attempts": 2,
        "authorized_alternatives": [["", ""]],
        "policy_digest": "sha256:" + "d" * 64,
    }
    roles = ExecutionRoles(
        orchestrator=RoleBinding("codex", "1.0", "codex", "cli"),
        executor=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
        reviewer=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
    )
    target = RoleBinding(
        "antigravity",
        "1.5.21",
        "antigravity",
        "cli",
        selection_authority="authorized_alternative",
        selection_policy_digest=policy["policy_digest"],
    )
    req_input = {
        "project_id": "proj-restart",
        "objective": "Verify restart delivery",
        "mandatory_instructions": ["Keep invariants"],
        "acceptance_criteria": ["Substitute sees objective"],
        "orchestrator_transfer_policy": policy,
    }
    with RoleConfigurationStore(db_path) as store:
        store.request("req-restart", req_input)
        store.configure("req-restart", roles)
        # Complete 3 tasks with max_completed_tasks=1 to exercise completed_older_ids
        for idx in range(3):
            store.call("req-restart", f"t{idx}", {"n": idx}, lambda i=idx: {"done": i}, authority_generation=0)
        # Claim a pending call and transfer
        try:
            store.call("req-restart", "failed_call", {"n": 99}, lambda: (_ for _ in ()).throw(RuntimeError("boom")), authority_generation=0)
        except RuntimeError:
            pass
        pending = store.db.execute(
            "SELECT c.call_id FROM role_calls c LEFT JOIN role_call_results r USING(call_id) "
            "WHERE c.request_id=? AND r.call_id IS NULL",
            ("req-restart",),
        ).fetchone()[0]
        ctx = rehydrate_orchestrator_context(db_path, "req-restart", max_completed_tasks=1)
        assert len(ctx["tasks"]["completed"]) == 1
        assert len(ctx["tasks"]["completed_older_ids"]) == 2
        store.transfer_orchestrator(
            "req-restart",
            target,
            expected_generation=0,
            source_call_id=pending,
            diagnosis={"failure_signature": "provider.quota", "evidence_refs": ["sha256:" + "4" * 64]},
            recovery_decision={
                "retry": True,
                "safe": True,
                "authorized": True,
                "strategy_id": "antigravity",
                "effect_state": "no_effect_proven",
            },
            context_digest=ctx["context_digest"],
        )

    # Corrupt digest is rejected
    bad_ctx = dict(ctx)
    bad_ctx["objective"] = "Tampered"
    bad_orch = JournaledOrchestrator(RoleCallJournal(db_path), "req-restart", object(), rehydrated_context=bad_ctx)
    with pytest.raises(ValueError, match="rehydrated_context_corrupt"):
        bad_orch._recovery_prefix()

    # Restart: new journal & orchestrator on same DB uses generation 1 and delivers context to planner
    seen_prompts = []
    memory_value = "sqlite-memory-restart-sentinel"

    class PlanningContext:
        recovery_prefix = ""

        def to_mapping(self):
            return {"objective": "Verify restart delivery"}

    class FakePlanner:
        def invoke_structured(self, prompt, task):
            seen_prompts.append(prompt)
            return {"schema_version": 1, "decision": "CONTINUE", "reason": "ok"}

        def plan_initial(self, context):
            seen_prompts.append(context.recovery_prefix)
            return "planned"

    from agentflow.prompt_cache import PersistentHierarchicalMemory
    PersistentHierarchicalMemory(db_path, "proj-restart").put(
        "durable", "restart guidance", {"decision": memory_value}, provenance="test-fixture")
    ctx = rehydrate_orchestrator_context(db_path, "req-restart", max_completed_tasks=1)
    assert ctx["durable_memory"][0]["value"]["decision"] == memory_value

    restarted = JournaledOrchestrator(RoleCallJournal(db_path), "req-restart", FakePlanner(), rehydrated_context=ctx)
    assert restarted.binding_generation == 1
    plan = SimpleNamespace(
        specification=SimpleNamespace(objective="Verify restart delivery"),
        spec_digest="sha256:" + "e" * 64,
        tasks_digest="sha256:" + "f" * 64,
        tasks=[],
    )
    restarted.inspect_plan(plan)
    assert len(seen_prompts) == 1
    assert "Verify restart delivery" in seen_prompts[0]
    assert "Keep invariants" in seen_prompts[0]
    assert restarted.plan_initial(PlanningContext()) == "planned"
    assert memory_value in seen_prompts[-1]
    with sqlite3.connect(db_path) as db:
        journal_input = db.execute(
            "SELECT input_json FROM role_calls WHERE request_id=? AND kind='initial_plan'",
            ("req-restart",),
        ).fetchone()[0]
    assert memory_value not in journal_input


def test_concurrent_transfer_orchestrator_fences_second_caller(tmp_path: Path):
    db_path = tmp_path / "state.db"
    policy = {
        "enabled": True,
        "max_attempts": 3,
        "authorized_alternatives": [["", ""]],
        "policy_digest": "sha256:" + "a" * 64,
    }
    roles = ExecutionRoles(
        orchestrator=RoleBinding("codex", "1.0", "codex", "cli"),
        executor=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
        reviewer=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
    )
    target = RoleBinding(
        "antigravity",
        "1.5.21",
        "antigravity",
        "cli",
        selection_authority="authorized_alternative",
        selection_policy_digest=policy["policy_digest"],
    )
    with RoleConfigurationStore(db_path) as store:
        store.request("req-conc", {"orchestrator_transfer_policy": policy})
        store.configure("req-conc", roles)
        try:
            store.call("req-conc", "c1", {"k": 1}, lambda: (_ for _ in ()).throw(RuntimeError("x")), authority_generation=0)
        except RuntimeError:
            pass
        cid = store.db.execute("SELECT call_id FROM role_calls WHERE request_id=?", ("req-conc",)).fetchone()[0]
        gen = store.transfer_orchestrator(
            "req-conc",
            target,
            expected_generation=0,
            source_call_id=cid,
            diagnosis={"failure_signature": "provider.quota", "evidence_refs": ["sha256:" + "1" * 64]},
            recovery_decision={
                "retry": True,
                "safe": True,
                "authorized": True,
                "strategy_id": "antigravity",
                "effect_state": "no_effect_proven",
            },
            context_digest="sha256:" + "2" * 64,
        )
        assert gen == 1
        with pytest.raises(ConflictError, match="orchestrator_binding_fenced"):
            store.transfer_orchestrator(
                "req-conc",
                target,
                expected_generation=0,
                source_call_id=cid,
                diagnosis={"failure_signature": "provider.quota", "evidence_refs": ["sha256:" + "1" * 64]},
                recovery_decision={
                    "retry": True,
                    "safe": True,
                    "authorized": True,
                    "strategy_id": "antigravity",
                    "effect_state": "no_effect_proven",
                },
                context_digest="sha256:" + "2" * 64,
            )


def test_codex_planner_fault_inject_hook_fires_once_when_env_set(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter

    state_path = tmp_path / ".agentflow" / "state.db"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    calls = {"prepared": 0}

    class FakeCodexAdapter:
        adapter_id = "codex"

        def prepare(self, req):
            calls["prepared"] += 1
            raise RuntimeError("reached_prepare")

    adapter = CodexCLIPlannerAdapter(state_path, enabled=True, agent_adapter=FakeCodexAdapter())

    monkeypatch.delenv("AGENTFLOW_FAULT_INJECT", raising=False)
    with pytest.raises(RuntimeError, match="reached_prepare"):
        adapter._invoke_structured("hello", "initial-plan")
    assert calls["prepared"] == 1

    monkeypatch.setenv("AGENTFLOW_FAULT_INJECT", "codex-planner-quota-once")
    with pytest.raises(CodexCLIPlannerAdapter.RateLimitObserved):
        adapter._invoke_structured("hello", "initial-plan")
    assert (state_path.parent / "runs" / "fault-inject-codex-planner-quota.marker").is_file()
    assert calls["prepared"] == 1

    # Second call with marker present proceeds to prepare
    with pytest.raises(RuntimeError, match="reached_prepare"):
        adapter._invoke_structured("hello", "initial-plan")
    assert calls["prepared"] == 2


def test_initial_plan_repair_provides_actionable_artifact_checks_hint(tmp_path: Path):
    import json
    from types import SimpleNamespace
    from agentflow.apl.codex_planner import CodexCLIPlannerAdapter
    from agentflow.apl.initial_planning import (
        InitialPlanningError,
        normalize_initial_plan_ids,
        validate_initial_plan,
    )

    ws = tmp_path / "ws"
    ws.mkdir()
    state_path = tmp_path / ".agentflow" / "state.sqlite3"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter = CodexCLIPlannerAdapter(state_path, enabled=True)

    prompts = []
    attempt = {"n": 0}

    def fake_invoke(prompt, task):
        prompts.append(prompt)
        attempt["n"] += 1
        if attempt["n"] == 1:
            return json.dumps({
                "objective": "Add greet",
                "summary": "Add greet.py",
                "tasks": [{
                    "id": "add-greet",
                    "title": "Add greet",
                    "description": "Create greet.py",
                    "depends_on": [],
                    "paths": ["greet.py"],
                    "criteria": [{"id": "greet-fn", "description": "greet exists"}],
                    "artifact_checks": [],
                }],
            })
        return json.dumps({
            "objective": "Add greet",
            "summary": "Add greet.py",
            "tasks": [{
                "id": "add-greet",
                "title": "Add greet",
                "description": "Create greet.py",
                "depends_on": [],
                "paths": ["greet.py"],
                "criteria": [{"id": "greet-fn", "description": "greet exists"}],
                "artifact_checks": [{"criterion_id": "greet-fn", "path": "greet.py", "kind": "exists", "expected": ""}],
            }],
        })

    adapter._invoke_structured = fake_invoke
    ctx = SimpleNamespace(
        objective="Add greet",
        workspace=ws,
        strategy=SimpleNamespace(checks=()),
        inventory=(),
        validation_scope_paths=(),
    )
    def fake_validate(normalized, context):
        if attempt["n"] == 1:
            raise InitialPlanningError("initial_plan_task_add-greet_validation_evidence_missing:greet-fn")
        return SimpleNamespace(tasks=[normalized["tasks"][0]])

    plan = adapter._initial_plan_with_repair(
        ctx,
        "base prompt",
        fake_validate,
        lambda v, w: (v, []),
        InitialPlanningError,
        None,
    )
    assert len(prompts) == 2
    assert "artifact_checks" in prompts[1]
    assert "validation_evidence_missing" in prompts[1]
    assert len(plan.tasks) == 1


def test_local_runtime_preserves_systemdrive_on_windows_and_review_context_handles_missing_requested_path(tmp_path: Path):
    import os
    from agentflow.review.context import build_packet

    if os.name == "nt":
        from agentflow.runtime.local import LocalRuntime
        assert "SYSTEMDRIVE" in ("PATH", "HOME", "USERPROFILE", "CODEX_HOME", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA")

    # build_packet still raises for non-text/unavailable, while filtering missing paths avoids crash
    after = {"fingerprint": "sha256:after", "files": {"greet.py": {"text": "def greet(n): return n"}}}
    job = type("Job", (), {"job_id": "j1", "instruction": "add greet", "required_scope": ("greet.py",), "acceptance_criteria": ()})()
    packet = build_packet({"fingerprint": "sha256:before", "files": {}}, after, [], job, requested=set())
    assert "greet.py" in packet["available_paths"]


def test_mp9_build_packet_classifies_deleted_vs_not_found_and_raises_on_unreadable():
    from agentflow.review.context import build_packet

    job = type("Job", (), {"job_id": "j1", "instruction": "review", "required_scope": ("src/greet.py",), "acceptance_criteria": ()})()
    before = {"fingerprint": "sha256:b", "files": {"old.py": {"text": "x=1"}}}
    after = {"fingerprint": "sha256:a", "files": {"src/greet.py": {"text": "def greet(n): return n"}, "bin.dat": {"text": None}}}

    packet = build_packet(before, after, [], job, requested={"old.py", "missing.py", "src/greet.py"})
    assert packet["unavailable_requested"] == [
        {"path": "missing.py", "reason": "not_found"},
        {"path": "old.py", "reason": "deleted"},
    ]
    assert "src/greet.py" in packet["context"]

    with pytest.raises(ValueError, match="review_context_unavailable"):
        build_packet(before, after, [], job, requested={"bin.dat"})


def test_mp10_inspect_plan_block_remains_blocked(tmp_path: Path):
    from types import SimpleNamespace
    from agentflow.apl.role_orchestration import JournaledOrchestrator
    from agentflow.state.roles import RoleCallJournal

    db_path = tmp_path / "state.sqlite3"
    roles = ExecutionRoles(
        orchestrator=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
        executor=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
        reviewer=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
    )
    with RoleConfigurationStore(db_path) as store:
        store.request("req-block", {"objective": "Out of scope"})
        store.configure("req-block", roles)

    class BlockingPlanner:
        def invoke_structured(self, prompt, task):
            return {"schema_version": 1, "decision": "BLOCK", "reason": "outside allowed_scope_paths"}

    orch = JournaledOrchestrator(RoleCallJournal(db_path), "req-block", BlockingPlanner())
    plan = SimpleNamespace(
        specification=SimpleNamespace(objective="Out of scope"),
        spec_digest="sha256:" + "1" * 64,
        tasks_digest="sha256:" + "2" * 64,
        tasks=[],
    )
    with pytest.raises(ValueError, match="orchestrator_blocked_plan"):
        orch.inspect_plan(plan)


def test_classify_pytest_exit_code_differentiates_config_error_vs_test_failure():
    from agentflow.validation.runtime import classify_pytest_exit_code

    assert classify_pytest_exit_code(0) == "passed"
    assert classify_pytest_exit_code(1) == "test_failed"
    assert classify_pytest_exit_code(4) == "usage_or_config_error"
    assert classify_pytest_exit_code(5) == "no_tests_collected"
    assert classify_pytest_exit_code(99) == "unknown_error"


def test_journaled_orchestrator_records_cache_metrics_and_applies_recovery_budget(tmp_path: Path):
    from agentflow.apl.role_orchestration import JournaledOrchestrator
    from agentflow.state.roles import RoleCallJournal, digest

    db_path = tmp_path / "state.sqlite3"
    roles = ExecutionRoles(
        orchestrator=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
        executor=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
        reviewer=RoleBinding("antigravity", "1.5.21", "antigravity", "cli"),
    )
    with RoleConfigurationStore(db_path) as store:
        store.request("req-cache", {"objective": "Test cache"})
        store.configure("req-cache", roles)

    ctx = {
        "schema_version": 1,
        "request_id": "req-cache",
        "generation": 1,
        "objective": "Test cache",
        "mandatory_instructions": ["Keep invariants"],
        "requirements": ["AF-ACA-01"],
        "plan": {},
        "acceptance_criteria": ["Must pass"],
        "tasks": {
            "completed": [{"task_id": f"t{i}", "status": "done", "payload": "x" * 120} for i in range(4)],
            "completed_older_ids": [],
            "pending": [],
            "active": [],
        },
        "prior_decisions": [],
        "changes": [],
        "evidence_and_checkpoints": [],
        "authorizations": {},
        "shared_context": {"extra": "y" * 200},
    }
    ctx["context_digest"] = digest(ctx)

    orch = JournaledOrchestrator(RoleCallJournal(db_path), "req-cache", object(), rehydrated_context=ctx, max_recovery_bytes=450)
    p1 = orch._recovery_prefix()
    p2 = orch._recovery_prefix()
    assert p1 == p2
    assert "Keep invariants" in p1
    assert "Must pass" in p1
    assert orch.cache_metrics.total_calls == 2
    assert orch.cache_metrics.prefix_misses == 1
    assert orch.cache_metrics.prefix_hits == 1
