from datetime import datetime, timezone

from agentflow.agents.contracts import AgentAvailability
from agentflow.agents.discovery import AgentDiscovery, discover_agents, invalidate_discovery_cache
from agentflow.agents.models import ModelDescriptor
from agentflow.agents.registry import AdapterDescriptor, AgentRegistry
from agentflow.agents.codex import CodexAdapter
from agentflow.capability_router import CapabilityRouter


def _availability(adapter_id):
    return AgentAvailability(adapter_id, "available", "probe", "1.0.0", "test", "ok",
                             datetime.now(timezone.utc).isoformat())


def test_codex_authentication_status_does_not_match_negative_phrase(tmp_path):
    executable = tmp_path / "codex.exe"
    executable.write_text("shim", encoding="utf-8")
    adapter = CodexAdapter(executable)
    adapter._probe = lambda *_args: "Not logged in"
    assert adapter.discover_authentication() == "unauthenticated"
    adapter._probe = lambda *_args: "Logged in using ChatGPT"
    assert adapter.discover_authentication() == "authenticated"
    adapter._probe = lambda *_args: "Login status could not be determined"
    assert adapter.discover_authentication() == "unknown"


def test_discovery_isolates_model_and_auth_probe_failures():
    class Adapter:
        adapter_id = "broken"

        def discover(self):
            return _availability(self.adapter_id)

        def capabilities(self):
            raise RuntimeError("probe failed")

        def discover_models(self):
            raise RuntimeError("probe failed")

        def discover_authentication(self):
            raise RuntimeError("probe failed")

        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

    registry = AgentRegistry()
    descriptor = AdapterDescriptor("broken", "1", "1", "broken", ("windows",))
    registry.register(descriptor, Adapter())
    report, = discover_agents(registry)
    assert report.availability.status == "available"
    assert report.capabilities is None
    assert report.models == ()
    assert report.model_listing == "failed"
    assert report.authentication == "unknown"
    assert "capability_probe_failed" in report.limitations
    assert "model_probe_failed" in report.limitations
    assert "authentication_probe_failed" in report.limitations


def test_discovery_continues_when_one_cli_probe_is_unavailable():
    class Broken:
        adapter_id = "broken"

        def discover(self):
            raise RuntimeError("unavailable")

        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

    class Good:
        adapter_id = "good"

        def discover(self):
            return _availability(self.adapter_id)

        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

    registry = AgentRegistry()
    for adapter_id, adapter in (("broken", Broken), ("good", Good)):
        registry.register(AdapterDescriptor(adapter_id, "1", "1", adapter_id, ("windows",)), adapter())
    reports = discover_agents(registry)
    assert {item.descriptor.adapter_id: item.availability.status for item in reports} == {
        "broken": "unknown", "good": "available"}


def test_model_inventory_enters_capability_catalog_once():
    model = ModelDescriptor("google-antigravity", "listed-model", "unreported",
                            availability="available", observed_at=datetime.now(timezone.utc).isoformat(),
                            source="agy models")
    report = AgentDiscovery(
        AdapterDescriptor("antigravity", "1", "1", "agy", ("windows",)),
        _availability("antigravity"), models=(model,), model_listing="supported")
    router = CapabilityRouter.discover([report])
    models = [item for item in router.catalog() if item.kind == "model"]
    assert len(models) == 1
    assert models[0].capability_id == "model:google-antigravity:listed-model"
    assert models[0].evidence == "discovered"


def test_antigravity_model_inventory_accepts_tab_separated_output(tmp_path):
    from agentflow.agents.antigravity import AntigravityAdapter

    executable = tmp_path / "agy.exe"
    executable.write_text("shim", encoding="utf-8")
    adapter = AntigravityAdapter(executable, runner=lambda *_a, **_k: None)
    adapter._probe = lambda *_args: "gemini-4-carbon-high\tGemini 4 Carbon (High)\n"
    model, = adapter.discover_models()
    assert model.provider_id == "google-antigravity"
    assert model.model_id == "gemini-4-carbon-high"
    assert model.source == "agy models"
    assert model.context_tokens is None


