"""Optional AgentFlow adapters for the independent CCG public API."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class CodeGraphUnavailable(RuntimeError):
    pass


class CodeGraphService:
    def __init__(self, root: Path, database: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.database = Path(database) if database else self.root / ".agentflow" / "codegraph" / "graph.db"

    def capabilities(self):
        """Declare the read-only public API operations for the existing ACR catalog."""
        from .capability_router import Capability
        try:
            self._api()
        except CodeGraphUnavailable:
            return ()
        return tuple(Capability(
            f"agentflow:ccg:{operation}", "internal_tool", purpose,
            "ccg_public_api_v1", "agentflow", "available",
            restrictions=("read_only", "workspace_local"), evidence="discovered")
            for operation, purpose in (
                ("search", "Search symbols and files in the project graph"),
                ("context", "Retrieve symbol references and relations"),
                ("dependencies", "Inspect resolved project imports"),
                ("impact", "Inspect confirmed one-hop impacts"),
                ("status", "Inspect graph index status"),
            ))

    def _api(self):
        try:
            from .ccg_core import context, impact, index_workspace, search, status
            return context, impact, index_workspace, search, status
        except (ImportError, OSError) as exc:
            raise CodeGraphUnavailable("CCG core unavailable") from exc

    def index(self, *, force: bool = False) -> dict[str, Any]:
        _, _, index_workspace, _, _ = self._api()
        return index_workspace(self.root, self.database, force=force)

    def update(self) -> dict[str, Any]:
        return self.index()

    def search(self, query: str, *, limit: int = 20) -> dict[str, Any]:
        _, _, _, search, _ = self._api()
        return search(self.root, query, limit=limit, database=self.database)

    def context(self, node_ref: str, *, limit: int = 50) -> dict[str, Any]:
        context, _, _, _, _ = self._api()
        return context(self.root, node_ref, limit=limit, database=self.database)

    def impact(self, node_ref: str, *, limit: int = 50) -> dict[str, Any]:
        _, impact, _, _, _ = self._api()
        return impact(self.root, node_ref, limit=limit, database=self.database)

    def dependencies(self, node_ref: str, *, limit: int = 50) -> dict[str, Any]:
        from .ccg_core import imports
        return imports(self.root, node_ref, limit=limit, database=self.database)

    def status(self) -> dict[str, Any]:
        _, _, _, _, status = self._api()
        return status(self.root, self.database)

    def review_impact(self, paths: list[str], *, limit: int = 8) -> dict[str, Any]:
        """Return bounded confirmed graph impact for changed files after refreshing the index."""
        self.update()
        findings = []
        for path in paths[:limit]:
            matches = self.search(path, limit=20).get("results", [])
            symbols = [item for item in matches if item.get("kind") == "symbol" and item.get("path") == path]
            if not symbols:
                continue
            impacts_by_ref = {}
            generation = None
            scope = "one-hop confirmed relations only"
            for symbol in symbols[:limit]:
                impact = self.impact(symbol["node_ref"], limit=limit)
                generation = impact.get("graph_generation", generation)
                scope = impact.get("scope", scope)
                for item in impact.get("impacts", []):
                    impacts_by_ref[item["node_ref"]] = item
            findings.append({"path": path, "node_refs": [item["node_ref"] for item in symbols[:limit]],
                             "graph_generation": generation, "scope": scope,
                             "impacts": [impacts_by_ref[key] for key in sorted(impacts_by_ref)]})
        return {"api_version": "1.0", "results": findings}

    def task_context(self, task: dict[str, Any], *, profile_hints: tuple[str, ...] = (),
                     max_symbols: int = 8) -> dict[str, Any] | None:
        """Return bounded task/profile context, with each result tied to its query."""
        query = str(task.get("code_graph_query") or task.get("title") or
                    task.get("description") or task.get("task_id") or "").strip()
        queries = tuple(dict.fromkeys(value.strip() for value in (query, *profile_hints)
                                      if isinstance(value, str) and value.strip()))
        if not queries:
            return None
        try:
            index_result = self.update()
            matches: dict[str, dict[str, Any]] = {}
            for candidate in queries:
                for match in self.search(candidate, limit=max_symbols).get("results", []):
                    matches.setdefault(match["node_ref"], {**match, "matched_query": candidate})
                    if len(matches) >= max_symbols:
                        break
                if len(matches) >= max_symbols:
                    break
            nodes = []
            for match in list(matches.values())[:max_symbols]:
                detail = self.context(match["node_ref"], limit=12)
                nodes.append({"node_ref": match["node_ref"], "path": match.get("path"),
                              "name": match.get("qualified_name") or match.get("name"),
                              "line": match.get("line"), "matched_query": match["matched_query"],
                              "generation": detail.get("graph_generation"),
                              "references": detail.get("references", [])[:8],
                              "relations": detail.get("relations", [])[:8]})
            if not nodes:
                return None
            return {"api_version": "1.0", "workspace": str(self.root), "query": query,
                    "queries": list(queries),
                    "index_status": index_result.get("status"),
                    "graph_generation": index_result.get("graph_generation"), "nodes": nodes}
        except (CodeGraphUnavailable, OSError, ValueError, RuntimeError):
            return None

    def task_query(self, task: dict[str, Any], operation: str) -> dict[str, Any] | None:
        """Run one explicitly selected bounded query for a task."""
        if operation not in {"search", "context", "dependencies", "impact", "status"}:
            raise ValueError("ccg_operation_invalid")
        query = str(task.get("code_graph_query") or task.get("title") or
                    task.get("description") or task.get("task_id") or "").strip()
        try:
            self.update()
            if operation == "status":
                result = self.status()
            elif operation == "search":
                result = self.search(query, limit=8) if query else None
            else:
                ref = str(task.get("code_graph_node_ref") or "")
                if not ref and query:
                    hits = self.search(query, limit=1).get("results", [])
                    ref = hits[0].get("node_ref", "") if hits else ""
                if not ref:
                    return None
                result = {"context": self.context, "dependencies": self.dependencies,
                          "impact": self.impact}[operation](ref, limit=8)
            return ({"api_version": "1.0", "operation": operation,
                     "query": query, "result": result} if result is not None else None)
        except (CodeGraphUnavailable, OSError, ValueError, RuntimeError):
            return None

    def encode_task_query(self, task: dict[str, Any], operation: str, *, registry: object,
                          task_id: str, operation_id: str, authorization_ref: str,
                          capability_session: object,
                          evidence_refs: tuple[str, ...] = ()) -> bytes | None:
        """Publish a selected CCG result to shared context and encode an ACP reference."""
        from .compact_protocol import ACPMessage, ContextReference, _digest, encode_message
        capability = f"agentflow:ccg:{operation}"
        result = capability_session.use(capability, lambda: self.task_query(task, operation))
        if result is None:
            return None
        version = registry.put_delta(f"ccg:{task_id}:{operation}", result)
        reference = ContextReference(registry.project_id, registry.run_id, version,
                                     _digest(result))
        return encode_message(ACPMessage(
            version=1, kind="capability", run_id=registry.run_id, task_id=task_id,
            operation_id=operation_id, authorization_ref=authorization_ref,
            evidence_refs=evidence_refs, context_refs=(reference,),
            payload={"capability": f"agentflow:ccg:{operation}",
                     "result_sha256": reference.digest},
        ))

    def encode_task_query_with_asd(self, task: dict[str, Any], operation: str, *,
                                   context_registry: object, dictionaries: object,
                                   semantic_scope: str, semantic_scope_id: str,
                                   semantic_fields: tuple[tuple[str, ...], ...],
                                   task_id: str, operation_id: str, authorization_ref: str,
                                   capability_session: object, evidence_refs: tuple[str, ...] = (),
                                   peer_versions: tuple[int, ...] = (1,)):
        """Carry a task-authorized CCG query through ACP with ASD full fallback."""
        from .compact_protocol import ACPMessage, encode_with_asd
        capability = f"agentflow:ccg:{operation}"
        result = capability_session.use(capability, lambda: self.task_query(task, operation))
        if result is None:
            return None
        message = ACPMessage(
            version=1, kind="capability", run_id=context_registry.run_id,
            task_id=task_id, operation_id=operation_id,
            authorization_ref=authorization_ref, evidence_refs=evidence_refs,
            context_refs=(), payload={"capability": capability, "query_result": result},
        )
        return encode_with_asd(message, dictionaries=dictionaries,
                               context_registry=context_registry, scope=semantic_scope,
                               scope_id=semantic_scope_id, semantic_fields=semantic_fields,
                               peer_versions=peer_versions)
