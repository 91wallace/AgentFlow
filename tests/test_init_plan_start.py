import subprocess

import pytest

from agentflow.direct_planning import run_direct_planning


pytestmark = pytest.mark.focused_vertical_slice


def _repo(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_start_prompt(tmp_path, capsys):
    root = _repo(tmp_path)
    answers = iter(["Criar um resultado", "Sem rede", "pytest", "Manter compatibilidade", "n"])
    prompts = []

    assert run_direct_planning(root, input_fn=lambda prompt: (prompts.append(prompt), next(answers))[1]) == 0
    plan = (root / "plan.md").read_text(encoding="utf-8")
    assert "## Objective\n\nCriar um resultado" in plan
    assert "## Constraints\n\nSem rede" in plan
    assert "## Acceptance\n\npytest" in plan
    assert "## Decisions\n\nManter compatibilidade" in plan
    assert len(prompts) == 5
    assert "resultado" in prompts[0].lower()
    assert prompts[-1] == " "
    assert "Iniciar a orquestração?" in capsys.readouterr().out


def test_start_choice(tmp_path):
    root = _repo(tmp_path)
    called = []
    answers = iter(["Objetivo", "Limites", "Aceite", "Decisão", "s"])
    result = run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=called.append)
    assert result == 0
    assert called == ["Objetivo"]


def test_worker_callback_occurs_only_after_persisted_plan_confirmation(tmp_path):
    root = _repo(tmp_path)
    calls = []

    def start(objective):
        calls.append((objective, (root / "plan.md").is_file(),
                      '"completed": true' in (root / ".agentflow-plan-state.json").read_text(encoding="utf-8")))

    answers = iter(["Objetivo", "Limites", "Aceite", "Decisão", "nao"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=start) == 0
    assert calls == []

    answers = iter(["c", "s"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=start) == 0
    assert calls == [("Objetivo", True, True)]


def test_start_recovery(tmp_path):
    root = _repo(tmp_path)
    (root / "plan.md").write_text("# Plano aprovado\nPreservar esse contexto\n", encoding="utf-8")
    answers = iter(["Objetivo", "Limite", ""])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 1
    state = (root / ".agentflow-plan-state.json").read_text(encoding="utf-8")
    assert '"objective": "Objetivo"' in state

    answers = iter(["Aceite", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers)) == 0
    assert "Objetivo" in (root / "plan.md").read_text(encoding="utf-8")
    assert "Preservar esse contexto" in (root / "plan.md.bak").read_text(encoding="utf-8")


def test_start_apb_consent(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    answers = iter(["-objetivo", "Limites", "Aceite", "Decisão", "n"])
    called = []
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=called.append) == 0
    assert called == []

    answers = iter(["-objetivo", "Limites", "Aceite", "s"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers),
                               start_fn=lambda objective: called.append(objective) or 7) == 7
    assert called == ["-objetivo"]

    import agentflow.cli as cli
    real_main = cli.main
    child_calls = []
    monkeypatch.setattr(cli, "main", lambda argv: child_calls.append(argv) or 6)
    answers = iter(["-objetivo", "Limites", "Aceite", "s"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert real_main(["plan", "--direct", "--path", str(root)]) == 6
    assert child_calls == [["run", "--path", str(root), "--", "-objetivo"]]


def test_plan_symlink_is_rejected_before_read(tmp_path):
    root = _repo(tmp_path / "repo")
    outside = tmp_path / "outside.md"
    outside.write_text("sensitive", encoding="utf-8")
    (root / "plan.md").symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        run_direct_planning(root, input_fn=lambda _: pytest.fail("must reject before prompting"))
