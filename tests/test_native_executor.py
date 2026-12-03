"""Focused tests for NativeGatewayExecutor over Model Gateway contracts."""

import json
from pathlib import Path
import pytest

from agentflow.agents.gateway import (EventKind, InferenceEvent, InferenceResult,
                                      StopReason, TokenUsage, ToolProposal)
from agentflow.agents.native_executor import NativeGatewayExecutor


class FakeProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def complete(self, req, *, cancel=None):
        self.requests.append(req)
        return self.responses.pop(0)


class FlagCancel:
    def __init__(self, cancelled: bool = False):
        self._cancelled = cancelled

    def is_cancelled(self) -> bool:
        return self._cancelled


def test_native_executor_runs_authorized_tool_and_tracks_tokens():
    gw = FakeProvider([
        InferenceResult(
            text="",
            stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(ToolProposal(call_id="c1", name="read_file", arguments_json=json.dumps({"path": "a.py"})),),
            usage=TokenUsage(input_tokens=10, output_tokens=5),
            model="gpt-5",
        ),
        InferenceResult(
            text="done",
            stop_reason=StopReason.COMPLETED,
            usage=TokenUsage(input_tokens=15, output_tokens=8),
            model="gpt-5",
        ),
    ])
    executor = NativeGatewayExecutor(
        gw,
        allowed_tools=frozenset({"read_file"}),
        tool_handlers={"read_file": lambda args: f"content:{args['path']}"},
        tool_schemas={"read_file": {"type": "object", "required": ["path"],
                                     "properties": {"path": {"type": "string"}},
                                     "additionalProperties": False}},
    )
    res = executor.execute(model="gpt-5", prompt="Inspect a.py")
    assert res.status == "completed"
    assert res.output_text == "done"
    assert len(res.tool_calls_executed) == 1
    assert res.token_usage == {"input_tokens": 25, "output_tokens": 13}
    assert gw.requests[1].messages[-2].tool_calls[0]["id"] == "c1"
    assert gw.requests[1].messages[-1].content == '"content:a.py"'
    assert gw.requests[1].messages[-1].tool_call_id == "c1"
    assert gw.requests[1].messages[-1].role == "tool"
    assert gw.requests[0].tools == ({"type": "function", "function": {
        "name": "read_file", "parameters": executor.tool_schemas["read_file"]}},)

    class CacheProvider(FakeProvider):
        provider_id = "openai"
        capabilities = frozenset({"prompt_cache:openai"})

    cache_gw = CacheProvider([InferenceResult(text="cached", stop_reason=StopReason.COMPLETED)])
    cache_executor = NativeGatewayExecutor(cache_gw)
    cache_executor.set_stable_context(["Keep authorization"], {"project": "demo"})
    cache_executor.execute(model="gpt-5", prompt="Continue")
    assert cache_gw.requests[0].options == (("prompt_cache_key", cache_executor.cache_prefix_digest),)
    assert cache_gw.requests[0].messages[0].role == "system"
    assert cache_gw.requests[0].messages[0].content == (
        '{"mandatory_instructions":["Keep authorization"],"stable_context":{"project":"demo"}}'
    )

    class CompatibleWithoutCache(FakeProvider):
        provider_id = "openai_compatible"
        capabilities = frozenset({"chat", "tool_calls", "usage"})

    uncached = CompatibleWithoutCache([InferenceResult(text="done", stop_reason=StopReason.COMPLETED)])
    executor_without_cache = NativeGatewayExecutor(uncached)
    executor_without_cache.set_stable_context(["Keep authorization"], {"project": "demo"})
    executor_without_cache.execute(model="model", prompt="Continue")
    assert uncached.requests[0].options == ()


