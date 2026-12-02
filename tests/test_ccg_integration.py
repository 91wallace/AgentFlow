from __future__ import annotations

import subprocess
from pathlib import Path

from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.capability_router import CapabilityRouter
from agentflow.ccg_integration import CodeGraphService
from agentflow.global_config import GlobalConfig, RoleModelConfig
from agentflow.init import initialize
from agentflow.specialist_engine import SpecialistEngine, SpecialistProfile


def test_ccg_index_context_worker_and_incremental_update_without_commit(tmp_path: Path, monkeypatch, capsys):
    from agentflow.cli import main

    project = tmp_path / "sample-project"
    package = project / "sample"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    target = package / "helpers.py"
    target.write_text("def existing_symbol():\n    return 1\n", encoding="utf-8")
    (package / "app.py").write_text(
        "from .helpers import existing_symbol\n\ndef run():\n    return existing_symbol()\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", str(project)], check=True, capture_output=True)

    # Initialize only project-local AgentFlow config; global settings remain untouched.
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    assert main(["init", "--path", str(project), "--non-interactive", "--agent", "codex"]) == 0
    assert "configuração criada" in capsys.readouterr().out
    graph = CodeGraphService(project)
    first = graph.index()
    assert first["status"] == "indexed"
    assert Path(first["database"]) == project / ".agentflow" / "codegraph" / "graph.db"
    assert not (project / "codebase-graph.json").exists()
    assert (project / ".agentflow" / "codegraph" / "codebase-graph.json").is_file()
    assert (project / ".agentflow" / "state.sqlite3").exists() is False
    matches = graph.search("existing_symbol")["results"]
    assert matches
    context = graph.context(matches[0]["node_ref"])
    assert context["node"]["name"] == "existing_symbol"
    assert context["graph_generation"] == first["graph_generation"]
    assert graph.context("sample/app.py")["references"]
    assert graph.dependencies("sample/app.py")["imports"]

    received = {}

    def worker(_model, task, _key):
        received.update(task)
        target.write_text(
            "def existing_symbol():\n    return 1\n\ndef added_symbol():\n    return existing_symbol()\n",
            encoding="utf-8",
        )
        return {"changed": True}

    runtime = AutonomousRuntime(
        project, "ccg-e2e", config=GlobalConfig(worker_default=RoleModelConfig(agent="codex")),
        code_graph=graph,
    )
    result = runtime.execute_tasks(
        [{"task_id": "change-symbol", "title": "existing_symbol", "role": "development"}], worker,
    )
    assert result["change-symbol"] == "completed"
    assert received["payload"]["code_graph_context"]["nodes"]
    assert received["payload"]["code_graph_context"]["query"] == "existing_symbol"
    event_kinds = {event["event_type"] for event in runtime.poll_events()}
    assert {"codegraph_index_checked", "codegraph_context_retrieved"} <= event_kinds
    assert any(item["key"] == "codegraph:change-symbol" for item in runtime.poll_context_deltas())

    second = graph.update()
    assert second["status"] == "updated"
    assert second["parsed_files"] == 1
    assert second["graph_generation"] > first["graph_generation"]
    assert any(item["name"] == "added_symbol" for item in graph.search("added_symbol")["results"])
    assert graph.status()["graph_generation"] == second["graph_generation"]
    restarted_graph = CodeGraphService(project)
    assert restarted_graph.status()["graph_generation"] == second["graph_generation"]
    assert any(item["name"] == "added_symbol" for item in restarted_graph.search("added_symbol")["results"])
    assert subprocess.run(["git", "-C", str(project), "diff", "--cached", "--quiet"]).returncode == 0


def test_graph_cli_and_mcp_use_public_api_and_report_unavailable_impact(tmp_path: Path, capsys):
    from agentflow.cli import main
    from agentflow.mcp_server import _call, _tools
    import json

    project = tmp_path / "cli-project"
    project.mkdir()
    (project / "mod.py").write_text("def cli_symbol():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "init", str(project)], check=True, capture_output=True)
    initialize(project, agent="codex")

    assert main(["graph", "index", "--path", str(project)]) == 0
    indexed = json.loads(capsys.readouterr().out)
    assert indexed["status"] == "indexed"
    assert main(["graph", "search", "cli_symbol", "--path", str(project)]) == 0
    assert "cli_symbol" in capsys.readouterr().out
    tool_names = {tool["name"] for tool in _tools()}
    assert {"graph_search", "graph_context", "graph_impact", "graph_status"} <= tool_names
    response = _call(project, "graph_search", {"query": "cli_symbol"})
    assert response["results"]
    capabilities = _call(project, "agentflow_capabilities", {})["capabilities"]
    assert any(item["capability_id"] == "agentflow:ccg:context" for item in capabilities)

    empty = tmp_path / "empty-project"
    empty.mkdir()
    response = _call(empty, "graph_impact", {"node_ref": "unknown"})
    # An indexed-empty graph has a real empty result; an unavailable core is explicitly distinguished.
    assert "impacts" in response


def test_ccg_review_impact_returns_confirmed_importers_after_index_refresh(tmp_path: Path):
    project = tmp_path / "review-project"
    package = project / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "target.py").write_text("def reviewed():\n    pass\n", encoding="utf-8")
    (package / "consumer.py").write_text(
        "from .target import reviewed\n\ndef consumer():\n    reviewed()\n", encoding="utf-8",
    )
    graph = CodeGraphService(project)
    graph.index()
    impacts = graph.review_impact(["pkg/target.py"])
    assert impacts["results"]
    assert impacts["results"][0]["impacts"]
    assert impacts["results"][0]["impacts"][0]["path"] == "pkg/consumer.py"


