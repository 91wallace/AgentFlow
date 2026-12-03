"""Tests for post-spawn failover reconciliation and controlled multi-provider dogfood."""

from pathlib import Path

from agentflow.agents.roles import ExecutionRoles, RoleBinding
from agentflow.apl.failure_recovery import EffectState
from agentflow.apl.post_spawn_reconciliation import (
    classify_effect_state,
    reconcile_post_spawn_failure,
)
from agentflow.apl.role_orchestration import JournaledOrchestrator
from agentflow.context_rehydration import rehydrate_orchestrator_context
from agentflow.state.roles import RoleConfigurationStore


def test_classify_effect_state_is_conservative():
    # Process still running -> unknown
    assert (
        classify_effect_state(
            process_terminated=False,
            no_external_effects_proven=True,
            task_changes=(),
            out_of_scope_changes=(),
        )
        == EffectState.UNKNOWN
    )
    # Absence of Git changes without proof of no external effects -> unknown
    assert (
        classify_effect_state(
            process_terminated=True,
            no_external_effects_proven=False,
            task_changes=(),
            out_of_scope_changes=(),
        )
        == EffectState.UNKNOWN
    )
    # Out-of-scope changes -> unknown
    assert (
        classify_effect_state(
            process_terminated=True,
            no_external_effects_proven=True,
            task_changes=("src/a.py",),
            out_of_scope_changes=("outside.txt",),
        )
        == EffectState.UNKNOWN
    )
    # Terminated + proven no external effects + in-scope changes -> reconciled_safe
    assert (
        classify_effect_state(
            process_terminated=True,
            no_external_effects_proven=True,
            task_changes=("src/a.py",),
            out_of_scope_changes=(),
        )
        == EffectState.RECONCILED_SAFE
    )


def test_reconcile_post_spawn_failure_blocks_unknown_and_allows_safe_substitute():
    blocked = reconcile_post_spawn_failure(
        failure_signature="provider.timeout",
        evidence_refs=("sha256:" + "1" * 64,),
        current_agent_id="codex",
        substitute_agent_id="antigravity",
        authorized_agents=("antigravity",),
        attempt_number=1,
        process_terminated=True,
        no_external_effects_proven=False,
        task_changes=(),
    )
    assert blocked.effect_state == EffectState.UNKNOWN
    assert blocked.decision.retry is False
    assert blocked.decision.safe is False
    assert blocked.rehydrated_context is None

    safe = reconcile_post_spawn_failure(
        failure_signature="provider.quota",
        evidence_refs=("sha256:" + "2" * 64,),
        current_agent_id="codex",
        substitute_agent_id="antigravity",
        authorized_agents=("antigravity",),
        attempt_number=1,
        process_terminated=True,
        no_external_effects_proven=True,
        task_changes=("src/a.py",),
        rehydrated_context={"objective": "Keep going"},
    )
    assert safe.effect_state == EffectState.RECONCILED_SAFE
    assert safe.decision.retry is True
    assert safe.decision.safe is True
    assert safe.decision.authorized is True
    assert safe.preserved_changes == ("src/a.py",)
    assert safe.rehydrated_context == {"objective": "Keep going"}


