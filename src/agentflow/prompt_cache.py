"""Prompt Cache Optimization and hierarchical memory for AF-ACA-01."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any
import re
import unicodedata
from time import perf_counter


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


def cache_hints_for_provider(provider_id: str, prefix_digest: str, *,
                             capabilities: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Return a cache hint only when its provider-specific capability was declared."""
    pid = (provider_id or "").lower()
    if pid == "openai" and "prompt_cache:openai" in capabilities:
        return {"prompt_cache_key": prefix_digest}
    if pid == "anthropic" and "prompt_cache:anthropic" in capabilities:
        return {"cache_control": {"type": "ephemeral"}, "prefix_digest": prefix_digest}
    if pid in {"google", "gemini"} and "prompt_cache:google" in capabilities:
        return {"cached_content_key": prefix_digest}
    return {}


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
    repeated_prefix_bytes: int = 0
    provider_cache_confirmed_tokens: int | None = None
    provider_cache_confirmation_count: int = 0

    def record(self, envelope: dict[str, Any]) -> bool:
        digest = str(envelope.get("prefix_digest", ""))
        self.total_calls += 1
        hit = bool(digest and digest == self.last_prefix_digest)
        prefix_bytes = len(_canonical_json(envelope.get("prefix", {})).encode("utf-8"))
        if hit:
            self.prefix_hits += 1
            self.repeated_prefix_bytes += prefix_bytes
        else:
            self.prefix_misses += 1
            self.last_prefix_digest = digest
        return hit

    def record_provider_usage(self, usage: dict[str, Any] | None) -> None:
        """Record cache only from an explicit provider usage receipt."""
        if type(usage) is not dict:
            return
        value = usage.get("cached_input_tokens")
        if type(value) is int and value >= 0:
            self.provider_cache_confirmed_tokens = (
                (self.provider_cache_confirmed_tokens or 0) + value)
            self.provider_cache_confirmation_count += 1


def optimize_context_budget(context: dict[str, Any], *, max_bytes: int) -> dict[str, Any]:
    """Compact non-essential context to fit max_bytes without dropping mandatory instructions or criteria."""
    result = dict(context)
    original_bytes = len(_canonical_json(result).encode("utf-8"))
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("context_budget_invalid")
    if original_bytes <= max_bytes:
        result["context_budget"] = {"original_bytes": original_bytes,
                                    "optimized_bytes": original_bytes,
                                    "removed": {}, "status": "unchanged"}
        return result

    tasks = dict(result.get("tasks", {}))
    completed = list(tasks.get("completed", ()))
    older_ids = list(tasks.get("completed_older_ids", ()))
    removed_completed = 0
    removed_shared_context = False
    while completed and len(_canonical_json(result).encode("utf-8")) > max_bytes:
        evicted = completed.pop(0)
        removed_completed += 1
        older_ids.append({
            "id": evicted.get("task_id") or evicted.get("call_id") or "completed",
            "status": evicted.get("status") or evicted.get("kind") or "completed",
        })
        tasks["completed"] = completed
        tasks["completed_older_ids"] = older_ids
        result["tasks"] = tasks

    if len(_canonical_json(result).encode("utf-8")) > max_bytes and result.get("shared_context"):
        result["shared_context"] = {}
        removed_shared_context = True

    result["budget_applied"] = True
    result["context_budget"] = {
        "original_bytes": original_bytes,
        "optimized_bytes": len(_canonical_json(result).encode("utf-8")),
        "removed": {"completed_task_details": removed_completed,
                    "shared_context": removed_shared_context},
        "status": ("within_budget" if len(_canonical_json(result).encode("utf-8")) <= max_bytes
                   else "mandatory_context_exceeds_budget"),
    }
    return result