def test_ase_profile_hints_select_ccg_context_for_runtime_worker(tmp_path: Path):
    project = tmp_path / "specialized-project"
    project.mkdir()
    (project / "api.py").write_text("def api_contract():\n    return True\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    engine = SpecialistEngine([SpecialistProfile(
        "api-review", 1, "code_analysis", ("api_contract",), knowledge=("api_contract",),
        required_capabilities=("agentflow:ccg:context",),
    )])
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    received = {}

    def worker(_model, task, _key):
        received.update(task)
        return "reviewed"

    runtime = AutonomousRuntime(
        project, "ccg-ase-context", config=GlobalConfig(worker_default=RoleModelConfig(agent="codex")),
        specialist_engine=engine, capability_router=router, capability_authorization=lambda *_: True,
        code_graph=graph,
    )
    result = runtime.execute_tasks([{
        "task_id": "review-api", "title": "general maintenance", "specialist_profiles": ["api-review"],
    }], worker)
    assert result["review-api"] == "completed"
    context = received["payload"]["code_graph_context"]
    assert "api_contract" in context["queries"]
    assert any(node["path"] == "api.py" and node["matched_query"] == "api_contract"
               for node in context["nodes"])
    capability_events = [event for event in runtime.poll_events()
                         if event["event_type"] == "capability_request"]
    assert capability_events and capability_events[-1]["payload"]["authorized"] is True


def test_acr_denial_blocks_ase_requested_ccg_context(tmp_path: Path):
    project = tmp_path / "denied-project"
    project.mkdir()
    (project / "api.py").write_text("def api_contract():\n    return True\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    engine = SpecialistEngine([SpecialistProfile(
        "api-review", 1, "code_analysis", ("api_contract",),
        required_capabilities=("agentflow:ccg:context",),
    )])
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    dispatched = []
    runtime = AutonomousRuntime(
        project, "ccg-ase-denied", config=GlobalConfig(worker_default=RoleModelConfig(agent="codex")),
        specialist_engine=engine, capability_router=router,
        capability_authorization=lambda *_: False, code_graph=graph,
    )
    result = runtime.execute_tasks([{
        "task_id": "denied-api-review", "title": "general maintenance", "specialist_profiles": ["api-review"],
    }], lambda *_: dispatched.append(True))
    assert result["denied-api-review"] == "failed"
    assert dispatched == []
    assert runtime.poll_context_deltas() == []
    request = next(event for event in runtime.poll_events() if event["event_type"] == "capability_request")
    assert request["payload"]["authorized"] is False