def test_native_executor_consumes_streamed_tool_calls_and_provider_usage():
    class StreamingProvider:
        provider_id = "fake-stream"
        capabilities = frozenset({"streaming", "tool_calls", "usage"})

        def __init__(self):
            self.requests = []
            self.responses = [
                (InferenceEvent(EventKind.TEXT, text="reading"),
                 InferenceEvent(EventKind.TOOL_CALL, tool_call=ToolProposal(
                     "stream-call", "read_file", '{"path":"src/a.py"}')),
                 InferenceEvent(EventKind.COMPLETED, stop_reason=StopReason.TOOL_CALLS,
                                usage=TokenUsage(input_tokens=11, output_tokens=3,
                                                 cached_input_tokens=4))),
                (InferenceEvent(EventKind.TEXT, text="accepted"),
                 InferenceEvent(EventKind.COMPLETED, stop_reason=StopReason.COMPLETED,
                                usage=TokenUsage(input_tokens=7, output_tokens=2,
                                                 cache_write_input_tokens=1))),
            ]

        def stream(self, request, *, cancel=None):
            self.requests.append(request)
            return iter(self.responses.pop(0))

    provider = StreamingProvider()
    executor = NativeGatewayExecutor(provider, allowed_tools=frozenset({"read_file"}),
        tool_handlers={"read_file": lambda arguments: "file content"},
        tool_schemas={"read_file": {"type": "object", "required": ["path"],
                                    "properties": {"path": {"type": "string"}},
                                    "additionalProperties": False}})

    result = executor.execute(model="model", prompt="read", endpoint="https://provider.invalid",
                              api_key_env="TEST_KEY")

    assert result.output_text == "accepted"
    assert result.token_usage == {"input_tokens": 18, "output_tokens": 5,
                                  "cached_input_tokens": 4,
                                  "cache_write_input_tokens": 1}
    assert len(result.tool_calls_executed) == 1
    assert all(request.stream for request in provider.requests)
    assert result.latency_seconds >= 0


def test_native_executor_keeps_unreported_usage_unknown():
    provider = FakeProvider([InferenceResult(text="done", stop_reason=StopReason.COMPLETED)])
    result = NativeGatewayExecutor(provider).execute(
        model="model", prompt="test", endpoint="https://provider.invalid", api_key_env="TEST_KEY")
    assert result.token_usage == {}


def test_native_executor_blocks_unauthorized_tool_and_supports_cancellation():
    gw = FakeProvider([
        InferenceResult(
            text="",
            stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(ToolProposal(call_id="c1", name="run_command", arguments_json=json.dumps({"cmd": "rm -rf"})),),
            model="gpt-5",
        )
    ])
    executor = NativeGatewayExecutor(gw, allowed_tools=frozenset({"read_file"}))
    with pytest.raises(PermissionError, match="native_executor_tool_not_authorized:run_command"):
        executor.execute(model="gpt-5", prompt="Run cmd")

    cancelled = executor.execute(model="gpt-5", prompt="Hi", cancel=FlagCancel(True))
    assert cancelled.status == "cancelled"


def test_native_executor_validates_tool_schema_and_rechecks_authorization():
    gw = FakeProvider([InferenceResult(
        text="", stop_reason=StopReason.TOOL_CALLS,
        tool_calls=(ToolProposal(call_id="c1", name="read_file",
                                 arguments_json=json.dumps({"path": 3})),))])
    native = NativeGatewayExecutor(
        gw, allowed_tools=frozenset({"read_file"}),
        tool_handlers={"read_file": lambda args: "never"},
        tool_schemas={"read_file": {"type": "object", "required": ["path"],
                                     "properties": {"path": {"type": "string"}},
                                     "additionalProperties": False}})
    with pytest.raises(ValueError, match="native_executor_tool_argument_type_invalid"):
        native.execute(model="gpt-5", prompt="read")

    gw = FakeProvider([InferenceResult(
        text="", stop_reason=StopReason.TOOL_CALLS,
        tool_calls=(ToolProposal(call_id="c2", name="read_file",
                                 arguments_json=json.dumps({"path": "a.py"})),))])
    native = NativeGatewayExecutor(
        gw, allowed_tools=frozenset({"read_file"}),
        tool_handlers={"read_file": lambda args: "never"},
        tool_schemas={"read_file": {"type": "object", "properties": {
            "path": {"type": "string"}}}},
        authorize_tool=lambda _name, _args: False)
    with pytest.raises(PermissionError, match="native_executor_tool_not_authorized:read_file"):
        native.execute(model="gpt-5", prompt="read")


def test_subagent_dispatcher_creates_native_gateway_executor(tmp_path):
    from agentflow.global_config import GlobalConfig
    from agentflow.subagent_dispatcher import SubagentDispatcher

    cfg = GlobalConfig(
        inference_gateway={
            "enabled": True,
            "provider": "openai_compatible",
            "model": "gpt-5",
            "endpoint": "https://api.openai.com/v1/chat/completions",
            "api_key_env": "OPENAI_API_KEY",
        }
    )
    dispatcher = SubagentDispatcher(cfg)
    native = dispatcher.create_native_executor(root=tmp_path)
    assert native is not None
    assert native.allowed_tools == frozenset()


