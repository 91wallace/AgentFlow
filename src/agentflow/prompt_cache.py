"""Prompt Cache Optimization and hierarchical memory for AF-ACA-01."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any


def _canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_prompt_envelope(
    mandatory_instructions: list[str] | tuple[str, ...],
    stable_context: dict[str, Any],
    dynamic_delta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic prompt envelope with a stable cacheable prefix."""
    prefix_payload = {
        "mandatory_instructions": list(mandatory_instructions),
        "stable_context": stable_context,
    }
    prefix_text = _canonical_json(prefix_payload)
    return {
        "prefix": prefix_payload,
        "prefix_digest": _sha256(prefix_text),
        "dynamic_delta": dynamic_delta or {},
    }


def cache_hints_for_provider(provider_id: str, prefix_digest: str) -> dict[str, Any]:
    """Return provider-adaptive Prompt Cache hints without mutating model internals."""
    pid = (provider_id or "").lower()
    if pid == "openai":
        return {"prompt_cache_key": prefix_digest}
    if pid == "anthropic":
        return {"cache_control": {"type": "ephemeral"}, "prefix_digest": prefix_digest}
    if pid in {"google", "gemini"}:
        return {"cached_content_key": prefix_digest}
    return {"prefix_digest": prefix_digest}


@dataclass
class HierarchicalMemory:
    """Three-tier memory (working, session, durable) preserving mandatory instructions."""

    mandatory_instructions: tuple[str, ...] = ()
    max_working_items: int = 8
    working: list[dict[str, Any]] = field(default_factory=list)
    session: dict[str, Any] = field(default_factory=dict)
    durable: dict[str, Any] = field(default_factory=dict)

    def push_working(self, key: str, value: Any) -> None:
        self.working.append({"key": key, "value": value})
        if len(self.working) > self.max_working_items:
            evicted = self.working.pop(0)
            self.session[evicted["key"]] = evicted["value"]

    def promote_to_durable(self, key: str, value: Any) -> None:
        self.durable[key] = value


@dataclass
class PromptCacheMetrics:
    """Deterministic tracker for Prompt Cache prefix hit/miss rates."""

    total_calls: int = 0
    prefix_hits: int = 0
    prefix_misses: int = 0
    last_prefix_digest: str = ""

    def record(self, envelope: dict[str, Any]) -> bool:
        digest = str(envelope.get("prefix_digest", ""))
        self.total_calls += 1
        hit = bool(digest and digest == self.last_prefix_digest)
        if hit:
            self.prefix_hits += 1
        else:
            self.prefix_misses += 1
            self.last_prefix_digest = digest
        return hit


def optimize_context_budget(context: dict[str, Any], *, max_bytes: int) -> dict[str, Any]:
    """Compact non-essential context to fit max_bytes without dropping mandatory instructions or criteria."""
    result = dict(context)
    if len(_canonical_json(result).encode("utf-8")) <= max_bytes:
        return result

    tasks = dict(result.get("tasks", {}))
    completed = list(tasks.get("completed", ()))
    older_ids = list(tasks.get("completed_older_ids", ()))
    while completed and len(_canonical_json(result).encode("utf-8")) > max_bytes:
        evicted = completed.pop(0)
        older_ids.append({
            "id": evicted.get("task_id") or evicted.get("call_id") or "completed",
            "status": evicted.get("status") or evicted.get("kind") or "completed",
        })
        tasks["completed"] = completed
        tasks["completed_older_ids"] = older_ids
        result["tasks"] = tasks

    if len(_canonical_json(result).encode("utf-8")) > max_bytes and result.get("shared_context"):
        result["shared_context"] = {}

    result["budget_applied"] = True
    return result
