from agentflow.cli import main
from agentflow.interactive_session import (
    _configure_windows_console_utf8,
    run_interactive_session,
    watch_checklist,
    watch_managed_execution,
)


def test_windows_console_utf8_configures_code_pages_and_python_streams(monkeypatch):
    import sys

    class Stream:
        def __init__(self):
            self.encoding = "cp1252"

        def isatty(self):
            return True

        def reconfigure(self, *, encoding):
            self.encoding = encoding

    streams = [Stream(), Stream(), Stream()]
    monkeypatch.setattr("agentflow.interactive_session.sys.platform", "win32")
    for name, stream in zip(("stdin", "stdout", "stderr"), streams):
        monkeypatch.setattr(sys, name, stream)
    calls = []

    class Kernel:
        GetConsoleCP = lambda self: 1252
        GetConsoleOutputCP = lambda self: 1252
        SetConsoleCP = lambda self, value: calls.append(("input", value)) or 1
        SetConsoleOutputCP = lambda self, value: calls.append(("output", value)) or 1

    class Windll:
        kernel32 = Kernel()

    import ctypes
    monkeypatch.setattr(ctypes, "windll", Windll(), raising=False)
    assert _configure_windows_console_utf8() is True
    assert calls == [("input", 65001), ("output", 65001)]
    assert [stream.encoding for stream in streams] == ["utf-8"] * 3


def test_redirected_streams_do_not_configure_windows_console(monkeypatch):
    import sys

    class Stream:
        def isatty(self):
            return False

        def reconfigure(self, **_kwargs):
            raise AssertionError("redirected stream must be preserved")

    monkeypatch.setattr("agentflow.interactive_session.sys.platform", "win32")
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, Stream())
    assert _configure_windows_console_utf8() is False


def test_non_windows_session_does_not_reconfigure_streams(monkeypatch):
    import sys

    class Stream:
        def isatty(self):
            return True

        def reconfigure(self, **_kwargs):
            raise AssertionError("non-Windows stream must be preserved")

    monkeypatch.setattr("agentflow.interactive_session.sys.platform", "linux")
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, Stream())
    assert _configure_windows_console_utf8() is False


def test_no_arguments_enters_interactive_loop_and_routes_existing_commands(
        tmp_path, monkeypatch):
    from test_foundation import git_repo
    from agentflow.global_config import default_global_config, save_global_config

    root = git_repo(tmp_path / "project")
    monkeypatch.setenv("AGENTFLOW_GLOBAL_CONFIG", str(tmp_path / "global.toml"))
    save_global_config(default_global_config())
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda registry, **kwargs: ())
    monkeypatch.setattr("agentflow.interactive_session.latest_run_id", lambda _root: "run-1")
    monkeypatch.setattr("agentflow.interactive_session.show_checklist",
                        lambda _root, _run_id, *, output_fn: output_fn("LEC snapshot"))
    prompts = iter([
        "/help", "/model executor codex", "/config", "/agents", "/status",
        "/tasks", "/resume", "/pause", "/cancel", "short implementation", "/exit",
    ])
    output = []
    routed = []
    assert run_interactive_session(root, input_fn=lambda _prompt: next(prompts),
                                   output_fn=output.append, dispatch=lambda args: routed.append(args) or 0) == 0
    assert any("/help" in line for line in output)
    assert any("orchestrator=codex" in line for line in output)
    assert routed[:7] == [
        ["config", "set", "--worker-agent", "codex"],
        ["config", "show"],
        ["agents", "--path", str(root.resolve())],
        ["apl", "run-status", "--path", str(root.resolve()), "--run-id", "run-1"],
        ["apl", "run-resume", "--managed", "--path", str(root.resolve()), "--run-id", "run-1"],
        ["apl", "run-pause", "--path", str(root.resolve()), "--run-id", "run-1"],
        ["apl", "run-cancel", "--path", str(root.resolve()), "--run-id", "run-1"],
    ]
    assert "LEC snapshot" in output
    assert routed[7][:2] == ["run", "short implementation"]
    assert routed[7][2:4] == ["--path", str(root.resolve())]
    assert routed[7][4] == "--operation-id" and routed[7][-1] == "--managed"


def test_main_without_arguments_starts_session_in_current_workspace(monkeypatch, tmp_path):
    calls = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("agentflow.interactive_session.run_interactive_session",
                        lambda root, dispatch: calls.append((root, dispatch)) or 0)
    assert main([]) == 0
    assert calls[0][0] == tmp_path
    assert calls[0][1] is main