def benchmark_context_optimizer(context: dict[str, Any], *, max_bytes: int) -> dict[str, Any]:
    """Reproducible local byte benchmark; token/cache values stay unknown without receipts."""
    before = _canonical_json(context).encode("utf-8")
    started = perf_counter()
    optimized = optimize_context_budget(context, max_bytes=max_bytes)
    elapsed = perf_counter() - started
    after = _canonical_json(optimized).encode("utf-8")
    optimized_context = dict(optimized)
    optimized_context.pop("context_budget", None)
    optimized_context.pop("budget_applied", None)
    optimized_context_bytes = len(_canonical_json(optimized_context).encode("utf-8"))
    if isinstance(optimized.get("context_budget"), dict):
        optimized["context_budget"]["optimized_bytes"] = optimized_context_bytes
    protected = ("mandatory_instructions", "requirements", "acceptance_criteria", "authorizations")
    preserved = all(optimized.get(key) == context.get(key) for key in protected)
    return {
        "schema_version": 1,
        "input_bytes": len(before),
        "optimized_context_bytes": optimized_context_bytes,
        "report_bytes": len(after),
        "byte_reduction": len(before) - optimized_context_bytes,
        "byte_reduction_ratio": ((len(before) - optimized_context_bytes) / len(before) if before else 0.0),
        "estimated_tokens": None,
        "effective_tokens": None,
        "repeated_prefix_bytes": 0,
        "provider_cache_confirmed_tokens": None,
        "latency_seconds": elapsed,
        "required_fields_preserved": preserved,
        "optimizer": optimized.get("context_budget", {}),
        "output_digest": _sha256(after.decode("utf-8")),
    }


class PersistentHierarchicalMemory:
    """SQLite-backed hierarchical memory isolated by project_id with provenance and invalidation."""

    def __init__(self, db_path: Any, project_id: str) -> None:
        from contextlib import closing
        from pathlib import Path
        import sqlite3

        self.db_path = Path(db_path)
        self.project_id = project_id
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=10000")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS hierarchical_memory(
                    project_id TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    valid INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(project_id, tier, key)
                )
                """
            )

    def put(self, tier: str, key: str, value: Any, *, provenance: str) -> None:
        from contextlib import closing
        from datetime import datetime, timezone
        import sqlite3

        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            db.execute(
                """
                INSERT INTO hierarchical_memory(project_id, tier, key, value_json, provenance, valid, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(project_id, tier, key) DO UPDATE SET
                    value_json=excluded.value_json,
                    provenance=excluded.provenance,
                    valid=1,
                    updated_at=excluded.updated_at
                """,
                (self.project_id, tier, key, _canonical_json(value), provenance, now),
            )

    def query(self, *, tier: str | None = None, keyword: str = "") -> list[dict[str, Any]]:
        from contextlib import closing
        import sqlite3

        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            if tier:
                rows = db.execute(
                    "SELECT tier, key, value_json, provenance, updated_at FROM hierarchical_memory "
                    "WHERE project_id=? AND tier=? AND valid=1",
                    (self.project_id, tier),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT tier, key, value_json, provenance, updated_at FROM hierarchical_memory "
                    "WHERE project_id=? AND valid=1",
                    (self.project_id,),
                ).fetchall()
        kw = keyword.casefold()
        results = []
        for t, k, v_json, prov, updated in rows:
            if kw and kw not in k.lower() and kw not in v_json.lower():
                continue
            results.append({"tier": t, "key": k, "value": json.loads(v_json), "provenance": prov, "updated_at": updated})
        return results

    def query_relevant(self, query: str, *, tier: str = "durable",
                       limit: int = 8) -> list[dict[str, Any]]:
        """Return project scoped memories ranked by deterministic lexical relevance."""
        if not isinstance(query, str) or not 1 <= limit <= 50:
            raise ValueError("invalid_memory_query")
        words = self._tokens(query)
        if not words:
            return []
        ranked = []
        for item in self.query(tier=tier):
            haystack = f"{item['key']} {_canonical_json(item['value'])}"
            overlap = words & self._tokens(haystack)
            if overlap:
                ranked.append((-len(overlap), item["key"].casefold(), item))
        return [item for _score, _key, item in sorted(ranked)[:limit]]

    @staticmethod
    def _tokens(value: str) -> set[str]:
        normalized = unicodedata.normalize("NFKD", value.casefold())
        folded = "".join(char for char in normalized if not unicodedata.combining(char))
        return {word for word in re.findall(r"[a-z0-9_]+", folded) if len(word) > 2}

    def invalidate(self, tier: str, key: str) -> None:
        from contextlib import closing
        import sqlite3

        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            db.execute(
                "UPDATE hierarchical_memory SET valid=0 WHERE project_id=? AND tier=? AND key=?",
                (self.project_id, tier, key),
            )
