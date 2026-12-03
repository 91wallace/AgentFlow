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
    assert cache_hints_for_provider("openai", digest) == {}
    assert cache_hints_for_provider("openai", digest,
        capabilities=frozenset({"prompt_cache:openai"})) == {"prompt_cache_key": digest}
    assert cache_hints_for_provider("anthropic", digest,
        capabilities=frozenset({"prompt_cache:anthropic"}))["cache_control"] == {"type": "ephemeral"}
    assert cache_hints_for_provider("google", digest,
        capabilities=frozenset({"prompt_cache:google"}))["cached_content_key"] == digest


def test_hierarchical_memory_evicts_working_to_session_and_preserves_mandatory():
    mem = HierarchicalMemory(mandatory_instructions=("Never drop",), max_working_items=2)
    mem.push_working("k1", "v1")
    mem.push_working("k2", "v2")
    mem.push_working("k3", "v3")
    assert len(mem.working) == 2
    assert mem.session["k1"] == "v1"
    assert mem.mandatory_instructions == ("Never drop",)


def test_prompt_cache_metrics_and_optimize_context_budget():
    from agentflow.prompt_cache import (PromptCacheMetrics, benchmark_context_optimizer,
                                        optimize_context_budget)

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
    assert metrics.repeated_prefix_bytes > 0
    assert metrics.provider_cache_confirmed_tokens is None
    metrics.record_provider_usage({"cached_input_tokens": 7})
    assert metrics.provider_cache_confirmed_tokens == 7
    assert metrics.provider_cache_confirmation_count == 1

    ctx = {
        "mandatory_instructions": ["Never drop me"],
        "requirements": ["AF-MDM-07"],
        "acceptance_criteria": ["Must pass"],
        "authorizations": {"scope": ["src"]},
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
    benchmark = benchmark_context_optimizer(ctx, max_bytes=350)
    assert benchmark["optimized_context_bytes"] < benchmark["input_bytes"]
    assert benchmark["report_bytes"] > benchmark["optimized_context_bytes"]
    assert benchmark["byte_reduction"] > 0
    assert benchmark["estimated_tokens"] is None
    assert benchmark["effective_tokens"] is None
    assert benchmark["provider_cache_confirmed_tokens"] is None
    assert benchmark["required_fields_preserved"] is True
    assert benchmark["latency_seconds"] >= 0
    protected = {"mandatory_instructions": ["Do not drop"],
                 "requirements": ["REQ-1"],
                 "acceptance_criteria": ["Must pass"],
                 "authorizations": {"scope": ["src"]},
                 "tasks": {"completed": [], "completed_older_ids": []}}
    oversized = optimize_context_budget(protected, max_bytes=1)
    assert all(oversized[key] == value for key, value in protected.items())
    assert oversized["context_budget"]["status"] == "mandatory_context_exceeds_budget"


def test_context_budget_pt_br_preserves_required_semantics_and_reports_bytes_only():
    from agentflow.prompt_cache import benchmark_context_optimizer, optimize_context_budget

    required = {
        "mandatory_instructions": ["Não repita operações cujo efeito seja desconhecido."],
        "requirements": ["A execução deve respeitar a autorização vigente."],
        "acceptance_criteria": ["O artefato precisa conter a confirmação em português."],
        "authorizations": ["mcp:fixture:tool:gravar"],
    }
    context = {**required, "tasks": {"completed": [
        {"task_id": f"tarefa-{index}", "status": "completed",
         "details": "Validação concluída com evidência detalhada e contexto histórico." * 12}
        for index in range(5)]},
        "shared_context": {"observação": "Informação histórica extensa em português." * 12}}

    optimized = optimize_context_budget(context, max_bytes=500)
    result = benchmark_context_optimizer(context, max_bytes=500)

    assert result["byte_reduction"] > 0
    assert result["required_fields_preserved"] is True
    assert all(optimized[key] == value for key, value in required.items())
    assert result["estimated_tokens"] is None
    assert result["effective_tokens"] is None
    assert result["provider_cache_confirmed_tokens"] is None


def test_persistent_hierarchical_memory_isolation_and_invalidation(tmp_path):
    from agentflow.prompt_cache import PersistentHierarchicalMemory

    db_path = tmp_path / "state.sqlite3"
    m1 = PersistentHierarchicalMemory(db_path, "proj-a")
    m2 = PersistentHierarchicalMemory(db_path, "proj-b")

    m1.put("durable", "arch-decision", {"use": "sqlite"}, provenance="adr-0031")
    m2.put("durable", "arch-decision", {"use": "other"}, provenance="adr-other")
    m1.put("durable", "frontend-motion", {"use": "css transitions"}, provenance="experience-frontend")

    res_a = m1.query(tier="durable", keyword="sqlite")
    assert len(res_a) == 1
    assert res_a[0]["provenance"] == "adr-0031"
    assert m2.query(tier="durable", keyword="sqlite") == []
    selected = m1.query_relevant("SQLite architecture decision", tier="durable")
    assert [item["key"] for item in selected] == ["arch-decision"]
    assert selected[0]["provenance"] == "adr-0031"

    m1.invalidate("durable", "arch-decision")
    assert m1.query(tier="durable", keyword="sqlite") == []
    assert [item["key"] for item in m1.query(tier="durable")] == ["frontend-motion"]