def test_metrics_command_uses_persisted_live_event_bus(tmp_path, monkeypatch):
    from test_foundation import git_repo
    from agentflow.global_config import default_global_config, save_global_config

    root = git_repo(tmp_path / "project")
    monkeypatch.setenv("AGENTFLOW_GLOBAL_CONFIG", str(tmp_path / "global.toml"))
    save_global_config(default_global_config())
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda registry, **kwargs: ())
    monkeypatch.setattr("agentflow.interactive_session.latest_run_id", lambda _root: "run-metrics")
    prompts = iter(["/metrics", "/exit"])
    output = []
    assert run_interactive_session(root, input_fn=lambda _prompt: next(prompts),
                                   output_fn=output.append, dispatch=lambda _args: 0) == 0
    assert any("Métricas run-metrics" in line for line in output)
    assert any("indisponível" in line for line in output)


def test_session_reports_non_git_directory_without_traceback(tmp_path, monkeypatch):
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must stop before discovery")))
    output = []
    assert run_interactive_session(tmp_path, dispatch=lambda _args: 0,
                                   input_fn=lambda _prompt: "/exit",
                                   output_fn=output.append) == 2
    assert any("workspace Git válido" in line for line in output)


def test_active_run_accepts_pause_and_cancel_commands(tmp_path, monkeypatch):
    import threading
    from test_foundation import git_repo

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda registry, **kwargs: ())
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr("agentflow.interactive_session.latest_run_id",
                        lambda _root: "run-new" if started.is_set() else "run-old")
    monkeypatch.setattr("agentflow.interactive_session._run_for_operation",
                        lambda _root, _operation_id: "run-new" if started.is_set() else None)
    prompts = iter(["make a change", "/pause", "/cancel", "/exit"])
    calls = []

    def dispatch(args):
        calls.append(args)
        if args[0] == "run":
            started.set()
            release.wait(timeout=3)
        elif args[1:2] == ["run-cancel"]:
            release.set()
        return 0

    assert run_interactive_session(root, dispatch=dispatch,
                                   input_fn=lambda _prompt: next(prompts),
                                   output_fn=lambda _line: None) == 0
    assert calls[0][:2] == ["run", "make a change"]
    assert calls[0][-1] == "--managed"
    assert calls[1:3] == [
        ["apl", "run-pause", "--path", str(root.resolve()), "--run-id", "run-new"],
        ["apl", "run-cancel", "--path", str(root.resolve()), "--run-id", "run-new"],
    ]


def test_model_command_configures_reviewer_through_global_config(tmp_path, monkeypatch):
    from test_foundation import git_repo

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda registry, **kwargs: ())
    prompts = iter(["/model reviewer codex openai gpt-test", "/exit"])
    calls = []
    assert run_interactive_session(root, input_fn=lambda _prompt: next(prompts),
                                   output_fn=lambda _text: None,
                                   dispatch=lambda args: calls.append(args) or 0) == 0
    assert calls == [["config", "set", "--adversarial", "on", "--adversarial-agent", "codex",
                      "--adversarial-provider", "openai", "--adversarial-model", "gpt-test"]]


def test_config_set_persists_reviewer_model(tmp_path, monkeypatch):
    from agentflow.global_config import load_global_config

    path = tmp_path / "global.toml"
    monkeypatch.setenv("AGENTFLOW_GLOBAL_CONFIG", str(path))
    assert main(["config", "set", "--adversarial", "on", "--adversarial-agent", "codex",
                 "--adversarial-provider", "openai", "--adversarial-model", "gpt-test"]) == 0
    config = load_global_config(path)
    assert config.adversarial_enabled
    assert (config.adversarial.agent, config.adversarial.provider,
            config.adversarial.model) == ("codex", "openai", "gpt-test")


def test_managed_objective_run_uses_worker_wrapper_without_apl_namespace(tmp_path, monkeypatch, capsys):
    captured = []
    monkeypatch.setattr("agentflow.worker.launch",
                        lambda path, args, *, operation_id: captured.append(
                            (path, args, operation_id)) or {"worker_id": "worker-test"})
    assert main(["run", "small objective", "--path", str(tmp_path),
                 "--operation-id", "tui-operation", "--managed"]) == 0
    assert captured == [(tmp_path, ["run", "small objective", "--path", str(tmp_path),
                                   "--operation-id", "tui-operation"], "tui-operation")]
    assert '"event": "managed_run_queued"' in capsys.readouterr().out


