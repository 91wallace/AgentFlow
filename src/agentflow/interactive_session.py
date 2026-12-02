"""Interactive shell over the existing CLI, APL runs, and LEC projection."""

from __future__ import annotations

from pathlib import Path
import shlex
import sqlite3
import sys
import threading
import time
from typing import Callable
import uuid


HELP = "/help /model [role agent [provider model]] /config [wizard] /agents /status /tasks /metrics [run-id] /resume [run-id] /pause /cancel /exit"
TERMINAL_RUN_STATES = {"blocked", "cancelled", "completed"}


def _configure_windows_console_utf8() -> bool:
    """Use UTF-8 only when all standard streams are attached to a Windows console."""
    if sys.platform != "win32" or any(
        not stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)
    ):
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        if not kernel32.GetConsoleCP() or not kernel32.GetConsoleOutputCP():
            return False
        if not kernel32.SetConsoleCP(65001) or not kernel32.SetConsoleOutputCP(65001):
            return False
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):
        return False
    return True


def _flush_print(value: str) -> None:
    print(value, flush=True)


def latest_run_id(root: Path) -> str | None:
    """Find the latest persisted APL run using a read-only SQLite connection."""
    path = root / ".agentflow" / "state.sqlite3"
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            row = db.execute(
                "SELECT run_id FROM apl_authorized_runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def reconnectable_runs(root: Path) -> list[dict[str, str]]:
    """Return open APL runs and detached Worker operations without mutating state."""
    path = root / ".agentflow" / "state.sqlite3"
    if not path.is_file():
        return []
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            try:
                rows = db.execute(
                "SELECT run_id,status,COALESCE(reason,''),started_at "
                "FROM apl_authorized_runs WHERE status IN ('ready','running') "
                "ORDER BY started_at DESC,run_id"
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
            apl_ids = {row[0] for row in rows}
            try:
                managed = db.execute(
                    "SELECT m.run_id,m.state,m.created_at FROM managed_worker_runs m "
                    "WHERE m.state IN ('queued','running') "
                    "AND m.run_id NOT IN (SELECT run_id FROM apl_authorized_runs) "
                    "AND NOT EXISTS (SELECT 1 FROM apl_local_execution_contracts c "
                    "JOIN apl_authorized_runs r ON r.grant_id=c.contract_id "
                    "WHERE c.operation_id=m.run_id) "
                    "ORDER BY m.created_at DESC,m.run_id"
                ).fetchall()
            except sqlite3.OperationalError:
                managed = []
    except sqlite3.Error:
        return []
    candidates = [dict(run_id=row[0], status=row[1], reason=row[2],
                       started_at=row[3], source="apl") for row in rows]
    candidates.extend(dict(run_id=row[0], status=row[1], reason="",
                           started_at=row[2], source="worker")
                      for row in managed if row[0] not in apl_ids)
    return sorted(candidates, key=lambda row: (row["started_at"], row["run_id"]), reverse=True)


def _run_for_operation(root: Path, operation_id: str) -> str | None:
    path = root / ".agentflow" / "state.sqlite3"
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            row = db.execute(
                "SELECT r.run_id FROM apl_authorized_runs r "
                "JOIN apl_local_execution_contracts c ON c.contract_id=r.grant_id "
                "WHERE c.operation_id=? ORDER BY r.started_at DESC LIMIT 1", (operation_id,)
            ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _run_status(root: Path, run_id: str) -> str | None:
    path = root / ".agentflow" / "state.sqlite3"
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            row = db.execute("SELECT status FROM apl_authorized_runs WHERE run_id=?", (run_id,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _managed_operation_state(root: Path, operation_id: str) -> str | None:
    path = root / ".agentflow" / "state.sqlite3"
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            row = db.execute(
                "SELECT state FROM managed_worker_runs WHERE run_id=? ORDER BY updated_at DESC LIMIT 1",
                (operation_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def watch_checklist(root: Path, run_id: str, *, stop: threading.Event | None = None,
                    output_fn: Callable[[str], None] = _flush_print,
                    interval: float = 0.5) -> None:
    """Print state changes from persisted LEC cursors without clearing the terminal."""
    from .observability import LiveEventBus

    bus = LiveEventBus(root / ".agentflow" / "state.sqlite3")
    seq = event_id = 0
    previous = None
    while True:
        view = bus.checklist(run_id, since_seq=seq, since_apl_event_id=event_id)
        seq, event_id = view["next_seq"], view["next_apl_event_id"]
        signature = (view["status"], view["completed"], view["total"],
                     tuple((task["id"], task["status"]) for task in view["tasks"]))
        if signature != previous:
            _render_checklist(view, output_fn, activities=False)
            previous = signature
        _render_activities(view["activities"], output_fn)
        if view["status"] in TERMINAL_RUN_STATES or (stop and stop.is_set()):
            return
        if stop:
            stop.wait(max(0.1, interval))
        else:
            time.sleep(max(0.1, interval))


def watch_managed_execution(root: Path, operation_id: str, *, stop: threading.Event,
                            output_fn: Callable[[str], None] = _flush_print,
                            interval: float = 0.5) -> None:
    """Follow a queued Worker operation until its APL run/checklist is persisted."""
    from . import worker
    from .observability import LiveEventBus

    bus = LiveEventBus(root / ".agentflow" / "state.sqlite3")
    seq = 0
    last_state = None
    while not stop.is_set():
        page = bus.fetch_page(operation_id, since_seq=seq, limit=100)
        seq = page["next_seq"]
        for event in page["events"]:
            output_fn(f"  · {event['event_type']}" +
                      (f" — {event['task_id']}" if event.get("task_id") else ""))
        state = worker.inspect(root, operation_id)
        run = state.get("run") if state else None
        if run and run.get("apl"):
            apl_run_id = run["run_id"]
            if apl_run_id != operation_id:
                output_fn(f"Run APL persistido: {apl_run_id}; operação {operation_id}.")
            watch_checklist(root, apl_run_id, stop=stop, output_fn=output_fn,
                            interval=interval)
            return
        operation_state = run.get("state") if run else None
        if operation_state != last_state and operation_state:
            output_fn(f"[Worker {operation_state}] operação {operation_id}")
            last_state = operation_state
        if operation_state in {"failed", "blocked", "cancelled", "completed"}:
            return
        if state and not state.get("active"):
            output_fn(f"Worker inativo para a operação {operation_id}; consulte o estado persistido.")
            return
        stop.wait(max(0.1, interval))


def _render_activities(activities: list[dict], output_fn: Callable[[str], None]) -> None:
    for activity in activities:
        if activity["type"] == "supervisor_managed_run_reconciled":
            continue
        output_fn(f"  · {activity['type']}" +
                  (f" — {activity['task_id']}" if activity.get("task_id") else ""))


def _render_checklist(view: dict, output_fn: Callable[[str], None], *,
                      activities: bool = True) -> None:
    output_fn(f"\n[LEC {view['completed']}/{view['total']}] {view['status']}")
    for task in view["tasks"]:
        output_fn(f"  {task['status']:>10}  {task['title']} ({task.get('agent') or 'sem agente'})")
    if activities:
        _render_activities(view["activities"], output_fn)


def show_checklist(root: Path, run_id: str, *,
                   output_fn: Callable[[str], None] = _flush_print) -> None:
    """Render one state-derived LEC snapshot without starting a polling loop."""
    from .observability import LiveEventBus

    _render_checklist(LiveEventBus(root / ".agentflow" / "state.sqlite3").checklist(run_id), output_fn)


def _dispatch_role_model(dispatch, root: Path, parts: list[str]) -> None:
    if len(parts) not in (2, 4):
        raise ValueError("uso: /model orchestrator|executor|reviewer agente [provider modelo]")
    role, agent = parts[:2]
    if role == "orchestrator":
        options = ["--orchestrator-agent", agent]
        if len(parts) == 4:
            options += ["--orchestrator-provider", parts[2], "--orchestrator-model", parts[3]]
    elif role in {"executor", "worker"}:
        options = ["--worker-agent", agent]
        if len(parts) == 4:
            options += ["--worker-provider", parts[2], "--worker-model", parts[3]]
    elif role == "reviewer":
        options = ["--adversarial", "on", "--adversarial-agent", agent]
        if len(parts) == 4:
            options += ["--adversarial-provider", parts[2], "--adversarial-model", parts[3]]
    else:
        raise ValueError("papel deve ser orchestrator, executor ou reviewer")
    dispatch(["config", "set", *options])


def run_interactive_session(root: Path, *, dispatch, input_fn=input,
                            output_fn=_flush_print) -> int:
    """Run a small interactive client; APL remains the only execution state."""
    _configure_windows_console_utf8()
    from .global_config import load_global_config
    from .init import InitError, repository_root

    try:
        root = repository_root(root.resolve())
        config = load_global_config()
    except (InitError, OSError, ValueError) as exc:
        output_fn(f"Não foi possível abrir a sessão AgentFlow: {exc}")
        output_fn("Inicialize ou escolha um workspace Git válido e tente novamente.")
        return 2
    output_fn(f"AgentFlow — {root}")
    if config is None:
        output_fn("Configuração global ausente; usando os padrões do AgentFlow.")
    else:
        output_fn(f"Configuração global: orchestrator={config.orchestrator.agent}; "
                  f"executor={config.worker_default.agent}")
    from .agents.discovery import discover_agents
    from .agents.factory import create_registry
    reports = discover_agents(create_registry())
    available = [report.descriptor.adapter_id for report in reports
                 if report.availability.status == "available"]
    output_fn("Executores disponíveis: " + (", ".join(available) if available else "nenhum detectado"))

    open_runs = reconnectable_runs(root)
    run_id: str | None = None
    start_new_work = False
    if len(open_runs) == 1:
        run_id = open_runs[0]["run_id"]
        label = (f"à operação Worker {run_id}" if open_runs[0].get("source") == "worker"
                 else f"ao run APL {run_id}")
        output_fn(f"Reconectando {label} ({open_runs[0]['status']}).")
    elif len(open_runs) > 1:
        output_fn("Há vários runs abertos neste workspace:")
        for index, candidate in enumerate(open_runs, 1):
            kind = "Worker" if candidate.get("source") == "worker" else "APL"
            output_fn(f"  {index}. {kind} {candidate['status']} — {candidate['run_id']}"
                      + (f" — {candidate['reason']}" if candidate["reason"] else ""))
        while run_id is None:
            try:
                choice = input_fn("Reconectar [1..N] ou n para novo trabalho: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return 0
            if choice == "n":
                start_new_work = True
                break
            if choice.isdigit() and 1 <= int(choice) <= len(open_runs):
                run_id = open_runs[int(choice) - 1]["run_id"]
            else:
                output_fn("Escolha um número listado ou n.")
    if run_id is None and not start_new_work:
        run_id = latest_run_id(root)
    if run_id:
        output_fn(f"Run APL mais recente: {run_id}")
    active_thread: threading.Thread | None = None
    active_run_id: str | None = None
    active_operation_id: str | None = None
    monitor_thread: threading.Thread | None = None
    monitor_stop = threading.Event()
    selected_candidate = next((item for item in open_runs
                               if item["run_id"] == run_id), None)
    if len(open_runs) > 1 and run_id:
        selected_candidate = next((item for item in open_runs
                                   if item["run_id"] == run_id), None)

    def launch(args: list[str], *, target_run_id: str | None = None,
               operation_id: str | None = None) -> None:
        nonlocal active_thread, active_run_id, active_operation_id, monitor_thread, monitor_stop
        active_run_id = target_run_id
        active_operation_id = operation_id
        monitor_stop = threading.Event()

        def observe() -> None:
            nonlocal active_run_id, active_operation_id
            deadline = time.monotonic() + 3600
            selected = target_run_id
            while not monitor_stop.is_set() and time.monotonic() < deadline:
                selected = selected or (_run_for_operation(root, operation_id) if operation_id else None)
                status = _run_status(root, selected) if selected else None
                if selected and status in {"ready", "running", "completed", "cancelled"}:
                    active_run_id = selected
                    watch_checklist(root, selected, stop=monitor_stop, output_fn=output_fn)
                    if _run_status(root, selected) in TERMINAL_RUN_STATES:
                        active_operation_id = None
                    return
                if selected and status == "blocked" and target_run_id:
                    managed_state = _managed_operation_state(root, target_run_id)
                    if managed_state in {"failed", "blocked", "cancelled"}:
                        active_operation_id = None
                        output_fn(f"O run {selected} permaneceu bloqueado; consulte /status e /tasks.")
                        return
                operation_state = (_managed_operation_state(root, operation_id)
                                   if operation_id else None)
                if operation_state in {"failed", "blocked", "cancelled", "completed"}:
                    active_operation_id = None
                    output_fn(f"O Worker terminou antes de persistir um run: {operation_state}.")
                    return
                if active_thread and not active_thread.is_alive() and operation_state is None:
                    active_operation_id = None
                    return
                time.sleep(0.25)
            if operation_id and not monitor_stop.is_set():
                active_operation_id = None
                output_fn("O Worker não persistiu um run para esta solicitação dentro do limite de observação.")

        def invoke() -> None:
            nonlocal active_operation_id
            try:
                result = dispatch(args)
                if result:
                    active_operation_id = None
                    monitor_stop.set()
                    output_fn(f"Comando de execução terminou com código {result}.")
            except Exception as exc:
                active_operation_id = None
                monitor_stop.set()
                output_fn(f"Execução terminou com erro: {exc}")

        active_thread = threading.Thread(target=invoke, name="agentflow-interactive-run",
                                         daemon=False)
        active_thread.start()
        monitor_thread = threading.Thread(target=observe, name="agentflow-interactive-lec", daemon=True)
        monitor_thread.start()
        active_thread.join(timeout=0.01)

    if run_id and _run_status(root, run_id) in {"ready", "running"}:
        active_run_id = run_id
        from . import worker
        worker_state = worker.inspect(root, run_id)
        worker_active = bool(worker_state and worker_state.get("active")
                             and worker_state.get("run", {}).get("run_id") == run_id)
        try:
            from .apl.authorized_execution import (
                AuthorizedExecutionError, SQLiteAuthorizedExecutionStore,
            )
            owner_active = SQLiteAuthorizedExecutionStore(
                str(root / ".agentflow" / "state.sqlite3"), initialize=False
            ).owner_is_active(run_id)
        except (AuthorizedExecutionError, OSError, sqlite3.Error):
            owner_active = False
        if worker_active or owner_active:
            monitor_thread = threading.Thread(
                target=watch_checklist, args=(root, run_id),
                kwargs={"stop": monitor_stop, "output_fn": output_fn},
                name="agentflow-interactive-lec", daemon=True)
            monitor_thread.start()
        else:
            output_fn(f"Solicitando retomada segura do run {run_id} via APL/IFR.")
            launch(["apl", "run-resume", "--managed", "--path", str(root),
                    "--run-id", run_id], target_run_id=run_id)
    elif run_id and selected_candidate and selected_candidate.get("source") == "worker":
        from . import worker
        worker_state = worker.inspect(root, run_id)
        if worker_state and worker_state.get("active") and worker_state.get("run"):
            active_run_id = run_id
            active_operation_id = run_id
            monitor_thread = threading.Thread(
                target=watch_managed_execution, args=(root, run_id),
                kwargs={"stop": monitor_stop, "output_fn": output_fn},
                name="agentflow-interactive-lec", daemon=True)
            monitor_thread.start()
        else:
            output_fn(f"A operação Worker {run_id} está persistida, mas o Worker não está ativo.")

    def selected_run(explicit: str | None = None) -> str | None:
        nonlocal run_id, active_run_id
        if explicit:
            return explicit
        if active_operation_id:
            candidate = _run_for_operation(root, active_operation_id)
            if candidate:
                active_run_id = candidate
                run_id = candidate
                return candidate
            return None
        if active_run_id and _run_status(root, active_run_id) in {"ready", "running"}:
            return active_run_id
        candidate = latest_run_id(root)
        run_id = candidate or run_id
        return run_id

    def execution_is_active() -> bool:
        if active_operation_id:
            candidate = _run_for_operation(root, active_operation_id)
            if not candidate:
                return _managed_operation_state(root, active_operation_id) not in {
                    "failed", "blocked", "cancelled", "completed"}
            if _run_status(root, candidate) in TERMINAL_RUN_STATES:
                return False
            return True
        target = selected_run()
        return bool(target and _run_status(root, target) in {"ready", "running"})

    def wait_for_active() -> None:
        if active_thread and active_thread.is_alive():
            active_thread.join()

    while True:
        try:
            request = input_fn("agentflow> ").strip()
        except EOFError:
            output_fn("")
            wait_for_active()
            return 0
        except KeyboardInterrupt:
            output_fn("Sessão desconectada; a execução persistente continua no Worker.")
            return 0
        if not request:
            continue
        try:
            parts = shlex.split(request)
        except ValueError as exc:
            output_fn(f"Comando inválido: {exc}")
            continue
        command, arguments = parts[0], parts[1:]
        if command in {"/exit", "/quit"}:
            wait_for_active()
            return 0
        if command == "/help":
            output_fn(HELP)
        elif command == "/config":
            if arguments not in ([], ["wizard"]):
                output_fn("uso: /config [wizard]")
            else:
                dispatch(["config", *(arguments or ["show"])])
        elif command == "/agents":
            dispatch(["agents", "--path", str(root)])
        elif command == "/model":
            if not arguments:
                cfg = load_global_config()
                output_fn("Configuração global indisponível." if cfg is None else
                          f"orchestrator={cfg.orchestrator.agent}/{cfg.orchestrator.provider}/{cfg.orchestrator.model}; "
                          f"executor={cfg.worker_default.agent}/{cfg.worker_default.provider}/{cfg.worker_default.model}; "
                          f"reviewer={cfg.adversarial.agent}/{cfg.adversarial.provider}/{cfg.adversarial.model}")
            else:
                try:
                    _dispatch_role_model(dispatch, root, arguments)
                except ValueError as exc:
                    output_fn(str(exc))
        elif command == "/status":
            target = selected_run(arguments[0] if arguments else None)
            if target:
                dispatch(["apl", "run-status", "--path", str(root), "--run-id", target])
            else:
                output_fn("O planejamento ainda não persistiu um run APL.")
        elif command == "/tasks":
            target = selected_run(arguments[0] if arguments else None)
            if target:
                show_checklist(root, target, output_fn=output_fn)
            else:
                output_fn("O planejamento ainda não persistiu um checklist APL.")
        elif command == "/metrics":
            target = selected_run(arguments[0] if arguments else None)
            if target:
                from .observability import LiveEventBus
                metrics = LiveEventBus(root / ".agentflow" / "state.sqlite3").metrics(target)
                tasks = metrics.get("task_metrics", [])
                tokens = [item.get("token_usage") for item in tasks if item.get("token_usage")]
                input_tokens = sum(item.get("input_tokens", 0) for item in tokens)
                cached_tokens = sum(item.get("cached_input_tokens", 0) for item in tokens)
                output_tokens = sum(item.get("output_tokens", 0) for item in tokens)
                planning = metrics.get("planning_seconds")
                output_fn(f"Métricas {target}: tarefas={len(tasks)}; planejamento="
                          f"{planning:.1f}s" if isinstance(planning, (int, float)) else
                          f"Métricas {target}: tarefas={len(tasks)}; planejamento=indisponível")
                output_fn(f"execução acumulada={metrics.get('execution_seconds_sum')}s; "
                          f"tokens observados entrada={input_tokens if tokens else 'indisponível'} "
                          f"cache={cached_tokens if tokens else 'indisponível'} "
                          f"saída={output_tokens if tokens else 'indisponível'}; "
                          f"chamadas={metrics.get('model_call_count')} "
                          f"custo APL estimado={metrics.get('cost')} (não custo do provider)")
            else:
                output_fn("O planejamento ainda não persistiu métricas APL.")
        elif command in {"/resume", "/pause", "/cancel"}:
            target = selected_run(arguments[0] if arguments else None)
            if not target:
                output_fn("Nenhum run APL novo persistido para controlar.")
                continue
            action = {"/resume": "run-resume", "/pause": "run-pause",
                      "/cancel": "run-cancel"}[command]
            if command == "/resume":
                launch(["apl", "run-resume", "--managed", "--path", str(root), "--run-id", target],
                       target_run_id=target)
            elif execution_is_active():
                dispatch(["apl", action, "--path", str(root), "--run-id", target])
                if command == "/cancel":
                    output_fn(f"Cancelamento solicitado para {target}.")
            else:
                dispatch(["apl", action, "--path", str(root), "--run-id", target])
        else:
            if execution_is_active() or (active_thread and active_thread.is_alive()):
                output_fn("Já existe um run ativo; use /status, /tasks, /pause ou /cancel.")
                continue
            operation_id = "tui-" + uuid.uuid4().hex
            launch(["run", request, "--path", str(root),
                    "--operation-id", operation_id, "--managed"], operation_id=operation_id)
            output_fn("Solicitação iniciada pelo runtime APL existente.")
