import subprocess

from agentflow.direct_planning import run_direct_planning
from agentflow.cli import main


def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def test_interrupted_direct_plan_resumes_and_preserves_prior(tmp_path):
    root = repo(tmp_path)
    (root / "plan.md").write_text("# Decisão existente\nPreservar API\n", encoding="utf-8")
    answers = iter(["Objetivo", "limite", ""])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 1
    answers = iter(["aceite", "decisão final", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    assert "Preservar API" in (root / "plan.md.bak").read_text(encoding="utf-8")
    assert "Objetivo" in (root / "plan.md").read_text(encoding="utf-8")


def test_completed_plan_starts_fresh_session_and_yes_invokes_orchestration(tmp_path):
    root = repo(tmp_path)
    first = iter(["one", "c", "a", "d", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(first)) == 0
    started = []
    second = iter(["two", "c", "a", "s"])
    assert run_direct_planning(root, input_fn=lambda _: next(second), start_fn=started.append) == 0
    assert started == ["two"]


def test_completed_plan_continue_preserves_existing_fields(tmp_path):
    root = repo(tmp_path)
    answers = iter(["Goal", "limits", "checks", "keep API", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    answers = iter(["c", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    plan = (root / "plan.md").read_text(encoding="utf-8")
    for value in ("Goal", "limits", "checks", "keep API"):
        assert value in plan


def test_completed_plan_can_edit_field_and_persist_it_for_next_invocation(tmp_path):
    root = repo(tmp_path)
    answers = iter(["Goal", "limits", "checks", "decisions", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0

    answers = iter(["ed", "acceptance", "new verification", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    assert "new verification" in (root / "plan.md").read_text(encoding="utf-8")

    answers = iter(["r"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    state = (root / ".agentflow-plan-state.json").read_text(encoding="utf-8")
    assert '"acceptance": "new verification"' in state


def test_completed_plan_review_and_exit_are_read_only(tmp_path, capsys):
    root = repo(tmp_path)
    answers = iter(["Goal", "limits", "checks", "keep API", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    targets = [root / "plan.md", root / ".agentflow-plan-state.json"]
    before = [path.read_bytes() for path in targets]
    assert run_direct_planning(root, input_fn=lambda _: "r") == 0
    assert run_direct_planning(root, input_fn=lambda _: "s") == 0
    menu = capsys.readouterr().out
    for choice in ("[r]evisar", "[c]ontinuar", "[ed]itar", "adicionar [a]", "[n]ovo", "[s]air"):
        assert choice in menu
    assert [path.read_bytes() for path in targets] == before


def test_completed_plan_add_records_real_goal_and_preserves_prior(tmp_path):
    root = repo(tmp_path)
    answers = iter(["Goal antigo", "limits", "checks", "decisions", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    answers = iter(["a", "Implement export to CSV", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    plan = (root / "plan.md").read_text(encoding="utf-8")
    assert "Implement export to CSV" in plan
    assert "Plano anterior preservado" in plan
    assert "decisions" in plan


def test_new_plan_backs_up_existing_plan_before_replacement(tmp_path):
    root = repo(tmp_path)
    answers = iter(["Goal antigo", "limits", "checks", "decisions", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    original = (root / "plan.md").read_bytes()
    answers = iter(["n", "Goal novo", "new limits", "new checks", "new decisions", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    assert (root / "plan.md.bak").read_bytes() == original
    replacement = (root / "plan.md").read_text(encoding="utf-8")
    assert "Goal novo" in replacement
    assert "new decisions" in replacement


def test_direct_plan_does_not_edit_application_source(tmp_path):
    root = repo(tmp_path)
    source = root / "src" / "agentflow"
    source.mkdir(parents=True)
    module = source / "app.py"
    module.write_text("VALUE = 'unchanged'\n", encoding="utf-8")
    before = {path.relative_to(source): path.read_bytes() for path in source.rglob("*.py")}
    answers = iter(["Objetivo", "limites", "aceite", "decisões", "n"])

    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    after = {path.relative_to(source): path.read_bytes() for path in source.rglob("*.py")}
    assert after == before


def test_legacy_plan_command_stays_reachable(tmp_path, capsys):
    root = repo(tmp_path)
    directory = root / ".agentflow"
    directory.mkdir()
    (directory / "spec.toml").write_text('''schema_version = 1
project_id = "sample"
title = "Sample"
objective = "Reachable legacy plan"
[[acceptance_criteria]]
id = "ready"
description = "Legacy plan is reachable"
''', encoding="utf-8")
    (directory / "tasks.toml").write_text('''schema_version = 1
[[tasks]]
id = "legacy"
title = "Legacy task"
description = "Keep the legacy plan command reachable"
[[tasks.acceptance_criteria]]
id = "ready"
description = "Task is available"
''', encoding="utf-8")
    assert main(["plan", "--path", str(root)]) == 0
    assert "tarefas" in capsys.readouterr().out


