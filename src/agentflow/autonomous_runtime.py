"""End-to-end autonomous runtime integrating WorkerPool, FallbackExecutor, SubagentDispatcher, LiveEventBus, CommunicationOptimizer, and SharedContextRegistry."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .communication_optimizer import CommunicationOptimizer
from .capability_router import APLCapabilityAuthority, CapabilityRouter, CapabilitySession
from .fallback_executor import execute_with_fallback
from .global_config import GlobalConfig, RoleModelConfig, load_global_config
from .observability import LiveEventBus
from .shared_context import SharedContextRegistry
from .specialist_engine import SpecialistEngine, Specialization
from .specialist_memory import SpecialistMemory
from .ccg_integration import CodeGraphService
from .subagent_dispatcher import SubagentDispatcher
from .semantic_dictionary import SemanticDictionaryRegistry
from .worker_pool import WorkerPool
from .process_errors import SpawnFailure


class AutonomousRuntime:
    """Coordinates parallel task execution, specialized subagents, fallback, observability, and shared context."""

    def __init__(
        self,
        root: Path,
        run_id: str,
        *,
        project_id: str | None = None,
        config: GlobalConfig | None = None,
        capability_router: CapabilityRouter | None = None,
        authorized_scope: tuple[str, ...] = (),
        capability_authorization: Callable[[str, str, str], bool] | None = None,
        apl_store: object | None = None,
        specialist_engine: SpecialistEngine | None = None,
        specialist_memory: SpecialistMemory | None = None,
        specialist_validator: Callable[[Specialization, dict[str, Any], Any], bool] | None = None,
        code_graph: CodeGraphService | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.db_path = self.root / ".agentflow" / "state.sqlite3"
        self.run_id = run_id
        self.project_id = project_id or str(self.root)
        self.config = config or load_global_config()
        self.capability_router = capability_router
        self.authorized_scope = authorized_scope
        self.capability_authorization = capability_authorization
        self.specialist_engine = specialist_engine
        self.specialist_memory = specialist_memory
        if self.specialist_memory is not None and apl_store is not None:
            self.specialist_memory.evidence_store = apl_store
        self.specialist_validator = specialist_validator
        self.code_graph = code_graph
        if apl_store is not None and capability_router is not None:
            authority = APLCapabilityAuthority(apl_store, capability_router, run_id)
            self.authorized_scope = authority.scope()
            self.capability_authorization = authority.allows

        self.pool = WorkerPool(
            self.db_path,
            max_concurrent_workers=(self.config.max_concurrent_workers if self.config else None),
            distribution_policy=(self.config.worker_distribution_policy if self.config else None),
        )
        self.dispatcher = SubagentDispatcher(self.config)
        self.inference_provider = self.dispatcher.create_inference_provider(root=self.root)
        self.events = LiveEventBus(self.db_path)
        self.optimizer = CommunicationOptimizer()
        self.context = SharedContextRegistry(self.db_path, self.project_id, self.run_id)
        self.semantic_dictionaries = SemanticDictionaryRegistry(self.db_path)

    def execute_tasks(
        self,
        tasks: list[dict[str, Any]],
        runner: Callable[[RoleModelConfig, dict[str, Any], str], Any],
        *,
        availability_check: Callable[[RoleModelConfig], bool] | None = None,
    ) -> dict[str, str]:
        """Enqueue tasks with dependencies and execute them in parallel with subagents, fallback, and observability."""
        self.pool.enqueue_tasks(self.run_id, tasks)
        self.events.emit(self.run_id, "run_started", payload={"task_count": len(tasks)})

        def _worker_exec(task: dict[str, Any], worker_id: str) -> Any:
            task_id = task["task_id"]
            payload = task.get("payload", {})
            if isinstance(payload.get("payload"), dict):
                payload = payload["payload"]
            specialization = None
            memory_refs: list[dict[str, Any]] = []
            if payload.get("specialist_profiles"):
                if self.specialist_engine is None:
                    raise ValueError("specialist_engine_unavailable")
                specialization = self.specialist_engine.compose(payload["specialist_profiles"])
                self.events.emit(self.run_id, "specialist_assigned", task_id=task_id,
                                 payload={"profiles": specialization.profiles,
                                          "role": specialization.dispatch_role})
                if self.specialist_memory is not None and self.specialist_memory.evidence_store is not None:
                    memory_refs = self.specialist_memory.relevant(
                        profile_ids=tuple(profile_id for profile_id, _ in specialization.profiles),
                        project_id=self.project_id, run_id=self.run_id,
                        technology=str(payload.get("technology", "")))
                    self.context.put_delta(f"specialist:{task_id}", {"references": memory_refs})
                    self.events.emit(self.run_id, "specialist_memory_retrieved", task_id=task_id,
                                     payload={"experience_ids": [ref["experience_id"] for ref in memory_refs]})
                elif self.specialist_memory is not None:
                    self.events.emit(self.run_id, "specialist_memory_unverified", task_id=task_id,
                                     payload={"reason": "evidence_store_unavailable"})
            profile_hints = tuple(dict.fromkeys(
                (*specialization.competencies, *specialization.knowledge)
            )) if specialization else ()
            role = specialization.dispatch_role if specialization else str(payload.get("role", "development"))
            routing_binding = None
            routing_decision = None
            routing_policy = None
            if self.config and self.config.model_routing.get("enabled"):
                from .agents import discovery as agent_discovery
                from .agents.factory import create_registry
                from .agents.routing import classify_task, route_executor_binding
                from .agents.routing_policy import ModelRoutingPolicy
                route_cfg = self.config.model_routing
                routing_policy = ModelRoutingPolicy(
                    str(route_cfg.get("id", "runtime-routing")), 1, True,
                    tuple(route_cfg.get("required_capabilities", ())),
                    tuple(route_cfg.get("excluded_failure_classes", ())),
                    tuple(route_cfg.get("escalation_evidence_ids", ())),
                    int(route_cfg.get("max_attempts", 1)), route_cfg.get("max_tokens"),
                    route_cfg.get("max_latency_seconds"), route_cfg.get("max_cost"),
                    route_cfg.get("currency"), route_cfg.get("authorization_required", True),
                    tuple(tuple(pair) for pair in route_cfg.get("authorized_alternatives", ())))
                alternatives = routing_policy.authorized_alternatives
                reports = agent_discovery.discover_agents(create_registry())
                configured_primary = self.dispatcher.resolve_role(role)
                if availability_check is not None and not availability_check(configured_primary):
                    allowed_agents = {item.agent for item in self.config.fallback_models}
                    reports = tuple(report for report in reports
                                    if report.inference_ready and report.descriptor.adapter_id in allowed_agents)
                    alternatives = tuple((provider_id, "native-default") for report in reports
                        for provider_id in ({"codex": "openai-codex", "antigravity": "google-antigravity",
                                             "gemini": "google-gemini", "claude-code": "anthropic",
                                             "opencode": "opencode"}.get(report.descriptor.adapter_id),)
                        if provider_id)
                provider_ids = {"codex": "openai-codex", "antigravity": "google-antigravity",
                                "gemini": "google-gemini", "claude-code": "anthropic",
                                "opencode": "opencode"}
                current_binding = ((configured_primary.provider, configured_primary.model)
                                   if configured_primary.model else
                                   (provider_ids.get(configured_primary.agent, ""), "native-default"))
                task_definition = getattr(task, "definition", None) or task.get("definition")
                if task_definition is None:
                    from .planning.models import Criterion, Task
                    criteria = tuple(item if isinstance(item, Criterion) else Criterion(
                        str(item.get("id", f"criterion-{index}")), str(item.get("description", "")))
                        for index, item in enumerate(task.get("acceptance_criteria", ()), start=1))
                    task_definition = Task(str(task.get("task_id", task.get("id", "task"))),
                        str(task.get("title", "")), str(task.get("description", "")), criteria,
                        tuple(task.get("depends_on", ())), tuple(task.get("versioned_paths", ())))
                routing_decision, routing_binding = route_executor_binding(
                    classify_task(task_definition), routing_policy, reports, alternatives,
                    current=current_binding)
                if routing_binding is None:
                    self.events.emit(self.run_id, "model_routing_blocked", task_id=task_id,
                                     payload={"policy_digest": routing_policy.policy_digest,
                                              "reason": routing_decision.reason,
                                              "alternatives": [list(item) for item in alternatives]})
                    raise RuntimeError("model_routing_blocked:" + routing_decision.reason)
                routed_model = next(model for model in routing_binding.models
                                    if (model.provider_id, model.model_id) ==
                                    (routing_decision.provider_id, routing_decision.model_id))
                selected_for_route = self.dispatcher.resolve_role(role)
                selected_for_route = RoleModelConfig(agent=routing_binding.descriptor.adapter_id,
                                                     provider="" if routed_model.model_id == "native-default"
                                                     else routed_model.provider_id,
                                                     model="" if routed_model.model_id == "native-default"
                                                     else routed_model.model_id)
                self.events.emit(self.run_id, "model_routing_selected", task_id=task_id,
                                 payload={"policy_id": routing_policy.policy_id,
                                          "policy_digest": routing_policy.policy_digest,
                                          "provider": routed_model.provider_id,
                                          "model": routed_model.model_id,
                                          "adapter": routing_binding.descriptor.adapter_id,
                                          "catalog_source": routed_model.source,
                                          "authorization": ("explicit_allowlist"
                                              if (routed_model.provider_id, routed_model.model_id)
                                                 in routing_policy.authorized_alternatives
                                              else "native_authenticated_cli"),
                                          "selection_authorized": True,
                                          "execution_authorized": False,
                                          "alternatives": [list(item) for item in alternatives]})
                assignment = {"run_id": self.run_id, "task_id": task_id,
                              "role": role, "adapter": routing_binding.descriptor.adapter_id,
                              "provider": routed_model.provider_id, "model": routed_model.model_id,
                              "policy_digest": routing_policy.policy_digest,
                              "selection_authorized": True, "execution_authorized": False}
                self.context.put_delta(f"assignment:{task_id}", assignment)
                self.events.emit(self.run_id, "model_assignment_persisted", task_id=task_id,
                                 payload=assignment)
                self.events.emit(self.run_id, "model_routing_decision_persisted", task_id=task_id,
                                 payload={"classification": {"complexity": classify_task(task_definition).complexity,
                                     "risk": classify_task(task_definition).risk, "source": classify_task(task_definition).source,
                                     "reasons": list(classify_task(task_definition).reasons)},
                                     "decision": routing_decision.as_snapshot(),
                                     "policy_digest": routing_policy.policy_digest})

            self.events.emit(self.run_id, "task_started", worker_id=worker_id, task_id=task_id, payload={"role": role})

            effective_executor = {"binding": None}
            def _dispatch_exec(selected: RoleModelConfig, resolved_role: str, tid: str) -> Any:
                effective_selected = selected_for_route if routing_binding is not None else selected
                model_cfg = effective_selected
                if routing_binding is not None:
                    from .agents.selection import ModelSelectionRequest
                    from .agents.roles import RoleBinding
                    import hashlib
                    import json
                    route_snapshot = json.dumps({"id": routing_policy.policy_id,
                    "digest": routing_policy.policy_digest,
                        "authorized_alternatives": [list(item) for item in routing_policy.authorized_alternatives]},
                        sort_keys=True, separators=(",", ":"))
                    selection = (ModelSelectionRequest(model_cfg.agent, model_cfg.provider, model_cfg.model,
                        "agentflow:model-routing", routing_policy_snapshot=route_snapshot,
                        routing_policy_digest="sha256:" + hashlib.sha256(route_snapshot.encode()).hexdigest())
                        if model_cfg.model else None)
                    routed_binding = RoleBinding(
                        model_cfg.agent, routing_binding.availability.version,
                        routing_binding.availability.executable,
                        routing_binding.descriptor.api_version, selection,
                        "available" if selection else "cli-default", "null",
                        routing_binding.availability.source,
                        "authorized_alternative" if selection else "native_authenticated_cli",
                        routing_policy.policy_digest if selection else "")
                    from .agents.factory import create_role_adapter
                    agent_adapter = create_role_adapter(routed_binding)
                else:
                    agent_adapter = None
                if routing_binding is not None:
                    self.context.put_delta(f"assignment:{tid}", {
                        "run_id": self.run_id, "task_id": tid, "role": resolved_role,
                        "adapter": model_cfg.agent, "provider": model_cfg.provider,
                        "model": model_cfg.model or "native-default",
                        "policy_digest": routing_policy.policy_digest,
                        "selection_authorized": True, "execution_authorized": False})
                self.events.emit(
                    self.run_id,
                    "subagent_dispatched",
                    worker_id=worker_id,
                    task_id=tid,
                    payload={"role": resolved_role, "agent": effective_selected.agent, "model": effective_selected.model},
                )
                dispatch_record = None
                reports_by_id = {report.descriptor.adapter_id: report for report in reports} if routing_binding else {}
                def _run(model_cfg: RoleModelConfig, idem_key: str) -> Any:
                    active_adapter = agent_adapter
                    if routing_binding is not None and model_cfg != effective_selected:
                        route_report = reports_by_id.get(model_cfg.agent)
                        if route_report is None or not route_report.inference_ready:
                            raise SpawnFailure(
                                "authorized_alternative_unavailable_before_spawn")
                        model_selection = None
                        if model_cfg.model:
                            if (model_cfg.provider, model_cfg.model) not in set(alternatives):
                                raise PermissionError("fallback_model_binding_not_authorized")
                            if not any((item.provider_id, item.model_id) == (model_cfg.provider, model_cfg.model)
                                       and item.availability == "available" and not item.availability_is_stale(300)
                                       for item in route_report.models):
                                raise SpawnFailure(
                                    "alternative_model_inventory_requires_fresh_revalidation")
                            if model_cfg.agent == "codex":
                                raise SpawnFailure(
                                    "codex_model_selection_not_supported_by_adapter")
                            model_selection = ModelSelectionRequest(model_cfg.agent, model_cfg.provider,
                                model_cfg.model, "agentflow:model-routing",
                                routing_policy_snapshot=route_snapshot,
                                routing_policy_digest="sha256:" + hashlib.sha256(route_snapshot.encode()).hexdigest())
                        routed_binding = RoleBinding(
                            model_cfg.agent, route_report.availability.version,
                            route_report.availability.executable, route_report.descriptor.api_version,
                            model_selection, "cli-default", "null", route_report.availability.source,
                            "native_authenticated_cli", "")
                        from .agents.factory import create_role_adapter
                        active_adapter = create_role_adapter(routed_binding)
                    if routing_binding is not None:
                        routed_adapter = active_adapter.adapter
                        routed_report = reports_by_id.get(model_cfg.agent)
                        if (routed_report is None or routed_report.availability.status != "available"
                                or routed_report.availability.version != routed_adapter.discover().version
                                or (model_cfg.model and (routed_report.model_listing != "supported"
                                or not any((item.provider_id, item.model_id) == (model_cfg.provider, model_cfg.model)
                                           and item.availability == "available"
                                           and not item.availability_is_stale(300)
                                           for item in routed_report.models)))):
                            raise RuntimeError("model_routing_binding_stale_before_dispatch")
                    runtime_task = {**task, "payload": payload}
                    required_values = [*payload.get("required_capabilities", ()),
                                       *(specialization.required_capabilities if specialization else ())]
                    graph_operation = str(payload.get("code_graph_operation", "context"))
                    graph_capability = f"agentflow:ccg:{graph_operation}"
                    graph_requested = graph_capability in required_values
                    if self.code_graph is not None and self.capability_router is not None and payload.get("use_code_graph"):
                        required_values.append(graph_capability)
                        graph_requested = True
                    required = tuple(dict.fromkeys(required_values))
                    if specialization and any(f"deny:{capability}" in specialization.restrictions for capability in required):
                        raise PermissionError("specialist_capability_restricted")
                    session = None
                    if required:
                        if self.capability_router is None or self.capability_authorization is None:
                            raise PermissionError("capability_authority_unavailable")
                        session = CapabilitySession(
                            self.capability_router, run_id=self.run_id, task_id=tid,
                            agent_id=model_cfg.agent, allowed_scope=self.authorized_scope,
                            event_bus=self.events,
                            authorization_check=lambda cap: self.capability_authorization(tid, model_cfg.agent, cap))
                        missing = [cap for cap in required if not session.request(cap)]
                        if missing:
                            raise PermissionError("required_capability_denied")
                        runtime_task = {**runtime_task, "capability_session": session}
                    if payload.get("use_inference_gateway"):
                        if self.inference_provider is None or self.config is None:
                            raise RuntimeError("inference_gateway_unavailable")
                        from .agents.gateway import InferenceMessage, InferenceRequest
                        gateway_config = self.config.inference_gateway
                        capability = "agentflow:inference"
                        if session is None:
                            if self.capability_router is None or self.capability_authorization is None:
                                raise PermissionError("capability_authority_unavailable")
                            session = CapabilitySession(
                                self.capability_router, run_id=self.run_id, task_id=tid,
                                agent_id=model_cfg.agent, allowed_scope=self.authorized_scope,
                                event_bus=self.events,
                                authorization_check=lambda cap: self.capability_authorization(tid, model_cfg.agent, cap))
                            if not session.request(capability):
                                raise PermissionError("required_capability_denied")
                        prompt = payload.get("inference_prompt", payload.get("prompt", payload.get("description", "")))
                        common = dict(messages=(InferenceMessage("user", str(prompt)),),
                                      timeout_seconds=gateway_config.get("timeout_seconds", 60),
                                      correlation_id=f"{self.run_id}:{tid}")
                        if gateway_config.get("provider") == "cli":
                            request = InferenceRequest(**common, model=gateway_config.get("model", ""),
                                transport="cli", cli_adapter_id=gateway_config["adapter"])
                        else:
                            request = InferenceRequest(**common, model=gateway_config["model"],
                                endpoint=gateway_config["endpoint"], api_key_env=gateway_config["api_key_env"])
                        result = session.use(capability, lambda: self.inference_provider.complete(request))
                        runtime_task = {**runtime_task, "inference_result": result}
                        self.events.emit(self.run_id, "inference_gateway_completed", worker_id=worker_id,
                                         task_id=tid, payload={"provider": result.provider_id,
                                                               "model": result.model,
                                                               "usage": (result.usage.__dict__ if result.usage else None)})
                        if result.tool_calls:
                            self.events.emit(self.run_id, "inference_gateway_tool_proposals", worker_id=worker_id,
                                             task_id=tid, payload={"call_ids": [call.call_id for call in result.tool_calls]})
                    if specialization:
                        runtime_task = {**runtime_task, "specialization": specialization,
                                        "memory_refs": memory_refs}
                    if self.code_graph is not None and (graph_requested or
                                                       (self.capability_router is None and payload.get("use_code_graph", True))):
                        graph_task = {**task, **payload}
                        if graph_operation == "context":
                            retrieve = lambda: self.code_graph.task_context(graph_task, profile_hints=profile_hints)
                        else:
                            retrieve = lambda: self.code_graph.task_query(graph_task, graph_operation)
                        graph_context = (session.use(graph_capability, retrieve) if graph_requested
                                         and session is not None else retrieve())
                        if graph_context is not None:
                            payload_with_graph = {**payload, "code_graph_context": graph_context}
                            runtime_task = {**runtime_task, "payload": payload_with_graph}
                            self.context.put_delta(f"codegraph:{tid}", graph_context)
                            graph_result = graph_context.get("result", {})
                            graph_nodes = graph_context.get("nodes", graph_result.get("results", []))
                            graph_generation = graph_context.get("graph_generation", graph_result.get("graph_generation"))
                            graph_status = graph_context.get("index_status", graph_result.get("status"))
                            self.events.emit(self.run_id, "codegraph_index_checked", worker_id=worker_id,
                                             task_id=tid, payload={"status": graph_status,
                                                                   "generation": graph_generation,
                                                                   "operation": graph_operation})
                            self.events.emit(self.run_id, "codegraph_context_retrieved", worker_id=worker_id,
                                             task_id=tid, payload={"generation": graph_generation,
                                                 "nodes": [node.get("node_ref") for node in graph_nodes
                                                           if isinstance(node, dict) and node.get("node_ref")],
                                                 "queries": graph_context.get("queries", [graph_context.get("query", "")]),
                                                 "operation": graph_operation})
                    if routing_binding is not None and model_cfg != effective_selected:
                        assignment = {"run_id": self.run_id, "task_id": tid, "role": resolved_role,
                                      "adapter": model_cfg.agent, "provider": model_cfg.provider,
                                      "model": model_cfg.model or "native-default",
                                      "policy_digest": routing_policy.policy_digest,
                                      "selection_authorized": True, "execution_authorized": False,
                                      "replaced_executor": effective_selected.agent,
                                      "reason": "pre_spawn_unavailable"}
                        self.context.put_delta(f"assignment:{tid}", assignment)
                        self.events.emit(self.run_id, "model_executor_replaced", worker_id=worker_id,
                                         task_id=tid, payload=assignment)
                    result = runner(model_cfg, runtime_task, idem_key)
                    if specialization and specialization.validation:
                        if self.specialist_validator is None or not self.specialist_validator(specialization, runtime_task, result):
                            raise RuntimeError("specialist_validation_failed")
                        self.events.emit(self.run_id, "specialist_validation_passed", task_id=tid,
                                         payload={"profiles": specialization.profiles,
                                                  "criteria": specialization.validation})
                    return result

                fb_res = execute_with_fallback(
                    effective_selected,
                    _run,
                    task_id=tid,
                    idempotency_key=f"{self.run_id}:{tid}",
                    availability_check=availability_check,
                    config=self.config,
                    preflight_fallback_only=True,
                    availability_store=self.events,
                    authorized_candidates=(tuple(RoleModelConfig(agent=report.descriptor.adapter_id)
                        for report in reports if routing_binding is not None
                        and report.inference_ready and report.descriptor.adapter_id != effective_selected.agent
                        and (next((provider_id for provider_id, aid in (("openai-codex", "codex"),
                            ("google-antigravity", "antigravity"), ("google-gemini", "gemini"),
                            ("anthropic", "claude-code"), ("opencode", "opencode")) if aid == report.descriptor.adapter_id), ""),
                            "native-default") in set(alternatives))
                        if routing_binding is not None else None),
                )
                for attempt in fb_res.attempts:
                    if attempt.reason == "fallback_applied":
                        self.events.emit(
                            self.run_id,
                            "fallback_applied",
                            worker_id=worker_id,
                            task_id=tid,
                            payload={"agent": attempt.agent, "model": attempt.model},
                        )
                if not fb_res.succeeded:
                    self.events.emit(
                        self.run_id,
                        "task_failed",
                        worker_id=worker_id,
                        task_id=tid,
                        payload={"error": fb_res.error, "essential": True},
                    )
                    raise RuntimeError(fb_res.error)
                if routing_binding is not None and fb_res.selected is not None:
                    effective_executor["binding"] = fb_res.selected
                return fb_res.result

            record = self.dispatcher.dispatch(task_id, role, _dispatch_exec)
            if routing_binding is not None and effective_executor["binding"] is not None:
                record.agent = effective_executor["binding"].agent
                record.provider = effective_executor["binding"].provider
                record.model = effective_executor["binding"].model
            self.context.put_delta(f"task:{task_id}", {"status": "completed", "agent": record.agent, "result": record.result})
            self.events.emit(
                self.run_id,
                "task_completed",
                worker_id=worker_id,
                task_id=task_id,
                payload={"agent": record.agent, "essential": True},
            )
            return record.result

        results = self.pool.run_parallel(self.run_id, _worker_exec)
        self.events.emit(self.run_id, "run_completed", payload={"results": results, "essential": True})
        return results

    def poll_events(self, *, since_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        raw = self.events.fetch_events(self.run_id, since_seq=since_seq, limit=limit)
        return self.optimizer.optimize_messages(raw)

    def poll_context_deltas(self, *, since_version: int = 0) -> list[dict[str, Any]]:
        return self.context.get_deltas(since_version=since_version)

    def review_goldfish(self, task_id: str, handoff: dict, artifacts: dict[str, str],
                        reviewer: Callable[[RoleModelConfig, dict[str, Any]], dict]) -> Any:
        """Review handed-off artifacts with a fresh-context adversarial subagent."""
        from .review.egm import GoldfishReview, build_goldfish_packet
        packet = build_goldfish_packet(handoff, artifacts, task_id=task_id)
        return GoldfishReview(self.dispatcher, self.events, self.run_id,
                              context_registry=self.context,
                              dictionaries=self.semantic_dictionaries,
                              authorization_ref=f"apl:run:{self.run_id}").review_adaptive(
            task_id, packet, reviewer)

    def retrieve_egm_context(self, role: str, task_id: str, task: dict[str, Any], *,
                             operation: str = "context") -> dict[str, Any] | None:
        """Retrieve one minimal CCG query for an EGM role through existing ACR/APL gates.

        Returned values are caller-owned; this method never places Elephant context in
        shared context for Goldfish. Unavailable CCG degrades to no added context.
        """
        if role not in {"elephant", "goldfish"}:
            raise ValueError("egm_context_role_invalid")
        if operation not in {"search", "context", "dependencies", "impact", "status"}:
            raise ValueError("egm_context_operation_invalid")
        if self.code_graph is None:
            self.events.emit(self.run_id, "egm_context_unavailable", task_id=task_id,
                             payload={"role": role, "reason": "ccg_unavailable"})
            return None
        capability = f"agentflow:ccg:{operation}"
        if self.capability_router is None or self.capability_authorization is None:
            self.events.emit(self.run_id, "egm_context_unavailable", task_id=task_id,
                             payload={"role": role, "reason": "capability_authority_unavailable"})
            return None
        agent_id = (self.config.adversarial.agent if role == "goldfish" and self.config
                    and self.config.adversarial_enabled else
                    self.config.orchestrator.agent if role == "elephant" and self.config
                    else self.config.worker_default.agent if self.config else "")
        if not agent_id:
            self.events.emit(self.run_id, "egm_context_unavailable", task_id=task_id,
                             payload={"role": role, "reason": "role_not_configured"})
            return None
        session = CapabilitySession(
            self.capability_router, run_id=self.run_id, task_id=task_id, agent_id=agent_id,
            allowed_scope=self.authorized_scope, event_bus=self.events,
            authorization_check=lambda cap: self.capability_authorization(task_id, agent_id, cap))
        if not session.request(capability):
            self.events.emit(self.run_id, "egm_context_unavailable", task_id=task_id,
                             payload={"role": role, "reason": "capability_denied"})
            return None
        query_task = {key: value for key, value in task.items()
                      if key in {"title", "description", "task_id", "code_graph_query",
                                 "code_graph_node_ref"}}
        try:
            result = session.use(capability, lambda: self.code_graph.task_query(query_task, operation))
        except PermissionError:
            self.events.emit(self.run_id, "egm_context_unavailable", task_id=task_id,
                             payload={"role": role, "reason": "capability_revoked"})
            return None
        if result is None:
            self.events.emit(self.run_id, "egm_context_unavailable", task_id=task_id,
                             payload={"role": role, "reason": "ccg_no_result"})
            return None
        self.events.emit(self.run_id, "egm_context_retrieved", task_id=task_id,
                         payload={"role": role, "operation": operation})
        return {"api_version": "1.0", "role": role, "operation": operation,
                "result": result}

    def review_goldfish_fanout(self, task_id: str, handoff: dict, artifacts: dict[str, str],
                               reviewers: tuple[Callable[[RoleModelConfig, dict[str, Any]], dict], ...]) -> Any:
        """Run bounded independent Goldfish invokers and merge grounded findings."""
        from .review.egm import GoldfishReview, build_goldfish_packet
        packet = build_goldfish_packet(handoff, artifacts, task_id=task_id)
        return GoldfishReview(self.dispatcher, self.events, self.run_id,
                              context_registry=self.context,
                              dictionaries=self.semantic_dictionaries,
                              authorization_ref=f"apl:run:{self.run_id}").review_fanout(
            task_id, packet, reviewers)