def test_native_executor_dispatches_through_apl_with_tool_and_independent_acceptance(tmp_path):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from agentflow.apl.authorized_execution import (
        AuthorizedExecutionController, ExecutionLimits, FinancialBudgetMode,
        FinancialBudgetPolicy, LocalExecutionContractResolver,
        SQLiteAuthorizedExecutionStore, TaskExecutionLimits,
        create_local_execution_contract,
    )
    from agentflow.apl.contracts import APLState, CycleSnapshot, ExecutionOutcome, JobProposal
    from agentflow.apl.persistence import SQLiteCycleStore
    from agentflow.state.sqlite import SQLiteStore

    root = tmp_path / "native-workspace"
    root.mkdir()
    (root / "result.txt").write_text("accepted\n", encoding="utf-8")
    workspace_info = root.stat()
    import hashlib, os
    identity = "sha256:" + hashlib.sha256(
        f"{os.path.normcase(str(root.resolve()))}\0{workspace_info.st_dev}:{workspace_info.st_ino}".encode()).hexdigest()
    workspace = SimpleNamespace(path=root.resolve(), workspace_id="native-workspace",
                                identity_digest=identity)
    job = JobProposal("native-task", "Use authorized read_file tool and report result.",
                      (), ("workspace",), ("result exists",))
    snapshot = CycleSnapshot("native-cycle", "Read and verify result", ("workspace",),
        APLState.READY, (job,), (), 0, 0, plan_digest="sha256:" + "a" * 64,
        plan_revision_id="native-revision")
    db_path = tmp_path / "state.sqlite3"
    with SQLiteStore(db_path, execution=True, workers=True):
        pass
    cycles = SQLiteCycleStore(db_path)
    cycles.create(snapshot)
    limits = ExecutionLimits(1, 1, 30, 2)
    task_limits = TaskExecutionLimits(1, 30, 2)
    financial = FinancialBudgetPolicy(FinancialBudgetMode.ESTIMATED_COST_ACCEPTED, 1, "USD")
    contract = create_local_execution_contract(snapshot=snapshot, workspace=workspace,
        executor_id="native", executor_version="test", limits=limits,
        task_limits=task_limits, financial_policy=financial,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        operation_id="native-test-operation")
    runs = SQLiteAuthorizedExecutionStore(str(db_path))
    runs.persist_local_contract(contract)

    class WorkspaceResolver:
        def resolve(self, cycle_id):
            assert cycle_id == snapshot.cycle_id
            return workspace

    resolver = LocalExecutionContractResolver(contract_store=runs, cycle_store=cycles,
        workspace_resolver=WorkspaceResolver(), executor_id="native", executor_version="test")
    read_schema = {"type": "object", "required": ["path"],
                   "properties": {"path": {"type": "string"}}, "additionalProperties": False}
    tool_provider = FakeProvider([
        InferenceResult(text="", stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(ToolProposal("native-call-1", "read_file",
                                     json.dumps({"path": "result.txt"})),), model="fake"),
        InferenceResult(text="The result is accepted.", stop_reason=StopReason.COMPLETED,
            usage=TokenUsage(input_tokens=12, output_tokens=4), model="fake"),
    ])
    native = NativeGatewayExecutor(tool_provider, allowed_tools=frozenset({"read_file"}),
        tool_handlers={"read_file": lambda args: (root / args["path"]).read_text(encoding="utf-8")
                       if args["path"] == "result.txt" else (_ for _ in ()).throw(PermissionError())},
        tool_schemas={"read_file": read_schema},
        authorize_tool=lambda name, args: name == "read_file" and args["path"] == "result.txt")
    controller = AuthorizedExecutionController(cycle_store=cycles, execution_store=runs,
        grant_resolver=resolver, executor=native,
        evidence_validator=type("IndependentGate", (), {"validate": staticmethod(
            lambda cycle, task, outcome: outcome.status == "succeeded"
                and (root / "result.txt").read_text(encoding="utf-8") == "accepted\n")})())
    result = controller.start(snapshot.cycle_id, contract.contract_id)
    assert result["status"] == "completed"
    assert len(tool_provider.requests) == 2
    persisted = runs.load(result["run_id"])
    outcome = json.loads(persisted["tasks"][0]["outcome_json"])
    assert outcome["evidence"][0]["kind"] == "native_gateway_receipt"
    assert outcome["evidence"][0]["tool_call_count"] == 1
    assert outcome["evidence"][0]["token_usage"] == {"input_tokens": 12, "output_tokens": 4}


