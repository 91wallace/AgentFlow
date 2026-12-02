"""Automatic fallback execution governed by GlobalConfig fallback_policy."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .global_config import GlobalConfig, RoleModelConfig, load_global_config
from .process_errors import SpawnFailure

RECOVERABLE_MARKERS = (
    "timeout",
    "timed out",
    "rate_limit",
    "rate limit",
    "429",
    "503",
    "unavailable",
    "connection",
    "temporary",
)

NON_RECOVERABLE_MARKERS = (
    "invalid_request",
    "permission_denied",
    "unauthorized",
    "auth_invalid",
    "cancelled",
)

_COOLDOWN_LOCK = __import__("threading").Lock()
_COOLDOWN_UNTIL: dict[tuple[str, str, str], float] = {}


def classify_error(error: BaseException | str) -> tuple[str, bool]:
    """Return (category, is_recoverable) for an executor error."""
    text = str(error).lower()
    for marker in NON_RECOVERABLE_MARKERS:
        if marker in text:
            return marker, False
    for marker in RECOVERABLE_MARKERS:
        if marker in text:
            return marker, True
    return "unknown_error", False


def _failure_class(error: BaseException | str) -> str:
    text = str(error).casefold()
    if any(marker in text for marker in ("429", "rate_limit", "rate limit", "quota", "resource exhausted")):
        return "quota"
    if any(marker in text for marker in ("401", "403", "unauthorized", "auth_invalid", "not logged in")):
        return "authentication"
    if any(marker in text for marker in ("timeout", "timed out")):
        return "timeout"
    if any(marker in text for marker in ("503", "unavailable", "connection", "temporary")):
        return "infrastructure"
    return "unknown"


def _cooldown_key(candidate: RoleModelConfig) -> tuple[str, str, str]:
    return candidate.agent, candidate.provider, candidate.model


def _cooldown_active(candidate: RoleModelConfig, now: float) -> bool:
    with _COOLDOWN_LOCK:
        return _COOLDOWN_UNTIL.get(_cooldown_key(candidate), 0.0) > now


def _record_cooldown(candidate: RoleModelConfig, failure_class: str, now: float, availability_store=None) -> float:
    # Applies only to preflight/unavailable reports. Post-spawn outcomes remain IFR-owned.
    duration = {"quota": 300.0, "infrastructure": 30.0, "timeout": 60.0,
                "authentication": 0.0}.get(failure_class, 0.0)
    if duration:
        with _COOLDOWN_LOCK:
            _COOLDOWN_UNTIL[_cooldown_key(candidate)] = now + duration
    if availability_store is not None:
        availability_store.observe_provider_failure(candidate, failure_class, duration)
    return duration


@dataclass
class FallbackAttempt:
    agent: str
    provider: str
    model: str
    status: str
    reason: str = ""


@dataclass
class FallbackResult:
    succeeded: bool
    result: Any = None
    selected: RoleModelConfig | None = None
    attempts: list[FallbackAttempt] = field(default_factory=list)
    error: str = ""


def execute_with_fallback(
    primary: RoleModelConfig,
    runner: Callable[[RoleModelConfig, str], Any],
    *,
    task_id: str,
    idempotency_key: str,
    availability_check: Callable[[RoleModelConfig], bool] | None = None,
    config: GlobalConfig | None = None,
    max_attempts: int = 3,
    preflight_fallback_only: bool = False,
    authorized_candidates: tuple[RoleModelConfig, ...] | None = None,
    monotonic: Callable[[], float] | None = None,
    availability_store=None,
) -> FallbackResult:
    """Execute a task with policy-governed fallback, never falling back silently."""
    cfg = config or load_global_config()
    policy = getattr(cfg, "fallback_policy", "none") if cfg is not None else "none"
    fallback_models: list[RoleModelConfig] = list(getattr(cfg, "fallback_models", []) or []) if cfg is not None else []

    clock = monotonic or __import__("time").monotonic
    candidates: list[RoleModelConfig] = [primary]
    if authorized_candidates is not None:
        candidates.extend(item for item in authorized_candidates if item != primary)
        # Runtime-selected alternatives are authorized by the route decision,
        # independent of the legacy generic fallback switch.
        policy = "ordered"
    if policy not in ("none", "disabled", "") and fallback_models:
        for item in fallback_models:
            if isinstance(item, RoleModelConfig):
                candidates.append(item)
            elif isinstance(item, str) and item.strip():
                candidates.append(RoleModelConfig(agent=item.strip()))

    attempts: list[FallbackAttempt] = []
    executed_keys: set[str] = set()

    eligible_candidates = []
    cooled = set()
    for candidate in candidates:
        if (_cooldown_active(candidate, clock())
                or (availability_store is not None and availability_store.provider_cooldown_active(candidate))):
            cooled.add(_cooldown_key(candidate))
            attempts.append(FallbackAttempt(candidate.agent, candidate.provider, candidate.model,
                                            "skipped", "provider_cooldown"))
        else:
            eligible_candidates.append(candidate)
    ordered_candidates = eligible_candidates[: max(1, max_attempts)]
    if preflight_fallback_only and authorized_candidates is not None:
        # A runtime route is an ordered assignment list; place its selected
        # executor first, followed only by its authorized alternatives.
        primary_available = _cooldown_key(candidates[0]) not in cooled
        ordered_candidates = (list(candidates[:1]) if primary_available else []) + [
            item for item in candidates[1:] if item in eligible_candidates]
        ordered_candidates = ordered_candidates[: max(1, max_attempts)]
    for idx, candidate in enumerate(ordered_candidates):
        if availability_store is not None and availability_store.provider_cooldown_active(candidate):
            attempts.append(FallbackAttempt(candidate.agent, candidate.provider, candidate.model,
                                            "skipped", "provider_cooldown"))
            continue
        if availability_check is not None and not availability_check(candidate):
            failure_class = "infrastructure"
            cooldown = _record_cooldown(candidate, failure_class, clock(), availability_store)
            attempts.append(
                FallbackAttempt(
                    agent=candidate.agent,
                    provider=candidate.provider,
                    model=candidate.model,
                    status="skipped",
                    reason=f"unavailable_or_unauthenticated; cooldown={cooldown:g}s",
                )
            )
            continue

        dedup_key = f"{idempotency_key}:{candidate.agent}:{candidate.provider}:{candidate.model}"
        if dedup_key in executed_keys:
            continue
        executed_keys.add(dedup_key)

        try:
            res = runner(candidate, idempotency_key)
            attempts.append(
                FallbackAttempt(
                    agent=candidate.agent,
                    provider=candidate.provider,
                    model=candidate.model,
                    status="succeeded",
                    reason="primary" if idx == 0 else "fallback_applied",
                )
            )
            return FallbackResult(succeeded=True, result=res, selected=candidate, attempts=attempts)
        except Exception as exc:
            category, recoverable = classify_error(exc)
            attempts.append(
                FallbackAttempt(
                    agent=candidate.agent,
                    provider=candidate.provider,
                    model=candidate.model,
                    status="failed",
                    reason=f"{category}: {exc}",
                )
            )
            failure_class = _failure_class(exc)
            spawn_failure = isinstance(exc, SpawnFailure)
            if spawn_failure:
                failure_class = _failure_class(exc)
                cooldown = _record_cooldown(candidate,
                    failure_class if failure_class != "unknown" else "infrastructure", clock(), availability_store)
                attempts[-1].reason = f"preflight_unavailable; cooldown={cooldown:g}s"
                if preflight_fallback_only:
                    continue
            else:
                _record_cooldown(candidate, failure_class, clock(), availability_store)
            if preflight_fallback_only:
                return FallbackResult(succeeded=False, attempts=attempts, error=str(exc))
            if not recoverable or policy in ("none", "disabled", ""):
                return FallbackResult(succeeded=False, attempts=attempts, error=str(exc))

    last_err = attempts[-1].reason if attempts else "no_available_executor"
    return FallbackResult(succeeded=False, attempts=attempts, error=last_err)
