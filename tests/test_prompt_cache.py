"""Focused tests for Prompt Cache Optimization and HierarchicalMemory (AF-ACA-01)."""

from agentflow.prompt_cache import (
    HierarchicalMemory,
    build_prompt_envelope,
    cache_hints_for_provider,
)


def test_build_prompt_envelope_has_deterministic_prefix_digest():
    env1 = build_prompt_envelope(["Rule 1"], {"b": 2, "a": 1}, {"step": 1})
    env2 = build_prompt_envelope(["Rule 1"], {"a": 1, "b": 2}, {"step": 2})
    assert env1["prefix_digest"] == env2["prefix_digest"]
    assert env1["prefix_digest"].startswith("sha256:")


def test_cache_hints_for_provider_adapts_to_provider():
    digest = "sha256:" + "a" * 64
    assert cache_hints_for_provider("openai", digest) == {"prompt_cache_key": digest}
    assert cache_hints_for_provider("anthropic", digest)["cache_control"] == {"type": "ephemeral"}
    assert cache_hints_for_provider("google", digest) == {"cached_content_key": digest}


def test_hierarchical_memory_evicts_working_to_session_and_preserves_mandatory():
    mem = HierarchicalMemory(mandatory_instructions=("Never drop",), max_working_items=2)
    mem.push_working("k1", "v1")
    mem.push_working("k2", "v2")
    mem.push_working("k3", "v3")
    assert len(mem.working) == 2
    assert mem.session["k1"] == "v1"
    assert mem.mandatory_instructions == ("Never drop",)


def test_prompt_cache_metrics_and_optimize_context_budget():
    from agentflow.prompt_cache import PromptCacheMetrics, optimize_context_budget

    metrics = PromptCacheMetrics()
    e1 = build_prompt_envelope(["Rule 1"], {"a": 1}, {"step": 1})
    e2 = build_prompt_envelope(["Rule 1"], {"a": 1}, {"step": 2})
    e3 = build_prompt_envelope(["Rule 2"], {"a": 1}, {"step": 3})

    assert metrics.record(e1) is False
    assert metrics.record(e2) is True
    assert metrics.record(e3) is False
    assert metrics.total_calls == 3
    assert metrics.prefix_hits == 1
    assert metrics.prefix_misses == 2

    ctx = {
        "mandatory_instructions": ["Never drop me"],
        "acceptance_criteria": ["Must pass"],
        "tasks": {
            "completed": [{"task_id": f"t{i}", "status": "done", "payload": "x" * 100} for i in range(5)],
            "completed_older_ids": [],
        },
        "shared_context": {"extra": "y" * 200},
    }
    compacted = optimize_context_budget(ctx, max_bytes=350)
    assert compacted["mandatory_instructions"] == ["Never drop me"]
    assert compacted["acceptance_criteria"] == ["Must pass"]
    assert compacted["budget_applied"] is True
    assert len(compacted["tasks"]["completed_older_ids"]) > 0