def test_watch_checklist_prints_incremental_persisted_view(monkeypatch, tmp_path):
    class Bus:
        def __init__(self, _path):
            self.calls = 0

        def checklist(self, run_id, **kwargs):
            self.calls += 1
            return {"run_id": run_id, "status": "completed", "completed": 1, "total": 1,
                    "tasks": [{"id": "task", "title": "small task", "status": "completed", "agent": "codex"}],
                    "activities": [{"type": "task.completed", "task_id": "task"}],
                    "next_seq": 0, "next_apl_event_id": 1}

    monkeypatch.setattr("agentflow.observability.LiveEventBus", Bus)
    output = []
    watch_checklist(tmp_path, "run-1", output_fn=output.append)
    assert output[0] == "\n[LEC 1/1] completed"
    assert "small task" in output[1]
    assert "task.completed" in output[2]


def test_bare_session_attaches_to_single_open_run_without_resuming(tmp_path, monkeypatch):
    from test_foundation import git_repo

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *_a, **_k: ())
    monkeypatch.setattr("agentflow.interactive_session.reconnectable_runs", lambda _root: [
        {"run_id": "same-run", "status": "running", "reason": "", "started_at": "now"}
    ])
    monkeypatch.setattr("agentflow.interactive_session._run_status", lambda _root, _id: "running")
    monkeypatch.setattr("agentflow.worker.inspect", lambda *_a: {
        "active": True, "run": {"run_id": "same-run", "state": "running"}
    })
    monkeypatch.setattr("agentflow.interactive_session.watch_checklist",
                        lambda *_a, **_k: None)
    calls = []
    prompts = iter(["/status", "/exit"])
    assert run_interactive_session(root, input_fn=lambda _p: next(prompts),
                                   output_fn=lambda _line: None,
                                   dispatch=lambda args: calls.append(args) or 0) == 0
    assert calls == [["apl", "run-status", "--path", str(root.resolve()), "--run-id", "same-run"]]


def test_multiple_open_runs_require_workspace_local_selection(tmp_path, monkeypatch):
    from test_foundation import git_repo

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *_a, **_k: ())
    monkeypatch.setattr("agentflow.interactive_session.reconnectable_runs", lambda _root: [
        {"run_id": "newer", "status": "running", "reason": "", "started_at": "2"},
        {"run_id": "older", "status": "ready", "reason": "", "started_at": "1"},
    ])
    monkeypatch.setattr("agentflow.interactive_session._run_status", lambda _root, _id: "ready")
    monkeypatch.setattr("agentflow.worker.inspect", lambda *_a: {
        "active": True, "run": {"run_id": "older", "state": "ready"}
    })
    monkeypatch.setattr("agentflow.interactive_session.watch_checklist",
                        lambda *_a, **_k: None)
    output, calls = [], []
    prompts = iter(["2", "/status", "/exit"])
    assert run_interactive_session(root, input_fn=lambda _p: next(prompts),
                                   output_fn=output.append,
                                   dispatch=lambda args: calls.append(args) or 0) == 0
    assert any("1. APL running — newer" in line for line in output)
    assert calls == [["apl", "run-status", "--path", str(root.resolve()), "--run-id", "older"]]


def test_inactive_run_recovery_is_delegated_to_managed_apl_ifr(tmp_path, monkeypatch):
    from test_foundation import git_repo
    from agentflow.apl import authorized_execution

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *_a, **_k: ())
    monkeypatch.setattr("agentflow.interactive_session.reconnectable_runs", lambda _root: [
        {"run_id": "recoverable", "status": "ready", "reason": "", "started_at": "now"}
    ])
    monkeypatch.setattr("agentflow.interactive_session._run_status", lambda _root, _id: "ready")
    monkeypatch.setattr("agentflow.worker.inspect", lambda *_a: None)
    monkeypatch.setattr("agentflow.interactive_session.watch_checklist",
                        lambda *_a, **_k: None)

    class Store:
        def __init__(self, *_a, **_k):
            pass

        def owner_is_active(self, _run_id):
            return False

    monkeypatch.setattr(authorized_execution, "SQLiteAuthorizedExecutionStore", Store)
    calls = []
    prompts = iter(["/exit"])
    assert run_interactive_session(root, input_fn=lambda _p: next(prompts),
                                   output_fn=lambda _line: None,
                                   dispatch=lambda args: calls.append(args) or 0) == 0
    assert calls == [["apl", "run-resume", "--managed", "--path", str(root.resolve()),
                      "--run-id", "recoverable"]]