def test_controlled_multiprovider_dogfood_codex_to_antigravity_preserves_run_and_completed_tasks(tmp_path: Path):
    db_path = tmp_path / "state.db"
    policy = {
        "enabled": True,
        "max_attempts": 2,
        "authorized_alternatives": [["", ""]],
        "policy_digest": "sha256:" + "c" * 64,
    }
    roles = ExecutionRoles(
        orchestrator=RoleBinding("codex", "1.0", "codex", "cli"),
        executor=RoleBinding("codex", "1.0", "codex", "cli"),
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
        "objective": "Dogfood multiprovedor",
        "mandatory_instructions": ["Preserve completed tasks"],
        "acceptance_criteria": ["Run completes on substitute"],
        "orchestrator_transfer_policy": policy,
    }

    with RoleConfigurationStore(db_path) as store:
        store.request("req-dogfood", req_input)
        store.configure("req-dogfood", roles)

        # Task 1 completed by Codex
        store.call("req-dogfood", "task_1", {"step": 1}, lambda: {"status": "done"}, authority_generation=0)

        class QuotaError(RuntimeError):
            pass

        def transfer_handler(exc, call_id, generation, kind, call_input):
            rehydrated = rehydrate_orchestrator_context(db_path, "req-dogfood")
            rec = reconcile_post_spawn_failure(
                failure_signature="provider.quota",
                evidence_refs=("sha256:" + "3" * 64,),
                current_agent_id="codex",
                substitute_agent_id="antigravity",
                authorized_agents=("antigravity",),
                attempt_number=generation + 1,
                process_terminated=True,
                no_external_effects_proven=True,
                task_changes=("src/feature.py",),
                rehydrated_context=rehydrated,
            )
            assert rec.decision.retry and rec.decision.safe and rec.decision.authorized
            store.transfer_orchestrator(
                "req-dogfood",
                target,
                expected_generation=generation,
                source_call_id=call_id,
                diagnosis={"failure_signature": "provider.quota", "evidence_refs": ["sha256:" + "3" * 64]},
                recovery_decision={
                    "retry": rec.decision.retry,
                    "safe": rec.decision.safe,
                    "authorized": rec.decision.authorized,
                    "strategy_id": rec.decision.strategy_id,
                    "effect_state": rec.effect_state.value,
                },
                context_digest=rehydrated["context_digest"],
            )
            return ("antigravity-planner", rec.rehydrated_context)

        orch = JournaledOrchestrator(store, "req-dogfood", "codex-planner", transfer_handler=transfer_handler)

        attempts = {"count": 0}

        def invoke_task_2():
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise QuotaError("codex quota exhausted")
            return {"status": "completed_by_antigravity"}

        result = orch._call("task_2", {"step": 2}, invoke_task_2)
        assert result == {"status": "completed_by_antigravity"}
        assert orch.planner == "antigravity-planner"
        assert orch.binding_generation == 1
        assert orch.rehydrated_context is not None
        assert orch.rehydrated_context["objective"] == "Dogfood multiprovedor"
        # Task 1 was preserved in completed tasks
        assert len(orch.rehydrated_context["tasks"]["completed"]) == 1


def test_classify_validation_failure_distinguishes_config_infra_vs_implementation():
    from agentflow.apl.post_spawn_reconciliation import classify_validation_failure
    from agentflow.validation.runtime import classify_pytest_exit_code

    assert classify_validation_failure(classify_pytest_exit_code(4)) == "config_or_infra"
    assert classify_validation_failure(classify_pytest_exit_code(3)) == "config_or_infra"
    assert classify_validation_failure(classify_pytest_exit_code(1)) == "implementation"
    assert classify_validation_failure(classify_pytest_exit_code(5)) == "implementation"
    assert classify_validation_failure(classify_pytest_exit_code(99)) == "unknown"


def test_targeted_recovery_directive_detects_no_progress_cycle():
    from agentflow.apl.post_spawn_reconciliation import build_targeted_recovery_directive

    d1 = build_targeted_recovery_directive(
        missing_artifacts=("src/greet.py",),
        failed_checks=("python-pytest",),
        exit_classification="test_failed",
    )
    assert d1["action"] == "repair"
    assert d1["category"] == "implementation"

    d2 = build_targeted_recovery_directive(
        missing_artifacts=("src/greet.py",),
        failed_checks=("python-pytest",),
        exit_classification="test_failed",
        seen_fingerprints=(d1["fingerprint"],),
    )
    assert d2["action"] == "escalate"
    assert d2["reason"] == "no_progress_cycle_detected"


def test_select_authorized_substitute_executor_respects_readiness_and_cooldown(tmp_path: Path):
    from datetime import datetime, timezone
    from agentflow.agents.readiness import OperationalReadinessRecord, OperationalReadinessStore
    from agentflow.apl.post_spawn_reconciliation import select_authorized_substitute_executor

    store = OperationalReadinessStore(tmp_path / "state.sqlite3")
    store.record(
        OperationalReadinessRecord(
            adapter_id="antigravity",
            adapter_version="1.5.21",
            provider_id="google-antigravity",
            requested_model="gemini-4-hydrogen-low",
            effective_model="gemini-4-hydrogen-low",
            profile_digest="",
            execution_mode="inference_only",
            observed_at=datetime.now(timezone.utc).isoformat(),
            ttl_seconds=300,
            status="ready",
            receipt_ref="sha256:" + "a" * 64,
        )
    )
    candidates = [
        {"adapter_id": "antigravity", "adapter_version": "1.5.21", "provider_id": "google-antigravity", "model_id": "gemini-4-hydrogen-low"},
    ]
    assert select_authorized_substitute_executor(candidates, store, {("google-antigravity", "gemini-4-hydrogen-low")}) is not None
    assert select_authorized_substitute_executor(
        candidates, store, {("google-antigravity", "gemini-4-hydrogen-low")}, cooldowns={("google-antigravity", "gemini-4-hydrogen-low")}
    ) is None
