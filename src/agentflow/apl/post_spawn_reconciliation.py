"""Post-spawn failover reconciliation using IFR, Git-Aware change tracking, and context rehydration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .failure_recovery import (
    EffectState,
    FailureDiagnosis,
    FailureKind,
    IntelligentFailureRecoveryPolicy,
    Recoverability,
    RecoveryContext,
    RecoveryDecision,
)


@dataclass(frozen=True)
class PostSpawnReconciliation:
    effect_state: EffectState
    preserved_changes: tuple[str, ...]
    out_of_scope_changes: tuple[str, ...]
    decision: RecoveryDecision
    rehydrated_context: dict[str, Any] | None = None


def classify_effect_state(
    *,
    process_terminated: bool,
    no_external_effects_proven: bool,
    task_changes: tuple[str, ...],
    out_of_scope_changes: tuple[str, ...],
) -> EffectState:
    """Conservatively classify post-spawn effects.

    Absence of Git changes alone is never treated as proof of no external effects.
    """
    if not process_terminated or out_of_scope_changes or not no_external_effects_proven:
        return EffectState.UNKNOWN
    if not task_changes:
        return EffectState.NO_EFFECT_PROVEN
    return EffectState.RECONCILED_SAFE


def reconcile_post_spawn_failure(
    *,
    failure_signature: str,
    evidence_refs: tuple[str, ...],
    current_agent_id: str,
    substitute_agent_id: str,
    authorized_agents: tuple[str, ...],
    attempt_number: int,
    process_terminated: bool,
    no_external_effects_proven: bool,
    task_changes: tuple[str, ...] = (),
    out_of_scope_changes: tuple[str, ...] = (),
    rehydrated_context: dict[str, Any] | None = None,
) -> PostSpawnReconciliation:
    """Evaluate whether a post-spawn failure can safely fail over to a substitute."""
    effect_state = classify_effect_state(
        process_terminated=process_terminated,
        no_external_effects_proven=no_external_effects_proven,
        task_changes=task_changes,
        out_of_scope_changes=out_of_scope_changes,
    )
    recoverability = (
        Recoverability.POTENTIALLY_RECOVERABLE
        if effect_state in {EffectState.NO_EFFECT_PROVEN, EffectState.RECONCILED_SAFE}
        else Recoverability.NOT_RECOVERABLE
    )
    diagnosis = FailureDiagnosis(
        FailureKind.TRANSIENT,
        recoverability,
        effect_state,
        failure_signature,
        evidence_refs=evidence_refs,
        recommended_strategy_id=substitute_agent_id,
    )
    recovery_ctx = RecoveryContext(
        diagnosis,
        current_agent_id,
        substitute_agent_id,
        authorized_agents,
        attempt_number,
        0,
        0,
        True,
    )
    decision = IntelligentFailureRecoveryPolicy().decide(recovery_ctx)
    return PostSpawnReconciliation(
        effect_state=effect_state,
        preserved_changes=task_changes if decision.safe else (),
        out_of_scope_changes=out_of_scope_changes,
        decision=decision,
        rehydrated_context=rehydrated_context if (decision.retry and decision.safe and decision.authorized) else None,
    )


def classify_validation_failure(exit_classification: str) -> str:
    """Distinguish config/infra failures from implementation test failures."""
    if exit_classification in {"usage_or_config_error", "internal_error", "interrupted"}:
        return "config_or_infra"
    if exit_classification in {"test_failed", "no_tests_collected"}:
        return "implementation"
    return "unknown"


def build_targeted_recovery_directive(
    *,
    missing_artifacts: tuple[str, ...] = (),
    failed_checks: tuple[str, ...] = (),
    exit_classification: str = "unknown_error",
    seen_fingerprints: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a targeted IFR recovery directive and detect no-progress cycles."""
    from hashlib import sha256
    import json

    category = classify_validation_failure(exit_classification)
    payload = {
        "category": category,
        "exit_classification": exit_classification,
        "failed_checks": sorted(failed_checks),
        "missing_artifacts": sorted(missing_artifacts),
    }
    fp = "sha256:" + sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if fp in seen_fingerprints:
        return {"action": "escalate", "reason": "no_progress_cycle_detected", "fingerprint": fp, **payload}
    return {"action": "repair", "reason": "targeted_recovery_authorized", "fingerprint": fp, **payload}


def select_authorized_substitute_executor(
    candidates: list[dict[str, str]],
    readiness_store: Any,
    authorized_alternatives: set[tuple[str, str]],
    cooldowns: set[tuple[str, str]] = frozenset(),
) -> dict[str, str] | None:
    """Select an authorized, ready, non-cooled-down substitute executor."""
    for cand in candidates:
        pair = (cand.get("provider_id", ""), cand.get("model_id", ""))
        if pair not in authorized_alternatives or pair in cooldowns:
            continue
        if readiness_store.latest_valid(
            cand["adapter_id"],
            cand.get("adapter_version", "unknown"),
            pair[0],
            pair[1],
            cand.get("profile_digest", ""),
        ) is not None:
            return cand
    return None