def test_antigravity_model_inventory_ignores_progress_lines(tmp_path):
    from agentflow.agents.antigravity import AntigravityAdapter

    executable = tmp_path / "agy.exe"
    executable.write_text("shim", encoding="utf-8")
    adapter = AntigravityAdapter(executable, runner=lambda *_a, **_k: None)
    adapter._probe = lambda *_args: "Fetching model list...\ngemini-4-carbon-high\tGemini 4 Carbon (High)\n"
    models = adapter.discover_models()
    assert [item.model_id for item in models] == ["gemini-4-carbon-high"]


def test_observed_model_can_be_bound_to_execution_role_without_auth_claim():
    from agentflow.apl.role_selection import binding_for

    model = ModelDescriptor("google-antigravity", "listed-model", "unreported",
                            availability="available", observed_at=datetime.now(timezone.utc).isoformat(),
                            source="agy models")
    report = AgentDiscovery(
        AdapterDescriptor("antigravity", "1", "1", "agy", ("windows",)),
        _availability("antigravity"), models=(model,), model_listing="supported",
        authentication="unknown")
    binding = binding_for(report, provider=model.provider_id, model=model.model_id)
    assert binding.model_status == "available"
    assert binding.model_selection.provider_id == model.provider_id
    assert binding.model_selection.model_id == model.model_id


def test_discovery_does_not_call_auth_probe_for_missing_cli():
    class Missing:
        adapter_id = "missing"

        def discover(self):
            return AgentAvailability("missing", "unavailable", "missing", None,
                                     "path", "executable_missing", datetime.now(timezone.utc).isoformat())

        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

        def discover_authentication(self):
            raise AssertionError("unavailable CLI must not be probed")

    registry = AgentRegistry()
    registry.register(AdapterDescriptor("missing", "1", "1", "missing", ("windows",)), Missing())
    report, = discover_agents(registry)
    assert report.authentication == "unknown"
    assert report.availability.status == "unavailable"


def test_confirmed_cli_authentication_does_not_claim_model_inference_access():
    class AuthenticatedWithoutInventory:
        adapter_id = "codex"

        def discover(self):
            return _availability(self.adapter_id)

        def discover_authentication(self):
            return "authenticated"

        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

    registry = AgentRegistry()
    registry.register(AdapterDescriptor("codex", "1", "1", "codex", ("windows",)),
                      AuthenticatedWithoutInventory())
    report, = discover_agents(registry)
    assert report.authentication == "authenticated"
    assert report.availability.status == "available"
    assert report.models == ()
    assert report.model_listing == "unsupported"


def test_model_discovery_cache_is_selectively_invalidated():
    class Adapter:
        adapter_id = "cached"
        model_calls = 0

        def discover(self):
            return _availability(self.adapter_id)

        def discover_models(self):
            self.model_calls += 1
            return (ModelDescriptor("test-provider", f"model-{self.model_calls}", "1",
                                    availability="available",
                                    observed_at=datetime.now(timezone.utc).isoformat(),
                                    source="test inventory"),)

        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

    invalidate_discovery_cache()
    adapter = Adapter()
    registry = AgentRegistry()
    registry.register(AdapterDescriptor("cached", "1", "1", "cached", ("windows",)), adapter)
    first, = discover_agents(registry)
    second, = discover_agents(registry)
    assert first.models == second.models
    assert adapter.model_calls == 1
    invalidate_discovery_cache("cached")
    third, = discover_agents(registry)
    assert third.models[0].model_id == "model-2"
    assert adapter.model_calls == 2


def test_model_cache_is_partitioned_by_account_profile(monkeypatch):
    from agentflow.agents.discovery import _ModelInventoryCache

    cache = _ModelInventoryCache()
    first = (ModelDescriptor("p", "m1", "1", availability="available",
                             observed_at=datetime.now(timezone.utc).isoformat(), source="probe"),)
    second = (ModelDescriptor("p", "m2", "1", availability="available",
                              observed_at=datetime.now(timezone.utc).isoformat(), source="probe"),)
    cache.put("adapter", "cli.exe", "1", first)
    assert cache.get("adapter", "cli.exe", "1") == first
    monkeypatch.setenv("USERPROFILE", "different-profile")
    assert cache.get("adapter", "cli.exe", "1") is None
    cache.put("adapter", "cli.exe", "1", second)
    assert cache.get("adapter", "cli.exe", "1") == second