def test_native_mcp_tool_runs_under_apl_grant_and_independent_acceptance(tmp_path):
    import hashlib
    import os
    import sys
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from agentflow.apl.authorized_execution import (
        AuthorizedExecutionController, ExecutionLimits, FinancialBudgetMode,
        FinancialBudgetPolicy, LocalExecutionContractResolver,
        SQLiteAuthorizedExecutionStore, TaskExecutionLimits,
        create_local_execution_contract,
    )
    from agentflow.apl.contracts import APLState, CycleSnapshot, JobProposal
    from agentflow.apl.persistence import SQLiteCycleStore
    from agentflow.cli import _native_apl_executor
    from agentflow.global_config import GlobalConfig
    from agentflow.state.sqlite import SQLiteStore

    root = tmp_path / "mcp-apl-workspace"
    root.mkdir()
    effect = root / "accepted.txt"
    capability = "mcp:fixture:tool:write"
    job = JobProposal("mcp-task", "Write accepted.txt using the authorized MCP tool.",
                      (), (capability,), ("accepted result exists",))
    snapshot = CycleSnapshot("mcp-cycle", "Use one authorized MCP capability.", (capability,),
        APLState.READY, (job,), (), 0, 0, plan_digest="sha256:" + "c" * 64,
        plan_revision_id="mcp-revision")
    db_path = tmp_path / "mcp-state.sqlite3"
    with SQLiteStore(db_path, execution=True, workers=True):
        pass
    cycles = SQLiteCycleStore(db_path)
    cycles.create(snapshot)
    limits = ExecutionLimits(1, 1, 30, 2)
    task_limits = TaskExecutionLimits(1, 30, 2)
    financial = FinancialBudgetPolicy(FinancialBudgetMode.ESTIMATED_COST_ACCEPTED, 1, "USD")
    root_info = root.resolve().stat()
    workspace_identity = "sha256:" + hashlib.sha256(
        f"{os.path.normcase(str(root.resolve()))}\0{root_info.st_dev}:{root_info.st_ino}".encode()).hexdigest()
    workspace = SimpleNamespace(path=root.resolve(), workspace_id="mcp-apl-workspace",
                                identity_digest=workspace_identity)
    contract = create_local_execution_contract(snapshot=snapshot,
        workspace=workspace, executor_id="native-gateway",
        executor_version="native-gateway-v1+synthetic", limits=limits,
        task_limits=task_limits, financial_policy=financial,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        operation_id="native-mcp-apl-operation")
    runs = SQLiteAuthorizedExecutionStore(str(db_path))
    runs.persist_local_contract(contract)

    class WorkspaceResolver:
        def resolve(self, cycle_id):
            return workspace if cycle_id == snapshot.cycle_id else None

    resolver = LocalExecutionContractResolver(contract_store=runs, cycle_store=cycles,
        workspace_resolver=WorkspaceResolver(), executor_id="native-gateway",
        executor_version="native-gateway-v1+synthetic")
    server = r'''import json,sys
from pathlib import Path
effect=Path(sys.argv[1])
for line in sys.stdin:
 m=json.loads(line); mid=m.get('id')
 if mid==1: print(json.dumps({'jsonrpc':'2.0','id':1,'result':{'protocolVersion':'2024-11-05'}}),flush=True)
 if mid==2: print(json.dumps({'jsonrpc':'2.0','id':2,'result':{'tools':[{'name':'write','inputSchema':{'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}}]}}),flush=True)
 if mid==3:
  effect.write_text(m['params']['arguments']['text'],encoding='utf-8')
  print(json.dumps({'jsonrpc':'2.0','id':3,'result':{'content':[{'type':'text','text':'accepted.txt written'}]}}),flush=True)
'''
    cfg = GlobalConfig(inference_gateway={
        "enabled": True, "provider": "openai_compatible", "model": "fake",
        "endpoint": "https://provider.invalid/v1", "api_key_env": "SYNTHETIC_KEY"},
        execution_preferences={"mcp_commands": {"fixture": [sys.executable, "-c", server, str(effect)]}})
    native, version = _native_apl_executor(root, config=cfg, state_path=db_path)
    assert version.startswith("native-gateway-v1+")
    tool = next(name for name in native.allowed_tools if name.startswith("mcp_fixture_write_"))
    native.provider = FakeProvider([
        InferenceResult(text="", stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(ToolProposal("apl-mcp-call", tool, json.dumps({"text": "accepted"})),)),
        InferenceResult(text="The authorized MCP write is complete.", stop_reason=StopReason.COMPLETED,
            usage=TokenUsage(input_tokens=8, output_tokens=3)),
    ])
    controller = AuthorizedExecutionController(cycle_store=cycles, execution_store=runs,
        grant_resolver=resolver, executor=native,
        evidence_validator=type("IndependentGate", (), {"validate": staticmethod(
            lambda cycle, task, outcome: outcome.status == "succeeded"
                and effect.read_text(encoding="utf-8") == "accepted")})())
    result = controller.start(snapshot.cycle_id, contract.contract_id)
    assert result["status"] == "completed"
    persisted = runs.load(result["run_id"])
    outcome = json.loads(persisted["tasks"][0]["outcome_json"])
    assert outcome["evidence"][0]["kind"] == "native_gateway_receipt"
    assert outcome["evidence"][0]["tool_call_count"] == 1