def test_keyboard_interrupt_detaches_without_cancelling_run(tmp_path, monkeypatch):
    from test_foundation import git_repo

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *_a, **_k: ())
    monkeypatch.setattr("agentflow.interactive_session.reconnectable_runs", lambda _root: [
        {"run_id": "persistent", "status": "running", "reason": "", "started_at": "now"}
    ])
    monkeypatch.setattr("agentflow.interactive_session._run_status", lambda _root, _id: "running")
    monkeypatch.setattr("agentflow.worker.inspect", lambda *_a: {
        "active": True, "run": {"run_id": "persistent", "state": "running"}
    })
    monkeypatch.setattr("agentflow.interactive_session.watch_checklist",
                        lambda *_a, **_k: None)
    calls = []

    def interrupt(_prompt):
        raise KeyboardInterrupt

    assert run_interactive_session(root, dispatch=lambda args: calls.append(args) or 0,
                                   input_fn=interrupt, output_fn=lambda _line: None) == 0
    assert calls == []


def test_reconnectable_runs_reads_only_open_workspace_runs(tmp_path):
    import sqlite3
    from agentflow.interactive_session import reconnectable_runs

    state = tmp_path / ".agentflow" / "state.sqlite3"
    state.parent.mkdir()
    with sqlite3.connect(state) as db:
        db.execute("CREATE TABLE apl_authorized_runs "
                   "(run_id TEXT,status TEXT,reason TEXT,started_at TEXT,grant_id TEXT)")
        db.execute("CREATE TABLE apl_local_execution_contracts "
                   "(operation_id TEXT,contract_id TEXT)")
        db.execute("CREATE TABLE managed_worker_runs "
                   "(run_id TEXT,workspace_id TEXT,start_digest TEXT,state TEXT,created_at TEXT,updated_at TEXT)")
        db.executemany("INSERT INTO apl_authorized_runs VALUES(?,?,?,?,?)", [
            ("active", "running", "", "3", "grant-active"),
            ("queued", "ready", "", "2", "grant-queued"),
            ("done", "completed", "", "1", "grant-done"),
            ("blocked", "blocked", "ifr", "0", "grant-blocked"),
        ])
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   ("pending-operation", "workspace", "digest", "queued", "4", "4"))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   ("active-operation", "workspace", "digest", "queued", "3.5", "3.5"))
        db.execute("INSERT INTO apl_local_execution_contracts VALUES(?,?)",
                   ("active-operation", "grant-active"))
    assert [row["run_id"] for row in reconnectable_runs(tmp_path)] == [
        "pending-operation", "active", "queued"]


def test_bare_session_reconnects_to_queued_worker_operation(tmp_path, monkeypatch):
    from test_foundation import git_repo

    root = git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *_a, **_k: ())
    monkeypatch.setattr("agentflow.interactive_session.reconnectable_runs", lambda _root: [
        {"run_id": "pending-operation", "status": "queued", "reason": "",
         "started_at": "now", "source": "worker"}
    ])
    monkeypatch.setattr("agentflow.interactive_session._run_status", lambda _root, _id: None)
    monkeypatch.setattr("agentflow.worker.inspect", lambda *_a: {
        "active": True, "run": {"run_id": "pending-operation", "state": "queued"}
    })
    watched = []
    monkeypatch.setattr("agentflow.interactive_session.watch_managed_execution",
                        lambda _root, run_id, **_kwargs: watched.append(run_id))
    prompts = iter(["/exit"])
    output = []
    calls = []
    assert run_interactive_session(root, dispatch=lambda args: calls.append(args) or 0,
                                   input_fn=lambda _p: next(prompts),
                                   output_fn=output.append) == 0
    assert "pending-operation" in " ".join(output)
    assert watched == ["pending-operation"]
    assert calls == []


def test_managed_watcher_transfers_to_persisted_apl_checklist(tmp_path, monkeypatch):
    import threading

    class Bus:
        def __init__(self, _path):
            self.calls = 0

        def fetch_page(self, run_id, **_kwargs):
            assert run_id == "operation"
            self.calls += 1
            events = ([{"event_type": "worker_command_start_started", "task_id": ""}]
                      if self.calls == 1 else [])
            return {"events": events, "next_seq": self.calls}

    states = iter([
        {"active": True, "run": {"run_id": "operation", "state": "running"}},
        {"active": True, "run": {"run_id": "apl-run-same", "state": "running",
                                  "apl": {"status": "running"}}},
    ])
    monkeypatch.setattr("agentflow.observability.LiveEventBus", Bus)
    monkeypatch.setattr("agentflow.worker.inspect", lambda *_a: next(states))
    checklist = []
    monkeypatch.setattr("agentflow.interactive_session.watch_checklist",
                        lambda _root, run_id, **_kw: checklist.append(run_id))
    output = []
    watch_managed_execution(tmp_path, "operation", stop=threading.Event(),
                            output_fn=output.append, interval=0.1)
    assert any("worker_command_start_started" in line for line in output)
    assert "apl-run-same" in " ".join(output)
    assert checklist == ["apl-run-same"]