def test_task_selected_ccg_search_is_acr_authorized_and_reaches_worker(tmp_path: Path):
    project = tmp_path / "selected-search"
    project.mkdir()
    (project / "module.py").write_text("def selected_symbol():\n    return 1\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    received = {}
    runtime = AutonomousRuntime(
        project, "ccg-selected-search", config=GlobalConfig(worker_default=RoleModelConfig(agent="codex")),
        capability_router=router, capability_authorization=lambda *_: True, code_graph=graph,
    )
    result = runtime.execute_tasks([{
        "task_id": "find-symbol", "title": "Find selected_symbol",
            "payload": {"code_graph_operation": "search", "code_graph_query": "selected_symbol",
                    "required_capabilities": ["agentflow:ccg:search"]},
    }], lambda _model, task, _key: received.update(task) or "done")
    assert result["find-symbol"] == "completed"
    context = received["payload"]["code_graph_context"]
    assert context["operation"] == "search"
    assert context["result"]["results"]
    assert any(item["payload"].get("authorized") for item in runtime.poll_events()
               if item["event_type"] == "capability_request")


def test_task_selected_ccg_operations_are_authorized_and_reach_worker(tmp_path: Path):
    project = tmp_path / "selected-operations"
    project.mkdir()
    (project / "module.py").write_text("def selected_symbol():\n    return 1\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    node_ref = graph.search("selected_symbol")["results"][0]["node_ref"]
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    received = {}
    runtime = AutonomousRuntime(
        project, "ccg-selected-operations",
        config=GlobalConfig(worker_default=RoleModelConfig(agent="codex")),
        capability_router=router, capability_authorization=lambda *_: True, code_graph=graph,
    )
    operations = ("search", "context", "dependencies", "impact", "status")
    tasks = [{"task_id": f"ccg-{operation}", "title": "Inspect selected_symbol",
              "payload": {"code_graph_operation": operation,
                          "code_graph_query": "selected_symbol", "code_graph_node_ref": node_ref,
                          "required_capabilities": [f"agentflow:ccg:{operation}"]}}
             for operation in operations]

    def worker(_model, task, _key):
        received[task["task_id"]] = task["payload"]["code_graph_context"]
        return "done"

    result = runtime.execute_tasks(tasks, worker)
    assert all(result[f"ccg-{operation}"] == "completed" for operation in operations)
    assert all(
        (bool(received[f"ccg-{operation}"].get("nodes")) if operation == "context"
         else received[f"ccg-{operation}"].get("operation") == operation)
        for operation in operations)
    requests = [event for event in runtime.poll_events() if event["event_type"] == "capability_request"]
    assert {event["payload"]["capability_id"] for event in requests} == {
        f"agentflow:ccg:{operation}" for operation in operations}
    assert all(event["payload"]["authorized"] is True for event in requests)


def test_ccg_query_can_be_carried_as_versioned_acp_shared_context_reference(tmp_path: Path):
    from agentflow.compact_protocol import decode_message, resolve_context_reference
    from agentflow.capability_router import CapabilitySession
    from agentflow.observability import LiveEventBus
    from agentflow.shared_context import SharedContextRegistry

    project = tmp_path / "ccg-acp"
    project.mkdir()
    (project / "mod.py").write_text("def acp_symbol():\n    pass\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    registry = SharedContextRegistry(project / ".agentflow" / "state.sqlite3", "project-x", "run-x")
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    events = LiveEventBus(project / ".agentflow" / "events.sqlite3")
    session = CapabilitySession(router, run_id="run-x", task_id="task-x", agent_id="codex",
                                allowed_scope=(), event_bus=events,
                                authorization_check=lambda _cap: True)
    assert session.request("agentflow:ccg:search")
    encoded = graph.encode_task_query(
        {"title": "acp_symbol"}, "search", registry=registry, task_id="task-x",
        operation_id="op-x", authorization_ref="apl:grant-x", capability_session=session,
    )
    message = decode_message(encoded)
    assert message.authorization_ref == "apl:grant-x"
    resolved = resolve_context_reference(registry, message.context_refs[0])
    assert "acp_symbol" in str(resolved)


def test_ccg_acp_asd_query_roundtrip_and_complete_fallback(tmp_path: Path):
    from agentflow.capability_router import CapabilitySession
    from agentflow.compact_protocol import decode_with_asd
    from agentflow.observability import LiveEventBus
    from agentflow.semantic_dictionary import SemanticDictionaryRegistry
    from agentflow.shared_context import SharedContextRegistry

    project = tmp_path / "ccg-acp-asd"
    project.mkdir()
    (project / "module.py").write_text("def selected_symbol():\n    pass\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    context = SharedContextRegistry(project / ".agentflow" / "state.sqlite3", "project-a", "run-a")
    dictionaries = SemanticDictionaryRegistry(project / ".agentflow" / "state.sqlite3")
    dictionaries.update("project", {"sym": "selected_symbol"}, scope_id="project-a")
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    events = LiveEventBus(project / ".agentflow" / "events.sqlite3")
    session = CapabilitySession(router, run_id="run-a", task_id="task-a", agent_id="codex",
                                allowed_scope=(), event_bus=events,
                                authorization_check=lambda _cap: True)
    assert session.request("agentflow:ccg:search")
    encoded = graph.encode_task_query_with_asd(
        {"title": "selected_symbol"}, "search", context_registry=context,
        dictionaries=dictionaries, semantic_scope="project", semantic_scope_id="project-a",
        semantic_fields=(("query_result", "query"),), task_id="task-a", operation_id="op-a",
        authorization_ref="apl:grant-a", capability_session=session)
    assert encoded.compacted
    decoded, fallback = decode_with_asd(encoded, dictionaries=dictionaries, context_registry=context)
    assert not fallback and decoded.payload["query_result"]["query"] == "selected_symbol"
    unavailable = SemanticDictionaryRegistry(project / "other.sqlite3")
    restored, fallback = decode_with_asd(encoded, dictionaries=unavailable, context_registry=context)
    assert fallback and restored.payload["query_result"]["query"] == "selected_symbol"
