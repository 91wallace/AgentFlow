import json
from pathlib import Path
import subprocess
import sys

import pytest

from agentflow.codex_skill import (CodexSkillInstallError, install_antigravity_skill,
                                   install_codex_skill)
from agentflow import cli as cli_module
from agentflow.cli import main
from agentflow.planning import load_plan
from agentflow.state.execution import ExecutionStore
from agentflow.apl import SQLiteCycleStore
from test_phase5_planning import SPEC_V2, TASKS_V3
from test_apl_initial_planning import proposed
from agentflow.apl.initial_planning import validate_initial_plan


def test_workspace_skill_install_is_non_destructive_and_resolves_python(tmp_path):
    (tmp_path / ".git").mkdir()
    result = install_codex_skill(workspace=tmp_path, python_executable=__import__("sys").executable)
    skill = Path(result["skill_path"])
    assert result["status"] == "installed"
    assert skill.is_file()
    assert "name: agentflow" in skill.read_text(encoding="utf-8")
    runtime = json.loads(Path(result["runtime_path"]).read_text(encoding="utf-8"))
    assert Path(runtime["python"]).is_file()
    assert runtime["module"] == "agentflow"
    assert install_codex_skill(workspace=tmp_path)["status"] == "unchanged"


def test_workspace_skill_install_and_adoption_do_not_require_os_home(tmp_path, monkeypatch):
    def reject_home():
        raise AssertionError("workspace skill operations must not resolve Path.home")

    monkeypatch.setattr("pathlib.Path.home", reject_home)
    workspace = tmp_path / "install"
    workspace.mkdir()
    (workspace / ".git").mkdir()
    installed = install_codex_skill(workspace=workspace, python_executable=sys.executable)
    assert installed["status"] == "installed"

    adopted_workspace = tmp_path / "adopt"
    adopted_workspace.mkdir()
    (adopted_workspace / ".git").mkdir()
    existing = adopted_workspace / ".agents" / "skills" / "agentflow"
    existing.mkdir(parents=True)
    (existing / "SKILL.md").write_text("user skill", encoding="utf-8")
    adopted = install_codex_skill(workspace=adopted_workspace, adopt_existing=True,
                                  python_executable=sys.executable)
    backup = Path(adopted["backup_path"])
    assert adopted["status"] == "adopted"
    assert backup.is_relative_to(adopted_workspace / ".agentflow" / "backups")
    assert (backup / "SKILL.md").read_text(encoding="utf-8") == "user skill"


def test_workspace_skill_install_refuses_unmanaged_destination(tmp_path):
    (tmp_path / ".git").mkdir()
    skill = tmp_path / ".agents" / "skills" / "agentflow"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("user content", encoding="utf-8")
    with pytest.raises(CodexSkillInstallError, match="unmanaged_content_preserved"):
        install_codex_skill(workspace=tmp_path)
    assert (skill / "SKILL.md").read_text(encoding="utf-8") == "user content"


def test_skill_update_refuses_user_edited_managed_file(tmp_path):
    (tmp_path / ".git").mkdir()
    install_codex_skill(workspace=tmp_path)
    skill = tmp_path / ".agents" / "skills" / "agentflow" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\nlocal edit\n", encoding="utf-8")
    with pytest.raises(CodexSkillInstallError, match="modified_by_user"):
        install_codex_skill(workspace=tmp_path, update=True)


