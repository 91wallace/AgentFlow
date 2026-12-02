"""Non-destructive installers for the AgentFlow Codex and Antigravity skills."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time


class CodexSkillInstallError(ValueError):
    pass


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _reject_symlink_path(path: Path, *, stop: Path) -> None:
    current = stop
    for part in path.relative_to(stop).parts:
        current = current / part
        if current.is_symlink():
            raise CodexSkillInstallError("skill_install_symlink_destination_refused")


def _atomic_text(path: Path, content: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _global_runtime(home: Path) -> tuple[Path, Path]:
    """Copy the installed package outside the checkout and return launcher/runtime paths."""
    package_source = Path(__file__).resolve().parent
    tree_digest = hashlib.sha256()
    for item in sorted(package_source.rglob("*")):
        if item.is_file() and "__pycache__" not in item.parts:
            tree_digest.update(item.relative_to(package_source).as_posix().encode())
            tree_digest.update(item.read_bytes())
    runtime_root = home / ".agentflow" / "runtime" / tree_digest.hexdigest()[:16]
    package_target = runtime_root / "agentflow"
    if not package_target.exists():
        runtime_root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(package_source, package_target,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    launcher = runtime_root / "agentflow-runtime.py"
    _atomic_text(launcher, "from pathlib import Path\nimport sys\nsys.path.insert(0, str(Path(__file__).resolve().parent))\nfrom agentflow.cli import main\nraise SystemExit(main())\n")
    return launcher, runtime_root


def _backup_existing(target: Path, paths: list[Path], artifact_root: Path) -> str | None:
    existing = [path for path in paths if path.exists() or path.is_symlink()]
    if not existing:
        return None
    backup_root = artifact_root / ".agentflow" / "backups" / f"skill-adoption-{time.time_ns()}"
    backup_root.mkdir(parents=True, exist_ok=False)
    for path in existing:
        if path.is_symlink():
            raise CodexSkillInstallError("skill_install_symlink_destination_refused")
        destination = backup_root / path.name
        if path.is_dir():
            shutil.copytree(path, destination, symlinks=True)
        else:
            shutil.copy2(path, destination)
    return str(backup_root)


def _install_skill(*, target: Path, artifact_root: Path, containment_root: Path,
                   invoker: str, update: bool,
                   adopt_existing: bool, python_executable: str | None,
                   independent_runtime: bool) -> dict:
    _reject_symlink_path(target, stop=containment_root)
    source = Path(__file__).parent / "integrations" / "codex_skill" / "SKILL.md"
    if not source.is_file():
        raise CodexSkillInstallError("bundled_agentflow_skill_missing")
    desired = source.read_text(encoding="utf-8").replace("{{INVOKER_AGENT}}", invoker)
    if invoker == "antigravity":
        desired = desired.replace("$agentflow", "/agentflow")
    desired_digest = hashlib.sha256(desired.encode("utf-8")).hexdigest()
    target.parent.mkdir(parents=True, exist_ok=True)
    existed = target.exists() or target.is_symlink()
    if existed and (not target.is_dir() or target.is_symlink()):
        raise CodexSkillInstallError("skill_destination_conflict_unmanaged_content_preserved")
    if existed and not adopt_existing:
        manifest = target / ".agentflow-managed.json"
        skill = target / "SKILL.md"
        if not manifest.is_file() or not skill.is_file():
            raise CodexSkillInstallError("skill_destination_conflict_unmanaged_content_preserved")
        if manifest.is_symlink() or skill.is_symlink():
            raise CodexSkillInstallError("skill_install_symlink_destination_refused")
        try:
            recorded = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CodexSkillInstallError("skill_management_manifest_invalid") from exc
        actual = _digest(skill)
        files = recorded.get("managed_files", {})
        if files.get("SKILL.md", recorded.get("sha256")) != actual:
            raise CodexSkillInstallError("skill_modified_by_user_update_refused")
        runtime_file = target / "agentflow-runtime.json"
        if "agentflow-runtime.json" in files and (
                not runtime_file.is_file() or runtime_file.is_symlink()
                or files["agentflow-runtime.json"] != _digest(runtime_file)):
            raise CodexSkillInstallError("skill_modified_by_user_update_refused")
        if actual != desired_digest and not update:
            raise CodexSkillInstallError("skill_update_requires_--update")
        status = "unchanged" if actual == desired_digest else "updated"
    else:
        status = "adopted" if existed else "installed"

    skill_target = target / "SKILL.md"
    manifest_target = target / ".agentflow-managed.json"
    runtime_target = target / "agentflow-runtime.json"
    backup_path = None
    if existed and adopt_existing:
        backup_path = _backup_existing(target, [skill_target, runtime_target, manifest_target],
                                       artifact_root)
    if not existed:
        target.mkdir()

    if independent_runtime:
        launcher, runtime_root = _global_runtime(artifact_root)
        runtime_record = {"launcher": str(launcher), "python": str(Path(python_executable or sys.executable).resolve()),
                          "module": "agentflow", "runtime_root": str(runtime_root)}
    else:
        runtime_record = {"python": str(Path(python_executable or sys.executable).resolve()),
                          "module": "agentflow"}
    python_path = Path(runtime_record["python"])
    if not python_path.is_file():
        raise CodexSkillInstallError("agentflow_python_runtime_missing")
    _atomic_text(skill_target, desired)
    _atomic_text(runtime_target, json.dumps(runtime_record, sort_keys=True) + "\n")
    managed = {"SKILL.md": _digest(skill_target),
               "agentflow-runtime.json": _digest(runtime_target)}
    manifest_data = {"schema_version": 1, "managed_by": "agentflow",
                     "skill": invoker, "managed_files": managed}
    if independent_runtime:
        manifest_data["external_artifacts"] = [
            {"kind": "runtime_launcher", "path": runtime_record["launcher"]},
            {"kind": "runtime_package", "path": str(Path(runtime_record["runtime_root"]) / "agentflow")},
        ]
    _atomic_text(manifest_target, json.dumps(manifest_data, sort_keys=True) + "\n")
    result = {"status": status, "scope": "global" if independent_runtime else "workspace",
              "skill_path": str(skill_target), "runtime_path": str(runtime_target),
              "python": str(python_path)}
    if independent_runtime:
        result["launcher"] = runtime_record["launcher"]
    if backup_path:
        result["backup_path"] = backup_path
    return result


def install_codex_skill(*, workspace: Path, global_install: bool = False,
                        update: bool = False, adopt_existing: bool = False,
                        python_executable: str | None = None) -> dict:
    """Install workspace-scoped by default, optionally adopt existing content."""
    if any(type(value) is not bool for value in (global_install, update, adopt_existing)):
        raise CodexSkillInstallError("skill_install_options_invalid")
    if global_install:
        home = Path.home().resolve(strict=True)
        target = home / ".agents" / "skills" / "agentflow"
        return _install_skill(target=target, artifact_root=home, containment_root=home,
                              invoker="codex", update=update,
                              adopt_existing=adopt_existing, python_executable=python_executable,
                              independent_runtime=True)
    root = workspace.resolve(strict=True)
    if not (root / ".git").exists():
        raise CodexSkillInstallError("skill_workspace_must_be_git_root")
    return _install_skill(target=root / ".agents" / "skills" / "agentflow", artifact_root=root,
                          containment_root=root,
                          invoker="codex", update=update, adopt_existing=adopt_existing,
                          python_executable=python_executable, independent_runtime=False)


def install_antigravity_skill(*, update: bool = False, adopt_existing: bool = False,
                              python_executable: str | None = None) -> dict:
    """Install the global AgentFlow skill for Antigravity CLI."""
    home = Path.home().resolve(strict=True)
    return _install_skill(target=home / ".gemini" / "config" / "skills" / "agentflow",
                          artifact_root=home, containment_root=home, invoker="antigravity", update=update,
                          adopt_existing=adopt_existing, python_executable=python_executable,
                          independent_runtime=True)
