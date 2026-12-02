"""Resumable repository-local Markdown planning."""
import json
import os
from pathlib import Path
import shlex
import subprocess

FIELDS = ("objective", "constraints", "acceptance", "decisions")
QUESTIONS = {
    "objective": "Qual resultado você quer alcançar?",
    "constraints": "Quais restrições e limites devem ser respeitados?",
    "acceptance": "Como o resultado será verificado?",
    "decisions": "Quais decisões já estão aprovadas?",
}


def _safe_target(root: Path, name: str) -> Path:
    target = root / name
    # Check the lexical target before resolving it or opening it. In particular,
    # an existing plan must never be read through a symlink, even when it points
    # back into the repository.
    if target.is_symlink():
        raise ValueError(f"symlink não permitido: {name}")
    resolved_root = root.resolve(strict=True)
    resolved = target.resolve(strict=False)
    if not resolved.is_relative_to(resolved_root):
        raise ValueError(f"caminho fora do repositório: {name}")
    parent = target.parent
    while parent != root and parent != parent.parent:
        if parent.is_symlink():
            raise ValueError(f"symlink não permitido: {parent}")
        parent = parent.parent
    return target


def _inspect(root: Path) -> str:
    result = subprocess.run(["git", "status", "--short"], cwd=root, capture_output=True,
                            text=True, check=False)
    entries = sorted(p.relative_to(root).as_posix() for p in root.iterdir()
                     if p.name not in {".git", ".agentflow"})
    return "Arquivos na raiz: " + ", ".join(entries[:80]) + "\nGit status:\n" + result.stdout[:8000]


def _render(state, inspection):
    lines = ["# Plano", "", "## Inspeção do repositório", "", inspection, ""]
    for field in FIELDS:
        lines.extend([f"## {field.title()}", "", state.get(field, "(pendente)"), ""])
    return "\n".join(lines)


def run_direct_planning(root: Path, *, input_fn=input, output_fn=print, start_fn=lambda objective: None):
    root = root.resolve(strict=True)
    if not (root / ".git").exists():
        raise ValueError("repositório Git não encontrado")
    plan_path = _safe_target(root, "plan.md")
    state_path = _safe_target(root, ".agentflow-plan-state.json")
    inspection = _inspect(root)
    state = {}
    first_answer = None
    preserve_prior = True
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
    prior = plan_path.read_text(encoding="utf-8") if plan_path.exists() else ""
    if prior and state.get("completed"):
        output_fn("Plano existente: [r]evisar, [c]ontinuar, [ed]itar, adicionar [a], [n]ovo, [s]air")
        try:
            choice = input_fn(" ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 1
        if choice in {"r", "revisar"}:
            output_fn(prior)
            return 0
        if choice in {"s", "sair", "e", "exit"}:
            return 0
        if choice in {"ed", "editar", "edit"}:
            state = {key: state[key] for key in FIELDS if state.get(key)}
            output_fn("Campo para editar (objective, constraints, acceptance, decisions):")
            try:
                field = input_fn(" ").strip().lower()
                if field not in FIELDS:
                    return 1
                answer = input_fn(QUESTIONS[field] + " ").strip()
            except (EOFError, KeyboardInterrupt):
                return 1
            if not answer:
                return 1
            state[field] = answer
            state["completed"] = False
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        elif choice in {"c", "continuar", "a", "adicionar", "add"}:
            state = {key: state[key] for key in FIELDS if state.get(key)}
            if choice in {"a", "adicionar", "add"}:
                try:
                    goal = input_fn("Qual funcionalidade real você quer implementar? ").strip()
                except (EOFError, KeyboardInterrupt):
                    return 1
                if not goal:
                    return 1
                state["objective"] = goal
                state["decisions"] = "Plano anterior preservado:\n" + prior
            state["completed"] = False
        else:
            state = {}
            preserve_prior = choice not in {"n", "novo", "new"}
            if choice not in {"n", "novo", "new"}:
                first_answer = choice
    elif state.get("completed"):
        state = {}
    if prior and not state and preserve_prior:
        state["decisions"] = "Decisões preexistentes preservadas:\n" + prior
    for key in FIELDS:
        if not state.get(key):
            output_fn(inspection if key == "objective" else "")
            try:
                answer = (first_answer if key == "objective" and first_answer is not None
                          else input_fn(QUESTIONS[key] + " ").strip())
                first_answer = None
            except (EOFError, KeyboardInterrupt):
                state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                return 1
            if not answer:
                state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                return 1
            state[key] = answer
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if prior:
        backup_name = "plan.md.bak"
        suffix = 0
        while True:
            backup = _safe_target(root, backup_name)
            if not backup.exists():
                break
            suffix += 1
            backup_name = f"plan.md.bak.{suffix}"
        backup.write_text(prior, encoding="utf-8")
    plan_path.write_text(_render(state, inspection), encoding="utf-8")
    command = quote_command(["agentflow", "run", state["objective"], "--path", str(root)])
    output_fn("Comando sugerido: " + command)
    output_fn("Planejamento concluído. Iniciar a orquestração? [s/N]")
    try:
        answer = input_fn(" ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if not answer:
        state["completed"] = False
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return 1
    confirmed = answer in {"s", "sim", "y", "yes"}
    state["completed"] = True
    # Completion records that the Markdown plan is durable. Authorization is a
    # separate persisted fact and is set only by an explicit affirmative reply.
    state["confirmed"] = confirmed
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if confirmed:
        result = start_fn(state["objective"])
        # Preserve the APB/start command's outcome for its caller. Callbacks
        # used by library callers commonly return None, which remains success.
        return result if isinstance(result, int) else 0
    return 0


def quote_command(parts):
    return subprocess.list2cmdline(list(parts)) if os.name == "nt" else shlex.join(parts)
