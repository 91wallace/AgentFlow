"""Capability inventory and selection over existing agent discovery contracts.

Selection is advisory. Execution authorization remains with APL and adapters.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import threading
import time
from typing import Callable, Iterable, Mapping, TypeVar

from .agents.discovery import AgentDiscovery

T = TypeVar("T")


@dataclass(frozen=True)
class Capability:
    capability_id: str
    kind: str
    purpose: str
    source: str
    provider: str
    availability: str
    compatible_agents: tuple[str, ...] = ()
    required_scope: tuple[str, ...] = ()
    requirements: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()
    version: str = ""
    evidence: str = "declared"

    def __post_init__(self) -> None:
        if not self.capability_id or not self.kind or self.availability not in {
            "available", "unavailable", "unknown"
        } or self.evidence not in {"declared", "discovered", "verified"}:
            raise ValueError("invalid capability descriptor")


@dataclass(frozen=True)
class CapabilitySelection:
    selected: tuple[Capability, ...]
    missing: tuple[str, ...]
    # APL checks actual authority at the point of use; this is never a grant.
    authorized: bool = False


class CapabilityRouter:
    def __init__(self, capabilities: Iterable[Capability] = (), *,
                 mcp_commands: Mapping[str, tuple[str, ...]] | None = None,
                 mcp_schemas: Mapping[tuple[str, str], dict] | None = None) -> None:
        entries = tuple(capabilities)
        if len({entry.capability_id for entry in entries}) != len(entries):
            raise ValueError("duplicate capability id")
        self._catalog = {entry.capability_id: entry for entry in entries}
        self._mcp_commands = dict(mcp_commands or {})
        self._mcp_schemas = dict(mcp_schemas or {})

    @classmethod
    def discover(
        cls,
        reports: Iterable[AgentDiscovery],
        *,
        skill_paths: Iterable[Path] = (),
        mcp_servers: Iterable[str] = (),
        mcp_commands: Mapping[str, tuple[str, ...]] | None = None,
        external_tools: Iterable[str] = (),
        additional_capabilities: Iterable[Capability] = (),
    ) -> CapabilityRouter:
        entries: list[Capability] = list(additional_capabilities)
        for report in reports:
            agent = report.descriptor.adapter_id
            available = "available" if report.availability.status == "available" else "unavailable"
            entries.append(Capability(
                f"agent:{agent}", "agent", "Execute tasks through the registered adapter",
                "agent_registry", agent, available, (agent,),
                version=report.descriptor.implementation_version,
                evidence="discovered" if available == "available" else "declared"))
            for model in report.models:
                entries.append(Capability(
                    f"model:{model.provider_id}:{model.model_id}", "model",
                    "Model listed by the installed provider CLI", model.source,
                    model.provider_id, model.availability, (agent,),
                    restrictions=(f"revision:{model.revision}",
                                  "context_tokens:unknown" if model.context_tokens is None
                                  else f"context_tokens:{model.context_tokens}"),
                    evidence="discovered"))
            if report.capabilities is not None:
                feature_states = {"task_initialization": report.capabilities.task_initialization,
                                  "agent_session_tracking": report.capabilities.agent_session_tracking,
                                  "agent_session_cancellation": report.capabilities.agent_session_cancellation,
                                  "agent_session_recovery": report.capabilities.agent_session_recovery}
                for field, value in feature_states.items():
                    if value is True or value == "supported":
                        entries.append(Capability(
                            f"agent:{agent}:{field}", "agent_feature", field,
                            report.capabilities_source, agent, available, (agent,),
                            restrictions=(f"reported_state:{value}",),
                            version=report.descriptor.implementation_version,
                            evidence="declared"))
        for path in skill_paths:
            candidate = Path(path)
            if candidate.name == "SKILL.md":
                entries.append(Capability(f"skill:{candidate.parent.name}", "skill", candidate.parent.name,
                                          str(candidate.resolve()), "local", "unknown",
                                          evidence="declared"))
        commands = mcp_commands or {}
        for server in mcp_servers:
            entries.append(Capability(f"mcp:{server}", "mcp_server", server,
                                      "configuration", server, "unknown", evidence="declared"))
        for tool in external_tools:
            entries.append(Capability(f"external:{tool}", "external_tool", tool,
                                      "configuration", tool, "unknown", evidence="declared"))
        return cls(entries, mcp_commands=commands)

    def catalog(self) -> tuple[Capability, ...]:
        return tuple(self._catalog[key] for key in sorted(self._catalog))

    def refresh(self) -> CapabilityRouter:
        """Recheck local sources; preserve descriptors for unavailable entries."""
        refreshed = []
        mcp_tools = {server: _probe_mcp(command) for server, command in self._mcp_commands.items()}
        for entry in self.catalog():
            if entry.kind == "skill":
                path = Path(entry.source)
                try:
                    available = (path.is_file() and path.name == "SKILL.md"
                                 and bool(path.read_text(encoding="utf-8-sig").strip()))
                except (OSError, UnicodeError):
                    available = False
                refreshed.append(Capability(**{**vars(entry), "availability": "available" if available else "unavailable",
                                               "evidence": "verified" if available else "discovered"}))
            elif entry.kind == "external_tool":
                executable = shutil.which(entry.provider)
                refreshed.append(Capability(**{**vars(entry), "availability": "available" if executable else "unavailable",
                                               "evidence": "verified" if executable else "declared"}))
            elif entry.kind == "mcp_server":
                tools = mcp_tools.get(entry.provider)
                refreshed.append(Capability(**{**vars(entry),
                                               "availability": "available" if tools is not None else "unavailable" if entry.provider in self._mcp_commands else "unknown",
                                               "evidence": "verified" if tools is not None else "declared"}))
            elif entry.kind == "mcp_tool":
                tools = mcp_tools.get(entry.provider)
                if tools is not None and entry.purpose in tools:
                    refreshed.append(entry)
                else:
                    refreshed.append(Capability(**{**vars(entry), "availability": "unavailable"}))
            else:
                refreshed.append(entry)
        for server, tools in mcp_tools.items():
            if tools is not None:
                for tool in tools:
                    key = f"mcp:{server}:tool:{tool}"
                    if not any(entry.capability_id == key for entry in refreshed):
                        refreshed.append(Capability(key, "mcp_tool", tool, "mcp.tools/list", server,
                                                    "available", evidence="verified"))
        schemas = {(server, tool): schema for server, tools in mcp_tools.items()
                   if tools is not None for tool, schema in tools.items()}
        return CapabilityRouter(refreshed, mcp_commands=self._mcp_commands, mcp_schemas=schemas)

    def select(self, required: Iterable[str], *, agent_id: str,
               allowed_scope: Iterable[str] = ()) -> CapabilitySelection:
        allowed = set(allowed_scope)
        selected: list[Capability] = []
        missing: list[str] = []
        for key in dict.fromkeys(required):
            entry = self._catalog.get(key)
            if (entry is None or entry.availability != "available"
                    or (entry.compatible_agents and agent_id not in entry.compatible_agents)
                    or not set(entry.required_scope) <= allowed):
                missing.append(key)
            else:
                selected.append(entry)
        return CapabilitySelection(tuple(selected), tuple(missing))

    def select_for_task(self, required: Iterable[str], *, agent_id: str,
                        allowed_scope: Iterable[str], run_id: str, task_id: str,
                        event_bus: object) -> CapabilitySelection:
        """Record an advisory decision in the existing live event journal."""
        selection = self.select(required, agent_id=agent_id, allowed_scope=allowed_scope)
        event_bus.emit(run_id, "capability_selection", task_id=task_id,
                       payload={"agent": agent_id,
                                "selected": [item.capability_id for item in selection.selected],
                                "missing": list(selection.missing), "authorized": False})
        return selection


class MCPBeforeCallError(RuntimeError):
    pass


class MCPAfterCallError(RuntimeError):
    pass


def _mcp_exchange(command: tuple[str, ...], *, timeout: float = 5,
                  tool: str | None = None, arguments: dict | None = None) -> tuple[dict[str, dict], dict | None]:
    """Perform ordered MCP stdio requests; never send a tool call before initialization."""
    if not command or not command[0]:
        raise MCPBeforeCallError("mcp_command_missing")
    sent_call = False
    process = None
    try:
        process = subprocess.Popen(list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, bufsize=1)
        replies: Queue[str | None] = Queue()

        def read_stdout() -> None:
            assert process is not None and process.stdout is not None
            for line in process.stdout:
                replies.put(line)
            replies.put(None)

        threading.Thread(target=read_stdout, daemon=True).start()
        deadline = time.monotonic() + timeout

        def send(message: dict) -> None:
            assert process is not None and process.stdin is not None
            process.stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
            process.stdin.flush()

        def receive(message_id: int) -> dict:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("mcp_response_timeout")
                try:
                    line = replies.get(timeout=remaining)
                except Empty as exc:
                    raise TimeoutError("mcp_response_timeout") from exc
                if line is None:
                    raise EOFError("mcp_server_closed")
                response = json.loads(line)
                if isinstance(response, dict) and response.get("id") == message_id:
                    return response

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "agentflow", "version": "0.1"}}})
        init = receive(1)
        if (not isinstance(init.get("result", {}).get("protocolVersion"), str)
                or "error" in init):
            raise ValueError("mcp_initialize_invalid")
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listing = receive(2)
        if not isinstance(listing.get("result", {}).get("tools"), list):
            raise ValueError("mcp_tools_invalid")
        tools = listing["result"]["tools"]
        if any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
               or not isinstance(item.get("inputSchema", {}), dict) for item in tools):
            raise ValueError("mcp_tools_invalid")
        names = [item["name"] for item in tools]
        if len(set(names)) != len(names):
            raise ValueError("mcp_duplicate_tool")
        catalog = {item["name"]: item.get("inputSchema", {}) for item in tools}
        if tool is None:
            return catalog, None
        if tool not in catalog:
            raise ValueError("mcp_tool_removed")
        send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
              "params": {"name": tool, "arguments": arguments or {}}})
        sent_call = True
        return catalog, receive(3)
    except (OSError, ValueError, KeyError, TypeError, EOFError, TimeoutError) as exc:
        error = MCPAfterCallError if sent_call else MCPBeforeCallError
        raise error(type(exc).__name__) from exc
    finally:
        if process is not None:
            if process.stdin:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _probe_mcp(command: tuple[str, ...]) -> dict[str, dict] | None:
    try:
        return _mcp_exchange(command)[0]
    except MCPBeforeCallError:
        return None

class CapabilitySession:
    """Gate for tools dispatched by AgentFlow; the APL check is supplied by the caller."""

    def __init__(self, router: CapabilityRouter, *, run_id: str, task_id: str,
                 agent_id: str, allowed_scope: Iterable[str], event_bus: object,
                 authorization_check: Callable[[str], bool]) -> None:
        self.router = router
        self.run_id = run_id
        self.task_id = task_id
        self.agent_id = agent_id
        self.allowed_scope = tuple(allowed_scope)
        self.event_bus = event_bus
        self.authorization_check = authorization_check
        self.selected: set[str] = set()
        self.revoked: set[str] = set()

    def request(self, capability_id: str) -> bool:
        selection = self.router.refresh().select([capability_id], agent_id=self.agent_id,
                                                 allowed_scope=self.allowed_scope)
        permitted = bool(selection.selected) and capability_id not in self.revoked
        if permitted:
            permitted = self.authorization_check(capability_id)
        if permitted:
            self.selected.add(capability_id)
        self.event_bus.emit(self.run_id, "capability_request", task_id=self.task_id,
                            payload={"agent": self.agent_id, "capability_id": capability_id,
                                     "authorized": permitted,
                                     "reason": "allowed" if permitted else "unavailable_or_outside_scope"})
        return permitted

    def revoke(self, capability_id: str) -> None:
        self.revoked.add(capability_id)
        self.selected.discard(capability_id)
        self.event_bus.emit(self.run_id, "capability_revoked", task_id=self.task_id,
                            payload={"agent": self.agent_id, "capability_id": capability_id})

    def use(self, capability_id: str, action: Callable[[], T]) -> T:
        if capability_id not in self.selected or capability_id in self.revoked:
            raise PermissionError("capability_not_selected")
        current = self.router.refresh().select([capability_id], agent_id=self.agent_id,
                                               allowed_scope=self.allowed_scope)
        if not current.selected:
            self.event_bus.emit(self.run_id, "capability_unavailable", task_id=self.task_id,
                                payload={"agent": self.agent_id, "capability_id": capability_id})
            raise PermissionError("capability_unavailable")
        if not self.authorization_check(capability_id):
            self.event_bus.emit(self.run_id, "capability_denied", task_id=self.task_id,
                                payload={"agent": self.agent_id, "capability_id": capability_id})
            raise PermissionError("capability_authorization_revoked")
        return action()


class APLCapabilityAuthority:
    """Read an existing APL run binding at every controlled tool use."""

    def __init__(self, store: object, router: CapabilityRouter, run_id: str) -> None:
        self.store = store
        self.router = router
        self.run_id = run_id

    def scope(self) -> tuple[str, ...]:
        state = self.store.load(self.run_id)
        binding = json.loads(state["binding_json"])
        return tuple(binding["authorized_scope"])

    def allows(self, task_id: str, agent_id: str, capability_id: str) -> bool:
        try:
            state = self.store.load(self.run_id)
            binding = json.loads(state["binding_json"])
            expiry = datetime.fromisoformat(binding["expires_at"].replace("Z", "+00:00"))
            entry = self.router.refresh()._catalog.get(capability_id)
            task = next(item for item in state["tasks"] if item["job_id"] == task_id)
            return bool(
                state["status"] == "running"
                and task["status"] in {"reserved", "running"}
                and f"job:{task_id}" in binding["allowed_operations"]
                and expiry > datetime.now(timezone.utc)
                and entry is not None and entry.availability == "available"
                and set(entry.required_scope) <= set(binding["authorized_scope"])
                and (not binding.get("executor_id") or binding["executor_id"] == agent_id)
            )
        except (KeyError, ValueError, StopIteration, TypeError):
            return False