def test_global_skill_install_requires_explicit_option_and_does_not_edit_codex_config(
        tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    result = install_codex_skill(workspace=tmp_path, global_install=True)
    assert result["scope"] == "global"
    assert Path(result["skill_path"]).is_relative_to(home / ".agents" / "skills")
    assert not (home / ".codex" / "config.toml").exists()


def test_codex_and_antigravity_global_skills_share_independent_runtime(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    codex = install_codex_skill(workspace=tmp_path, global_install=True,
                                python_executable=sys.executable)
    antigravity = install_antigravity_skill(python_executable=sys.executable)
    codex_skill = Path(codex["skill_path"]).read_text(encoding="utf-8")
    antigravity_skill = Path(antigravity["skill_path"]).read_text(encoding="utf-8")
    codex_runtime = json.loads(Path(codex["runtime_path"]).read_text(encoding="utf-8"))
    antigravity_runtime = json.loads(Path(antigravity["runtime_path"]).read_text(encoding="utf-8"))

    assert "$agentflow init" in codex_skill
    assert "/agentflow init" in antigravity_skill
    for skill in (codex_skill, antigravity_skill):
        assert "Init, Plan, Start, and APB workflow" in skill
        assert "plan --direct" in skill
        assert "Do not treat a saved APB plan as consent to start" in skill
    assert codex_runtime["runtime_root"] == antigravity_runtime["runtime_root"]
    assert codex_runtime["launcher"] == antigravity_runtime["launcher"]
    runtime_root = Path(codex_runtime["runtime_root"])
    launcher = Path(codex_runtime["launcher"])
    assert runtime_root.is_relative_to(home / ".agentflow" / "runtime")
    assert runtime_root != Path(__file__).resolve().parents[1]
    assert launcher.is_file()
    for runtime in (codex_runtime, antigravity_runtime):
        completed = subprocess.run([runtime["python"], runtime["launcher"], "--help"],
                                   cwd=tmp_path, capture_output=True, text=True, check=False)
        assert completed.returncode == 0, completed.stderr
        assert "usage: agentflow" in completed.stdout


@pytest.mark.parametrize("installer,link_name", [
    ("workspace", ".agents"), ("global-codex", ".agents"),
    ("global-antigravity", ".gemini"),
])
def test_skill_install_rejects_symlink_escape(tmp_path, monkeypatch, installer, link_name):
    root = tmp_path / ("workspace" if installer == "workspace" else "home")
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    if installer == "workspace":
        (root / ".git").mkdir()
    else:
        monkeypatch.setattr("pathlib.Path.home", lambda: root)
    link = root / link_name
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlinks unavailable: {exc}")

    with pytest.raises(CodexSkillInstallError, match="symlink_destination_refused"):
        if installer == "workspace":
            install_codex_skill(workspace=root)
        elif installer == "global-codex":
            install_codex_skill(workspace=root, global_install=True)
        else:
            install_antigravity_skill()
    assert not any(outside.rglob("agentflow"))


@pytest.mark.parametrize("installer,skill_dir,invocation", [
    (install_codex_skill, (".agents", "skills", "agentflow"), "$agentflow init"),
    (install_antigravity_skill, (".gemini", "config", "skills", "agentflow"), "/agentflow init"),
])
def test_global_skill_adopts_existing_directory_safely(tmp_path, monkeypatch,
                                                        installer, skill_dir, invocation):
    home = tmp_path / "home"
    target = home.joinpath(*skill_dir)
    target.mkdir(parents=True)
    original = target / "SKILL.md"
    original.write_text("custom user skill content", encoding="utf-8")
    other = target / "my-notes.md"
    other.write_text("keep this file", encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: home)

    if installer is install_codex_skill:
        result = installer(workspace=tmp_path, global_install=True, adopt_existing=True,
                           python_executable=__import__("sys").executable)
    else:
        result = installer(adopt_existing=True, python_executable=__import__("sys").executable)

    assert result["status"] == "adopted"
    backup = Path(result["backup_path"])
    assert backup.is_relative_to(home / ".agentflow" / "backups")
    assert (backup / "SKILL.md").read_text(encoding="utf-8") == "custom user skill content"
    assert other.read_text(encoding="utf-8") == "keep this file"
    installed = Path(result["skill_path"]).read_text(encoding="utf-8")
    assert invocation in installed
    manifest = json.loads((target / ".agentflow-managed.json").read_text(encoding="utf-8"))
    assert manifest["managed_by"] == "agentflow"
    assert set(manifest["managed_files"]) == {"SKILL.md", "agentflow-runtime.json"}
    runtime = json.loads((target / "agentflow-runtime.json").read_text(encoding="utf-8"))
    assert {artifact["kind"] for artifact in manifest["external_artifacts"]} == {
        "runtime_launcher", "runtime_package"}
    assert Path(runtime["launcher"]).is_file()
    assert Path(runtime["runtime_root"]).is_relative_to(home / ".agentflow" / "runtime")
    completed = subprocess.run([sys.executable, runtime["launcher"], "--help"],
                              cwd=tmp_path, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    assert "usage: agentflow" in completed.stdout


@pytest.mark.parametrize("installer,skill_dir", [
    ("codex", (".agents", "skills", "agentflow")),
    ("antigravity", (".gemini", "config", "skills", "agentflow")),
])
def test_global_adoption_backup_and_runtime_are_workspace_independent(
        tmp_path, monkeypatch, installer, skill_dir):
    home = tmp_path / "home"
    home.mkdir()
    target = home.joinpath(*skill_dir)
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("original skill", encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    if installer == "codex":
        result = install_codex_skill(workspace=tmp_path, global_install=True,
                                     adopt_existing=True, python_executable=sys.executable)
    else:
        result = install_antigravity_skill(adopt_existing=True,
                                           python_executable=sys.executable)
    backup = Path(result["backup_path"])
    assert (backup / "SKILL.md").read_text(encoding="utf-8") == "original skill"
    runtime = json.loads(Path(result["runtime_path"]).read_text(encoding="utf-8"))
    assert Path(runtime["runtime_root"]).is_relative_to(home / ".agentflow" / "runtime")
    completed = subprocess.run([runtime["python"], runtime["launcher"], "--help"],
                               cwd=tmp_path, env={"PATH": __import__("os").environ["PATH"]},
                               capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    assert "usage: agentflow" in completed.stdout


def test_codex_child_cannot_start_nested_agentflow_run(monkeypatch):
    monkeypatch.setenv("AGENTFLOW_MANAGED_EXECUTION", "1")
    assert main(["run", "test objective", "--path", "."]) == 2


def test_codex_and_antigravity_objective_adapters_share_persistent_state(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGENTFLOW_MANAGED_EXECUTION", raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    import subprocess
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "src").mkdir()
    control = root / ".agentflow"
    control.mkdir()
    (control / "spec.toml").write_text(
        SPEC_V2.replace('objective = "Validate a demo project"',
                        'objective = "Add a tiny feature"'), encoding="utf-8")
    tasks = TASKS_V3.replace('versioned_paths = []', 'versioned_paths = ["src"]')
    (control / "tasks.toml").write_text(tasks, encoding="utf-8")
    plan = load_plan(control)
    state_path = control / "state.sqlite3"
    with ExecutionStore(state_path) as state:
        state.import_plan(plan)
    delegated = []
    monkeypatch.setattr(cli_module, "main", lambda argv=None: delegated.append(argv) or 0)

    class _FakeCodexAdapter:
        adapter_id = "codex"
        api_version = "1"
        executable = Path("codex")

        def __init__(self, *args, **kwargs):
            pass

        def probe_capabilities(self):
            from types import SimpleNamespace
            return SimpleNamespace(version="0.169.0")

        def _probe(self, *args):
            return "codex 0.169.0"

    monkeypatch.setattr("agentflow.agents.codex.CodexAdapter", _FakeCodexAdapter)
    monkeypatch.setattr("agentflow.cli.CodexAdapter", _FakeCodexAdapter, raising=False)

    assert main(["run", "Add a tiny feature", "--path", str(root),
                 "--invoker-agent", "codex", "--agent", "codex",
                 "--allow-unconfined-network"]) == 0
    first = delegated[-1]
    cycle_id = first[first.index("--cycle-id") + 1]
    operation_id = first[first.index("--operation-id") + 1]
    assert state_path == root / ".agentflow" / "state.sqlite3"
    assert state_path.is_file()
    cycles = SQLiteCycleStore(state_path, initialize=False)
    snapshot = cycles.load(cycle_id)
    assert snapshot.objective == "Add a tiny feature"
    assert snapshot.jobs[0].required_scope == ("src",)
    assert "network:unconfined" in snapshot.authorized_scope

    # An identical objective and immutable plan resolve to the same operation/cycle.
    assert main(["run", "Add a tiny feature", "--path", str(root),
                 "--invoker-agent", "antigravity", "--agent", "codex",
                 "--allow-unconfined-network"]) == 0
    assert len(delegated) == 2
    assert delegated[-1][delegated[-1].index("--cycle-id") + 1] == cycle_id
    assert delegated[-1][delegated[-1].index("--operation-id") + 1] == operation_id
    assert delegated[-1][delegated[-1].index("--agent") + 1] == "codex"
    assert root / ".agentflow" / "state.sqlite3" == state_path
    assert cycles.load(cycle_id).objective == "Add a tiny feature"


def test_objective_run_creates_initial_plan_without_workspace_agentflow_config(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGENTFLOW_MANAGED_EXECUTION", raising=False)
    root = tmp_path / "fresh-project"
    root.mkdir()
    import subprocess
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_existing.py").write_text(
        "def test_marker():\n    assert True\n", encoding="utf-8")
    (root / ".agentflow").mkdir()
    state_path = root / ".agentflow" / "state.sqlite3"
    legacy_plan_dir = tmp_path / "legacy-plan"
    legacy_plan_dir.mkdir()
    legacy_tasks = '''schema_version = 2
[[tasks]]
id = "documentation"
title = "Historical documentation"
description = "Preserve the first historical objective task"
versioned_paths = []
[[tasks.acceptance_criteria]]
id = "documentation-done"
description = "Historical documentation remains registered"
[[tasks]]
id = "focused-tests"
title = "Historical focused tests"
description = "Preserve the second historical objective task"
depends_on = ["documentation"]
versioned_paths = []
[[tasks.acceptance_criteria]]
id = "focused-tests-done"
description = "Historical tests remain registered"
[[tasks]]
id = "installer"
title = "Historical installer"
description = "Preserve the blocked installer without dispatching it"
depends_on = ["focused-tests"]
versioned_paths = []
[[tasks.acceptance_criteria]]
id = "installer-done"
description = "Historical installer remains registered"
'''
    (legacy_plan_dir / "spec.toml").write_text(
        SPEC_V2.replace('objective = "Validate a demo project"',
                        'objective = "Preserve previous objective"')
        .replace('project_id = "demo"', 'project_id = "fresh-project"'), encoding="utf-8")
    (legacy_plan_dir / "tasks.toml").write_text(legacy_tasks, encoding="utf-8")
    legacy_plan = load_plan(legacy_plan_dir)
    with ExecutionStore(state_path) as legacy_store:
        legacy_store.import_plan(legacy_plan)

    class FakeInitialPlanner:
        def __init__(self, *args, **kwargs):
            pass

        def plan_initial(self, context):
            return validate_initial_plan(proposed(context), context)

    monkeypatch.setattr("agentflow.apl.codex_planner.CodexCLIPlannerAdapter",
                        FakeInitialPlanner)
    delegated = []
    monkeypatch.setattr(cli_module, "main", lambda argv=None: delegated.append(argv) or 0)
    assert main(["run", "Add a first feature", "--path", str(root),
                 "--allow-unconfined-network"]) == 0
    assert (root / ".agentflow" / "spec.toml").is_file()
    assert (root / ".agentflow" / "tasks.toml").is_file()
    assert (root / ".agentflow" / "state.sqlite3").is_file()
    assert "--plan-dir" in delegated[0]
    assert "--allow-unconfined-network" not in delegated[0]
    with ExecutionStore(state_path) as preserved:
        historical = preserved.db.execute(
            "SELECT task_id FROM tasks WHERE project_id=? ORDER BY task_id",
            (legacy_plan.specification.project_id,)).fetchall()
    assert [row[0] for row in historical] == ["documentation", "focused-tests", "installer"]
    first = delegated[0]
    first_cycle_id = first[first.index("--cycle-id") + 1]
    assert main(["run", "Add an independent second feature", "--path", str(root),
                 "--allow-unconfined-network"]) == 0
    second = delegated[-1]
    second_cycle_id = second[second.index("--cycle-id") + 1]
    assert second_cycle_id != first_cycle_id
    assert SQLiteCycleStore(state_path, initialize=False).load(first_cycle_id).objective == "Add a first feature"
    assert SQLiteCycleStore(state_path, initialize=False).load(second_cycle_id).objective == "Add an independent second feature"
    out = capsys.readouterr().out
    assert '"event": "cycle_persisted"' in out