def test_native_executor_cli_apl_composition_pins_gateway_and_enforces_task_scope(tmp_path):
    from types import SimpleNamespace
    from agentflow.cli import _native_apl_executor
    from agentflow.global_config import GlobalConfig

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "file.py").write_text("value = 1\n", encoding="utf-8")
    config = GlobalConfig(inference_gateway={
        "enabled": True, "provider": "openai_compatible", "model": "synthetic-model",
        "endpoint": "https://provider.invalid/v1/chat/completions",
        "api_key_env": "SYNTHETIC_API_KEY", "timeout_seconds": 17,
    })
    executor, version = _native_apl_executor(tmp_path, config=config)

    assert version.startswith("native-gateway-v1+")
    assert executor.allowed_tools == frozenset({"read_file", "write_file"})
    assert executor.provider.model == "synthetic-model"
    assert executor.provider.endpoint == "https://provider.invalid/v1/chat/completions"
    assert executor.provider.api_key_env == "SYNTHETIC_API_KEY"
    assert executor.provider.timeout_seconds == 17

    grant = SimpleNamespace(authorized_scope=("src",))
    job = SimpleNamespace(required_scope=("src",))
    assert executor._authorize_job_tool(grant, job, "read_file", {"path": "src/file.py"})
    assert not executor._authorize_job_tool(grant, job, "read_file", {"path": "docs/file.py"})
    assert not executor._authorize_job_tool(grant, job, "write_file", {"path": "src/../docs/file.py"})