def test_executable_router_requires_fresh_allowlisted_antigravity_model():
    from agentflow.agents.routing import TaskClassification, route_executor_binding
    from agentflow.agents.routing_policy import ModelRoutingPolicy

    now = datetime.now(timezone.utc)
    model = ModelDescriptor("google-antigravity", "listed-model", "unreported",
                            availability="available", observed_at=now.isoformat(), source="agy models")
    report = AgentDiscovery(AdapterDescriptor("antigravity", "1", "1", "agy", ("windows",)),
                            _availability("antigravity"), models=(model,), model_listing="supported",
                            authentication="authenticated")
    policy = ModelRoutingPolicy("runtime", 1, True, (), (), (), 1, None, None, None, None, True,
                                ((model.provider_id, model.model_id),))
    classification = TaskClassification("simple", "low", (), "declared")
    decision, selected = route_executor_binding(classification, policy, (report,), policy.authorized_alternatives,
                                                 now=now)
    assert selected is report
    assert (decision.provider_id, decision.model_id) == (model.provider_id, model.model_id)
    assert decision.selection_authorized is True
    assert decision.as_snapshot()["execution_authorized"] is False

    stale = ModelDescriptor(model.provider_id, model.model_id, model.revision,
                            availability="available", observed_at="2020-01-01T00:00:00+00:00",
                            source="agy models")
    stale_report = AgentDiscovery(report.descriptor, report.availability, models=(stale,), model_listing="supported")
    blocked, binding = route_executor_binding(classification, policy, (stale_report,),
                                              policy.authorized_alternatives, now=now)
    assert binding is None
    assert blocked.reason == "no_verified_sufficient_model"


def test_executable_router_never_uses_unlisted_alternative():
    from agentflow.agents.routing import TaskClassification, route_executor_binding
    from agentflow.agents.routing_policy import ModelRoutingPolicy

    model = ModelDescriptor("google-antigravity", "listed-model", "unreported",
                            availability="available", observed_at=datetime.now(timezone.utc).isoformat(),
                            source="agy models")
    report = AgentDiscovery(AdapterDescriptor("antigravity", "1", "1", "agy", ("windows",)),
                            _availability("antigravity"), models=(model,), model_listing="supported")
    policy = ModelRoutingPolicy("runtime", 1, True, (), (), (), 1, None, None, None, None, True, ())
    decision, binding = route_executor_binding(TaskClassification("simple", "low", (), "declared"),
                                               policy, (report,), (), now=datetime.now(timezone.utc))
    assert binding is None
    assert decision.reason == "no_authorized_alternatives"


def test_executable_router_uses_authenticated_native_cli_without_inventory():
    from agentflow.agents.routing import TaskClassification, route_executor_binding
    from agentflow.agents.routing_policy import ModelRoutingPolicy

    report = AgentDiscovery(AdapterDescriptor("codex", "1", "1", "codex", ("windows",)),
        _availability("codex"), authentication="authenticated")
    policy = ModelRoutingPolicy("runtime", 1, True, (), (), (), 1, None, None, None, None, True, ())
    decision, selected = route_executor_binding(TaskClassification("simple", "low", (), "declared"),
        policy, (report,), ())
    assert selected is report
    assert (decision.provider_id, decision.model_id) == ("openai-codex", "native-default")
    assert decision.selection_authorized is True


def test_executable_router_requires_auth_for_native_default_but_not_explicit_model():
    from agentflow.agents.routing import TaskClassification, route_executor_binding
    from agentflow.agents.routing_policy import ModelRoutingPolicy

    now = datetime.now(timezone.utc)
    model = ModelDescriptor("google-antigravity", "listed-model", "1", availability="available",
        observed_at=now.isoformat(), source="agy models")
    report = AgentDiscovery(AdapterDescriptor("antigravity", "1", "1", "agy", ("windows",)),
        _availability("antigravity"), models=(model,), model_listing="supported")
    classification = TaskClassification("simple", "low", (), "declared")
    policy = ModelRoutingPolicy("runtime", 1, True, (), (), (), 1, None, None, None, None, True,
                                ((model.provider_id, model.model_id),))
    decision, selected = route_executor_binding(classification, policy, (report,),
        policy.authorized_alternatives, now=now)
    assert selected is report
    assert decision.model_id == "listed-model"

    native_policy = ModelRoutingPolicy("runtime", 1, True, (), (), (), 1, None, None, None, None, True, ())
    blocked, binding = route_executor_binding(classification, native_policy, (report,), (), now=now)
    assert binding is None
    assert blocked.reason == "no_authorized_alternatives"