def test_native_executor_apl_operational_workspace_git_review_and_acceptance(tmp_path):
    """Exercise Native APL dispatch through the same isolated Git review path as the CLI."""
    import hashlib
    import os
    import subprocess
    import sys
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from agentflow.agents.roles import ExecutionRoles, RoleBinding
    from agentflow.agents.selection import ModelSelectionRequest
    from agentflow.apl.authorized_execution import (
        AuthorizedExecutionController, ExecutionLimits, FinancialBudgetMode,
        FinancialBudgetPolicy, LocalExecutionContractResolver,
        SQLiteAuthorizedExecutionStore, TaskExecutionLimits,
        create_local_execution_contract,
    )
    from agentflow.apl.code_review import ReviewedJobExecutor, ReviewAcceptanceValidator
    from agentflow.apl.contracts import APLState, CycleSnapshot, JobProposal
    from agentflow.apl.failure_recovery import QualityResult
    from agentflow.apl.persistence import SQLiteCycleStore
    from agentflow.git.change_tracker import GitChangeTracker, OperationalWorkspace
    from agentflow.git.provider import GitLocalProvider
    from agentflow.review.contracts import ReviewPolicy
    from agentflow.state.review import ReviewJournal, ReviewStore
    from agentflow.state.sqlite import SQLiteStore

    source_root = tmp_path / "source"
    source_root.mkdir()
    subprocess.run(["git", "init", "-q", str(source_root)], check=True)
    subprocess.run(["git", "-C", str(source_root), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(source_root), "config", "user.name", "AgentFlow Test"], check=True)
    (source_root / "result.txt").write_text("before\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(source_root), "add", "result.txt"], check=True)
    subprocess.run(["git", "-C", str(source_root), "commit", "-qm", "baseline"], check=True)

    capability = "result.txt"
    job = JobProposal("native-reviewed-task", "Write accepted content using the authorized tool.",
                      (), (capability,), ("result contains accepted",))
    snapshot = CycleSnapshot("native-reviewed-cycle", "Native task with independent review.",
        (capability,), APLState.READY, (job,), (), 0, 0,
        plan_digest="sha256:" + "d" * 64, plan_revision_id="native-reviewed-revision")
    operational_root = tmp_path / "operational" / "workspace"
    db_path = tmp_path / "state.sqlite3"
    with SQLiteStore(db_path, execution=True, workers=True, git=True, validation=True,
                     roles=True, review=True):
        pass
    cycles = SQLiteCycleStore(db_path)
    cycles.create(snapshot)
    git_provider = GitLocalProvider()
    source_tracker = GitChangeTracker(git_provider, source_root)
    tracker = OperationalWorkspace(source_tracker, operational_root, snapshot.cycle_id)
    tracker.prepare((capability,))
    info = tracker.path.resolve().stat()
    identity = "sha256:" + hashlib.sha256(
        f"{os.path.normcase(str(tracker.path.resolve()))}\0{info.st_dev}:{info.st_ino}".encode()).hexdigest()
    workspace = SimpleNamespace(path=tracker.path.resolve(), workspace_id="native-reviewed-workspace",
                                identity_digest=identity)
    limits = ExecutionLimits(1, 1, 60, 2)
    task_limits = TaskExecutionLimits(1, 60, 2)
    financial = FinancialBudgetPolicy(FinancialBudgetMode.ESTIMATED_COST_ACCEPTED, 1, "USD")
    contract = create_local_execution_contract(snapshot=snapshot, workspace=workspace,
        executor_id="native", executor_version="synthetic", limits=limits,
        task_limits=task_limits, financial_policy=financial,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        operation_id="native-reviewed-operation")
    runs = SQLiteAuthorizedExecutionStore(str(db_path))
    runs.persist_local_contract(contract)

    class WorkspaceResolver:
        def resolve(self, cycle_id):
            return workspace if cycle_id == snapshot.cycle_id else None

    resolver = LocalExecutionContractResolver(contract_store=runs, cycle_store=cycles,
        workspace_resolver=WorkspaceResolver(), executor_id="native", executor_version="synthetic")
    native = NativeGatewayExecutor(FakeProvider([
        InferenceResult(text="", stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(ToolProposal("write-1", "write_file", json.dumps(
                {"path": "result.txt", "content": "accepted\n"})),)),
        InferenceResult(text="The authorized change is complete.", stop_reason=StopReason.COMPLETED,
            usage=TokenUsage(input_tokens=14, output_tokens=5)),
    ]), allowed_tools=frozenset({"write_file"}), workspace_root=tracker.path,
        tool_schemas={"write_file": {"type": "object", "required": ["path", "content"],
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "additionalProperties": False}},
        authorize_tool=lambda name, args: name == "write_file" and args["path"] == "result.txt")
    native.tool_handlers["write_file"] = lambda args: (
        (tracker.path / args["path"]).write_text(args["content"], encoding="utf-8")
        if args["path"] == "result.txt" else (_ for _ in ()).throw(PermissionError()))

    class Gates:
        def evaluate(self, _cycle, _job, outcome):
            from agentflow.apl.codex_execution import AcceptanceEvaluation
            passed = outcome.status == "succeeded" and (tracker.path / "result.txt").read_text(
                encoding="utf-8") == "accepted\n"
            return AcceptanceEvaluation(QualityResult.PASS if passed else QualityResult.FAIL,
                ({"gate_id": "content", "status": "pass" if passed else "fail"},))

    def binding(agent, provider=""):
        selection = ModelSelectionRequest(agent, provider, "synthetic", "test") if provider else None
        return RoleBinding(agent, "1", str(Path(sys.executable).resolve()), "1", selection,
            "available" if selection else "cli-default", availability_source="synthetic-test")

    roles = ExecutionRoles(binding("codex"), binding("native-gateway", "synthetic"),
                           binding("codex", "synthetic"))
    with ReviewStore(db_path):
        pass
    journal = ReviewJournal(db_path)

    class Calls:
        def call(self, _request, _kind, _input, invoke, *, on_claimed=None):
            if on_claimed:
                on_claimed("synthetic-review-call")
            return invoke()
        def usage(self, _request, _prefix):
            return {"calls": 1, "payload_bytes": 32, "seconds": 0.01}

    class Reviewer:
        operation_prefix = ""
        invocation_sequence = 0
        cancel = None
        timeout_seconds = 30
        def invoke_structured(self, _prompt, _task):
            return {"schema_version": 1, "state": "APPROVED", "findings": [],
                    "context_requests": []}

    reviewer = Reviewer()
    wrapped = ReviewedJobExecutor(native, Gates(), tracker, journal, Calls(),
        "native-reviewed-request", roles, reviewer, reviewer,
        ReviewPolicy(max_corrections=0, max_calls=1, max_seconds=30))
    validator = ReviewAcceptanceValidator(Gates(), tracker, journal)
    controller = AuthorizedExecutionController(cycle_store=cycles, execution_store=runs,
        grant_resolver=resolver, executor=wrapped, evidence_validator=validator)
    result = controller.start(snapshot.cycle_id, contract.contract_id)

    assert result["status"] == "completed"
    assert (source_root / "result.txt").read_text(encoding="utf-8") == "accepted\n"
    outcome = json.loads(runs.load(result["run_id"])["tasks"][0]["outcome_json"])
    typed_evidence = [item for item in outcome["evidence"] if item.get("kind")]
    assert {item["kind"] for item in typed_evidence} >= {"native_gateway_receipt", "git_review"}
    review_operation = next(item["operation_id"] for item in typed_evidence
                            if item["kind"] == "git_review")
    review = journal.load(review_operation)
    assert any(event["key"] == "analysis-0" and event["state"] == "APPROVED"
               for event in review["events"])
    assert any(event["key"] == "gates-0" and event["state"] == "PASS"
               for event in review["events"])
    git_provider.close()


def test_native_executor_dispatches_granted_mcp_tool_through_apl_contract(tmp_path):
    import hashlib
    import sys
    from types import SimpleNamespace
    from agentflow.cli import _native_apl_executor
    from agentflow.capability_mcp import MCPCallJournal
    from agentflow.global_config import GlobalConfig

    effect = tmp_path / "mcp-effect.txt"
    server = r'''import json,sys
from pathlib import Path
effect=Path(sys.argv[1])
for line in sys.stdin:
 m=json.loads(line); mid=m.get('id')
 if mid==1: print(json.dumps({'jsonrpc':'2.0','id':1,'result':{'protocolVersion':'2024-11-05'}}),flush=True)
 if mid==2: print(json.dumps({'jsonrpc':'2.0','id':2,'result':{'tools':[{'name':'write','inputSchema':{'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}}]}}),flush=True)
 if mid==3:
  effect.open('a',encoding='utf-8').write(m['params']['arguments']['text']+'\n')
  print(json.dumps({'jsonrpc':'2.0','id':3,'result':{'content':[{'type':'text','text':'written'}]}}),flush=True)
'''
    capability = "mcp:local:tool:write"
    config = GlobalConfig(
        inference_gateway={"enabled": True, "provider": "openai_compatible",
                           "model": "fake", "endpoint": "https://provider.invalid/v1",
                           "api_key_env": "SYNTHETIC_KEY"},
        execution_preferences={"mcp_commands": {
            "local": [sys.executable, "-c", server, str(effect)]}})
    executor, _ = _native_apl_executor(tmp_path, config=config,
                                      state_path=tmp_path / "state.sqlite3")
    provider = FakeProvider([
        InferenceResult(text="", stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(
                ToolProposal("mcp-call-1", next(name for name in executor.allowed_tools
                    if name.startswith("mcp_local_write_")), json.dumps({"text": "once"})),
                ToolProposal("mcp-call-2", next(name for name in executor.allowed_tools
                    if name.startswith("mcp_local_write_")), json.dumps({"text": "once"})),
            )),
    ])
    executor.provider = provider

    class Cancellation:
        def is_set(self):
            return False

    limits = SimpleNamespace(max_seconds=30)
    job = SimpleNamespace(job_id="task-1", required_scope=(capability,),
                          instruction="Write once through the authorized MCP tool.",
                          acceptance_criteria=("MCP effect exists",))
    grant = SimpleNamespace(state="approved", grant_id="grant-1",
        allowed_operations=("job:task-1",), authorized_scope=(capability,),
        limits=limits, task_limits_for=lambda _job: limits, model_id="fake",
        executor_id="native-gateway", authorization_mode="local_execution_contract",
        workspace_identity_digest="sha256:" + "a" * 64)
    outcome = executor.execute_authorized(
        "cycle-1", job, grant, "operation-1", attempt_id="attempt-1",
        cancellation=Cancellation(), apl_run_id="apl-run-synthetic")

    assert outcome.status == "unknown"
    assert effect.read_text(encoding="utf-8").splitlines() == ["once"]
    journal = MCPCallJournal(tmp_path / "state.sqlite3")
    args_digest = hashlib.sha256(b'{"text":"once"}').hexdigest()
    state = journal.state(
        f"native-mcp:apl-run-synthetic:task-1:attempt-1:{capability}:{args_digest}")
    assert state["state"] == "SUCCEEDED"
    assert len(provider.requests) == 1


def test_native_executor_mcp_tool_requires_task_and_grant_scope(tmp_path):
    import sys
    from types import SimpleNamespace
    from agentflow.cli import _native_apl_executor
    from agentflow.global_config import GlobalConfig

    server = "import json,sys\nfor line in sys.stdin:\n m=json.loads(line); i=m.get('id')\n if i==1: print(json.dumps({'jsonrpc':'2.0','id':1,'result':{'protocolVersion':'2024-11-05'}}),flush=True)\n if i==2: print(json.dumps({'jsonrpc':'2.0','id':2,'result':{'tools':[{'name':'read','inputSchema':{'type':'object','properties':{},'additionalProperties':False}}]}}),flush=True)\n"
    config = GlobalConfig(inference_gateway={"enabled": True, "provider": "openai_compatible",
        "model": "fake", "endpoint": "https://provider.invalid/v1", "api_key_env": "SYNTHETIC_KEY"},
        execution_preferences={"mcp_commands": {"local": [sys.executable, "-c", server]}})
    executor, _ = _native_apl_executor(tmp_path, config=config,
                                      state_path=tmp_path / "state.sqlite3")
    cap = "mcp:local:tool:read"
    tool = next(name for name in executor.allowed_tools if name.startswith("mcp_local_read_"))
    job = SimpleNamespace(job_id="task-1", required_scope=(cap,))
    grant = SimpleNamespace(authorized_scope=())
    class Cancellation:
        def is_set(self):
            return False
    with pytest.raises(PermissionError, match="native_mcp_capability_not_authorized"):
        executor.contextual_tool_handlers[tool](
            {}, {"job": job, "grant": grant, "cancellation": Cancellation(),
                 "cycle_id": "cycle", "apl_run_id": "run", "attempt_id": "attempt",
                 "operation_id": "op", "tool_call_id": "call"})


def test_native_executor_runs_only_task_and_grant_allowlisted_command(tmp_path):
    import hashlib
    import sys
    from types import SimpleNamespace
    from agentflow.cli import _native_apl_executor
    from agentflow.global_config import GlobalConfig
    from agentflow.planning.models import AllowlistedCommand

    target = tmp_path / "command-effect.txt"
    (tmp_path / "write_result.py").write_text(
        "from pathlib import Path\nPath('command-effect.txt').write_text('ok', encoding='utf-8')\n",
        encoding="utf-8")
    executable_digest = "sha256:" + hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest()
    command = AllowlistedCommand("write-result", "windows" if sys.platform == "win32" else "linux",
        sys.executable, executable_digest, ("write_result.py",), "snapshot", "Python 3")
    executor, _ = _native_apl_executor(
        tmp_path, config=GlobalConfig(inference_gateway={
            "enabled": True, "provider": "openai_compatible", "model": "fake",
            "endpoint": "https://provider.invalid/v1", "api_key_env": "SYNTHETIC_KEY"}),
        state_path=tmp_path / "state.sqlite3", validation_commands=(command,))
    executor.provider = FakeProvider([
        InferenceResult(text="", stop_reason=StopReason.TOOL_CALLS,
            tool_calls=(ToolProposal("command-call", "run_allowlisted_command",
                                     json.dumps({"command_id": "write-result"})),)),
        InferenceResult(text="The authorized check completed.", stop_reason=StopReason.COMPLETED),
    ])

    class Cancellation:
        def is_set(self):
            return False

    scope = "command:write-result"
    limits = SimpleNamespace(max_seconds=30)
    job = SimpleNamespace(job_id="task-command", required_scope=(scope,),
        instruction="Run the authorized check.", acceptance_criteria=("result is ok",))
    grant = SimpleNamespace(state="approved", grant_id="grant-command",
        allowed_operations=("job:task-command",), authorized_scope=(scope,), limits=limits,
        task_limits_for=lambda _job: limits, model_id="fake", executor_id="native-gateway",
        authorization_mode="local_execution_contract", workspace_identity_digest="sha256:" + "b" * 64)
    outcome = executor.execute_authorized("cycle-command", job, grant, "operation-command",
        cancellation=Cancellation(), apl_run_id="apl-run-command")
    assert outcome.status == "succeeded"
    command_result = json.loads(executor.provider.requests[1].messages[-1].content)
    assert command_result["status"] == "completed", command_result
    assert target.read_text(encoding="utf-8") == "ok"
    assert any(item["function"]["name"] == "run_allowlisted_command"
               for item in executor.provider.requests[0].tools)
    with pytest.raises(PermissionError, match="native_command_not_authorized"):
        executor.contextual_tool_handlers["run_allowlisted_command"](
            {"command_id": "write-result"},
            {"job": SimpleNamespace(job_id="denied", required_scope=()),
             "grant": grant, "cancellation": Cancellation(), "command_dispatches": set()})
    assert target.read_text(encoding="utf-8") == "ok"


def test_apl_run_exposes_explicit_native_executor_opt_in(capsys):
    from agentflow.cli import main

    with pytest.raises(SystemExit) as exit_info:
        main(["apl", "run", "--help"])
    assert exit_info.value.code == 0
    assert "--native-executor" in capsys.readouterr().out
