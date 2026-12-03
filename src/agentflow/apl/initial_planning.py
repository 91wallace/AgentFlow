"""Initial objective planning through the existing APL plan contracts.

Only structural workspace metadata is sent to the planner. Validation commands
are selected locally and are never accepted from planner output.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import ast
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
import unicodedata
from typing import Any

from agentflow.planning import load_plan
from agentflow.planning.loader import digest


class InitialPlanningError(ValueError):
    """A safe, verifiable initial plan could not be produced."""


@dataclass(frozen=True)
class ValidationCheck:
    check_id: str
    label: str
    executable: str
    executable_digest: str
    arguments: tuple[str, ...]
    version: str
    package_directory: str = ""
    script_name: str = ""
    script_digest: str = ""
    timeout_seconds: int = 600
    idle_timeout_seconds: int = 180
    criterion_ids: tuple[str, ...] = ()
    dependency_paths: tuple[str, ...] = ()

    def to_mapping(self) -> dict[str, Any]:
        result = {"id": self.check_id, "label": self.label,
                "executable": self.executable, "sha256": self.executable_digest,
                "arguments": list(self.arguments), "version": self.version,
                "package_directory": self.package_directory,
                "script_name": self.script_name, "script_sha256": self.script_digest,
                "timeout_seconds": self.timeout_seconds,
                "idle_timeout_seconds": self.idle_timeout_seconds}
        if self.criterion_ids:
            result["criterion_ids"] = list(self.criterion_ids)
        if self.dependency_paths:
            result["dependency_paths"] = list(self.dependency_paths)
        return result


@dataclass(frozen=True)
class ValidationStrategy:
    runner: str
    runner_executable: str
    runner_version: str
    agentflow_executable: str
    agentflow_executable_digest: str
    host_platform: str
    checks: tuple[ValidationCheck, ...] = ()


@dataclass(frozen=True)
class InitialPlanningContext:
    objective: str
    workspace: Path
    inventory: tuple[str, ...]
    technologies: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    workspace_digest: str
    strategy: ValidationStrategy
    validation_scope_paths: tuple[str, ...] = ()
    master_plan: str = ""
    master_reference: Any = None
    candidate_files: tuple[str, ...] = ()
    relevant_context: tuple[dict[str, str], ...] = ()
    code_graph_context: dict[str, Any] | None = None
    recovery_prefix: str = ""

    def to_mapping(self) -> dict[str, Any]:
        return {
            "objective": self.objective,
            "master_plan_markdown": self.master_plan if self.master_reference is None else "",
            "master_plan_context": json.loads(self.master_plan) if self.master_reference and self.master_plan else None,
            "master_plan_reference": self.master_reference.reference() if self.master_reference else None,
            "workspace_files": list(self.candidate_files or self.inventory[:200]),
            "workspace_file_count": len(self.inventory),
            "workspace_files_truncated": len(self.candidate_files or self.inventory[:200]) < len(self.inventory),
            "relevant_context": list(self.relevant_context),
            "code_graph_context": self.code_graph_context,
            "technology_markers": list(self.technologies),
            "allowed_scope_paths": list(self.allowed_paths),
            "workspace_inventory_digest": self.workspace_digest,
            "validation": {
                "checks": [item.to_mapping() for item in self.strategy.checks],
                "platform": self.strategy.host_platform,
                "behavior": "execute only statically discovered, task-related allowlisted checks; no shell; broad suites require an explicit task",
                "objective_artifacts_required": False,
            },
            "limits": {"tasks": 12, "criteria_per_task": 8,
                       "scope_paths_per_task": 32},
        }


_ID = re.compile(r"^[a-z][a-z0-9-]{0,47}$")
_SECRET_PARTS = {".git", ".agentflow", ".venv", "venv", "node_modules",
                 "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                 "autonomous-development-runner", "credentials", "secrets"}
_SECRET_SUFFIXES = (".pem", ".p12", ".pfx", ".key", ".sqlite", ".sqlite3",
                    ".db", ".token")


def initial_plan_contract(context: InitialPlanningContext) -> dict[str, Any]:
    """Single machine-readable planning contract shared with prompt construction."""
    reserved_task_ids = _historical_task_ids(context.workspace)
    return {
        "required_top_level": ["schema_version", "title", "rationale", "tasks", "completion_condition"],
        "task_required": ["id", "title", "description", "depends_on", "paths",
                          "acceptance_criteria"],
        "task_optional": ["artifact_checks"],
        "id_pattern": _ID.pattern,
        "reserved_historical_task_ids": sorted(reserved_task_ids),
        "allowed_scope_paths": list(context.allowed_paths),
        "scope_rule": "tasks[].paths entries must exactly match allowed_scope_paths values (scope roots)",
        "artifact_checks": {"required_per_criterion": False, "path": "relative project file path",
                            "kind_values": ["exists", "nonempty", "json", "contains", "contains_casefolded"],
                            "expected": {"exists": "", "nonempty": "", "json": "",
                                         "contains": "exact non-empty UTF-8 text",
                                         "contains_casefolded": "non-empty UTF-8 text; Unicode casefold only"}},
        "limits": {"tasks": 12, "criteria_per_task": 8, "scope_paths_per_task": 32,
                   "artifact_checks_per_task": 16},
    }


def _historical_task_ids(workspace: Path) -> set[str]:
    """Return IDs from persisted plans without changing those historical plans."""
    historical: set[str] = set()
    plans_root = workspace / ".agentflow"
    if not plans_root.is_dir():
        return historical
    candidates = [plans_root / "tasks.toml", *plans_root.glob("objective-plans/**/tasks.toml")]
    for task_file in candidates:
        if not task_file.is_file():
            continue
        try:
            prior = load_plan(task_file.parent)
        except Exception:
            continue
        historical.update(task.id for task in prior.tasks)
    return historical


def _sensitive_path(relative: str) -> bool:
    path = PurePosixPath(relative)
    for part in path.parts:
        lower = part.casefold()
        if lower in _SECRET_PARTS or lower.startswith(".env") or "credential" in lower:
            return True
        if lower.endswith(_SECRET_SUFFIXES) or lower in {"id_rsa", "id_ed25519"}:
            return True
    return False


def _workspace_inventory(root: Path, *, max_files: int = 4000,
                         max_total_bytes: int = 256 * 1024 * 1024) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "--full-name"],
            check=True, capture_output=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise InitialPlanningError("workspace_inventory_unavailable") from exc
    entries = sorted({line.decode("utf-8", errors="strict").replace("\\", "/")
                      for line in completed.stdout.splitlines() if line}, key=str.casefold)
    safe_files: list[str] = []
    total = 0
    has_python = False
    for relative in entries:
        if len(safe_files) >= max_files or _sensitive_path(relative):
            continue
        path = root.joinpath(*PurePosixPath(relative).parts)
        try:
            if path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
        except OSError:
            continue
        if size > max_total_bytes - total:
            continue
        total += size
        safe_files.append(relative)
        has_python |= path.suffix.casefold() == ".py" or path.name.casefold() in {
            "pyproject.toml", "setup.cfg", "setup.py", "pytest.ini"}

    markers = set()
    known_markers = {
        "pyproject.toml": "python", "setup.py": "python", "setup.cfg": "python",
        "pytest.ini": "pytest", "package.json": "node", "Cargo.toml": "rust",
        "go.mod": "go", "pom.xml": "java-maven", "build.gradle": "java-gradle",
        "build.gradle.kts": "java-gradle", "*.sln": "dotnet", "*.csproj": "dotnet",
    }
    for name, technology in known_markers.items():
        if name.startswith("*"):
            if any(Path(item).match(name) for item in safe_files):
                markers.add(technology)
        elif name in {Path(item).name for item in safe_files}:
            markers.add(technology)
    if "tsconfig.json" in {Path(item).name for item in safe_files}:
        markers.add("typescript")
    for relative in safe_files:
        if Path(relative).name.casefold() != "package.json":
            continue
        package_path = root.joinpath(*PurePosixPath(relative).parts)
        try:
            if package_path.stat().st_size > 1024 * 1024:
                continue
            package = json.loads(package_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(package, dict):
            continue
        dependencies = set()
        for category in ("dependencies", "devDependencies", "peerDependencies"):
            value = package.get(category, {})
            if isinstance(value, dict):
                dependencies.update(name for name in value if isinstance(name, str))
        if "react" in dependencies:
            markers.add("react")
        if "next" in dependencies:
            markers.update(("next", "react"))
    if has_python:
        markers.add("python")

    allowed = {item.split("/", 1)[0] for item in safe_files}
    if "python" in markers:
        allowed.update(("src", "tests"))
    allowed = {item for item in allowed if item and not _sensitive_path(item)}
    if len(allowed) > 128:
        allowed = set(sorted(allowed, key=str.casefold)[:128])
    inventory = tuple(safe_files[:2000])
    payload = json.dumps({"files": inventory, "technologies": sorted(markers),
                          "scope_roots": sorted(allowed)}, sort_keys=True,
                         separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return inventory, tuple(sorted(markers)), digest(hashlib.sha256(payload).hexdigest())


def _file_digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _probe_version(executable: Path, arguments: tuple[str, ...], cwd: Path) -> str | None:
    try:
        result = subprocess.run([str(executable), *arguments], cwd=cwd,
                                stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=10, check=False,
                                env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or len(result.stdout) + len(result.stderr) > 4096:
        return None
    value = (result.stdout or result.stderr).decode("utf-8", errors="replace").strip()
    return value[:120] if value else None


def _python_checks(root: Path, files: tuple[str, ...], technologies: tuple[str, ...]) -> list[ValidationCheck]:
    if "python" not in technologies:
        return []
    test_files = [item for item in files
                  if ((Path(item).name.casefold().startswith("test_")
                       and Path(item).suffix.casefold() == ".py")
                      or Path(item).name.casefold().endswith("_test.py"))]
    candidates = ([root / ".venv" / "Scripts" / "python.exe",
                   root / ".venv" / "bin" / "python"] if os.name == "nt" else
                  [root / ".venv" / "bin" / "python",
                   root / ".venv" / "Scripts" / "python.exe"])
    python = next((item.resolve() for item in candidates
                   if item.is_file() and not item.is_symlink()), Path(sys.executable).resolve())
    checks = []
    pytest_version = _probe_version(python, ("-m", "pytest", "--version"), root)
    if pytest_version:
        checks.append(ValidationCheck("python-pytest", "Python pytest suite", str(python),
                                      _file_digest(python), ("-m", "pytest", "-q"),
                                      pytest_version))
    else:
        uses_unittest = False
        for relative in test_files[:256]:
            source = root.joinpath(*PurePosixPath(relative).parts)
            try:
                if source.stat().st_size <= 256 * 1024:
                    content = source.read_text(encoding="utf-8")
                    uses_unittest |= bool(re.search(
                        r"(?:unittest\.TestCase|from\s+unittest\s+import|import\s+unittest)", content))
            except (OSError, UnicodeError):
                continue
        unittest_version = (_probe_version(python, ("-m", "unittest", "--help"), root)
                            if uses_unittest else None)
        if uses_unittest and unittest_version:
            checks.append(ValidationCheck("python-unittest", "Python unittest discovery",
                                          str(python), _file_digest(python),
                                          ("-m", "unittest", "discover", "-v"),
                                          "stdlib unittest"))
    return checks


def _npm_runtime(root: Path) -> tuple[Path, tuple[str, ...], str] | None:
    node_found, npm_found = shutil.which("node"), shutil.which("npm")
    if not node_found or not npm_found:
        return None
    node = Path(node_found).resolve()
    npm = Path(npm_found).resolve()
    if not node.is_file() or not npm.is_file():
        return None
    if os.name == "nt" and npm.suffix.casefold() in {".cmd", ".bat"}:
        npm_cli = npm.parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
        if not npm_cli.is_file() or npm_cli.is_symlink():
            return None
        prefix = (str(npm_cli),)
        executable = node
    else:
        prefix = ()
        executable = npm
    version = _probe_version(executable, (*prefix, "--version"), root)
    if not version:
        return None
    return executable, prefix, version


_KNOWN_NPM_SCRIPTS = ("test", "test:unit", "lint", "typecheck", "type-check", "build", "check")


def _package_checks(root: Path, files: tuple[str, ...]) -> list[ValidationCheck]:
    packages = [item for item in files if Path(item).name.casefold() == "package.json"]
    if not packages:
        return []
    npm_runtime = _npm_runtime(root)
    if npm_runtime is None:
        for package_path in packages[:32]:
            source = root.joinpath(*PurePosixPath(package_path).parts)
            try:
                package = json.loads(source.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
            if isinstance(scripts, dict) and any(
                    type(scripts.get(name)) is str and scripts[name].strip()
                    for name in _KNOWN_NPM_SCRIPTS):
                raise InitialPlanningError("configured_npm_validation_scripts_but_runtime_unavailable")
        return []
    executable, prefix, npm_version = npm_runtime
    checks = []
    for package_path in packages[:32]:
        source = root.joinpath(*PurePosixPath(package_path).parts)
        if source.is_symlink() or source.stat().st_size > 1024 * 1024:
            continue
        try:
            package = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        scripts = package.get("scripts") if isinstance(package, dict) else None
        if not isinstance(scripts, dict):
            continue
        package_directory = PurePosixPath(package_path).parent.as_posix()
        if package_directory == ".":
            package_directory = ""
        for script in _KNOWN_NPM_SCRIPTS:
            definition = scripts.get(script)
            if type(definition) is not str or not definition.strip() or len(definition) > 4096:
                continue
            check_id = "npm-" + re.sub(r"[^a-z0-9-]+", "-", script.casefold()).strip("-")
            if package_directory:
                check_id += "-" + hashlib.sha256(package_directory.encode()).hexdigest()[:8]
            args = (*prefix, *( ("--prefix", package_directory) if package_directory else ()),
                    "--ignore-scripts", "run", script)
            checks.append(ValidationCheck(check_id, f"npm run {script}", str(executable),
                                          _file_digest(executable), tuple(args), npm_version,
                                          package_directory, script,
                                          "sha256:" + hashlib.sha256(
                                              definition.encode("utf-8")).hexdigest()))
            if len(checks) >= 32:
                return checks
    return checks


def detect_validation_strategy(root: Path) -> ValidationStrategy:
    files, technologies, _inventory_digest = _workspace_inventory(root)
    checks = _python_checks(root, files, technologies)
    checks.extend(_package_checks(root, files))
    platform_name = "windows" if os.name == "nt" else "linux"
    agentflow_exe = Path(sys.executable).resolve()
    agentflow_digest = _file_digest(agentflow_exe)
    labels = "+".join(item.check_id for item in checks) or "artifact-checks"
    version = "; ".join(f"{item.check_id}={item.version}" for item in checks) or "builtin artifacts"
    return ValidationStrategy(labels, str(agentflow_exe), version, str(agentflow_exe),
                              agentflow_digest, platform_name, tuple(checks))


_CONTEXT_STOPWORDS = {"the", "and", "for", "with", "from", "this", "that", "when", "where",
                     "what", "how", "into", "about", "para", "com", "sem", "uma", "uns",
                     "que", "dos", "das", "por", "the", "and", "use", "using"}
_CONTEXT_DOMAINS = {
    "planning": ("plan", "planej", "apl", "scope", "escopo", "tarefa", "objective"),
    "verification": ("gate", "valid", "verif", "accept", "aceit", "criterion", "criterio", "artifact"),
    "observability": ("metric", "telemet", "observ", "token", "cost", "custo"),
    "cli": ("cli", "tui", "terminal", "interactive", "interativ"),
}
_DOMAIN_FILES = {
    "planning": ("src/agentflow/apl/initial_planning.py", "src/agentflow/apl/codex_planner.py",
                 "tests/test_apl_initial_planning.py", "docs/requirements/platform.md",
                 "docs/requirements/apb.md", "docs/requirements/ccg.md"),
    "verification": ("src/agentflow/validation/objective_gate.py", "src/agentflow/apl/code_review.py",
                     "tests/test_objective_gate.py", "docs/requirements/verification.md",
                     "docs/requirements/platform.md"),
    "observability": ("src/agentflow/observability.py", "src/agentflow/apl/codex_execution.py",
                      "tests/test_observability_v2.py", "docs/requirements/observability.md"),
    "cli": ("src/agentflow/interactive_session.py", "tests/test_interactive_session.py",
            "docs/requirements/cli.md"),
}

def _fold_search(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))

def _planning_context(root: Path, objective: str, inventory: tuple[str, ...]):
    """Select bounded, local planning references; CCG is read only when already indexed."""
    folded_objective = _fold_search(objective)
    words = {word for word in re.findall(r"[a-z0-9_-]+", folded_objective)
             if len(word) > 2 and word not in _CONTEXT_STOPWORDS}
    inventory_set = set(inventory)
    selected: list[str] = []
    domains = [name for name, triggers in _CONTEXT_DOMAINS.items()
               if any(trigger in folded_objective for trigger in triggers)]
    for path in ("AGENTS.md", "README.md", "docs/requirements/index.md"):
        if path in inventory_set:
            selected.append(path)
    for domain in domains:
        selected.extend(path for path in _DOMAIN_FILES[domain] if path in inventory_set)
    scored = []
    for path in inventory:
        folded_path = _fold_search(path.replace("_", " ").replace("-", " "))
        overlap = sum(1 for word in words if word in folded_path)
        if overlap:
            scored.append((-overlap, path.casefold(), path))
    selected.extend(item[2] for item in sorted(scored)[:80])
    candidate_files = tuple(dict.fromkeys(selected))[:120]

    excerpts: list[dict[str, str]] = []
    for path in candidate_files:
        if not (path == "AGENTS.md" or path == "README.md"
                or path.startswith("docs/requirements/") or path in {"docs/apl.md"}):
            continue
        source = root.joinpath(*PurePosixPath(path).parts)
        try:
            if source.is_symlink() or source.stat().st_size > 128 * 1024:
                continue
            lines = source.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        if path == "AGENTS.md":
            excerpt = "\n".join(lines)[:5000]
        else:
            hits = [index for index, line in enumerate(lines)
                    if any(word in _fold_search(line) for word in words)]
            chosen: set[int] = set()
            for index in hits[:30]:
                chosen.update(range(max(0, index - 1), min(len(lines), index + 2)))
            if not chosen:
                chosen.update(range(min(12, len(lines))))
            excerpt = "\n".join(f"{index + 1}: {lines[index]}" for index in sorted(chosen))[:6000]
        if excerpt:
            excerpts.append({"path": path, "sha256": _file_digest(source), "text": excerpt})
        if len(excerpts) >= 6:
            break

    graph_context = None
    try:
        from agentflow.ccg_integration import CodeGraphService
        graph = CodeGraphService(root)
        status = graph.status()
        if status.get("indexed") is True:
            matches = graph.search(objective, limit=12).get("results", [])
            graph_context = {"status": status.get("freshness"),
                             "generation": status.get("graph_generation"),
                             "matches": [{key: match.get(key) for key in ("path", "name", "qualified_name", "kind", "line")}
                                         for match in matches[:12] if isinstance(match, dict)]}
            graph_paths = [match.get("path") for match in graph_context["matches"]
                           if isinstance(match.get("path"), str) and match["path"] in inventory_set]
            candidate_files = tuple(dict.fromkeys((*graph_paths, *candidate_files)))[:120]
    except (ImportError, OSError, ValueError, RuntimeError):
        graph_context = None
    return candidate_files, tuple(excerpts), graph_context


def create_context(root: Path, objective: str) -> InitialPlanningContext:
    objective = objective.strip()
    if not objective:
        raise InitialPlanningError("objective_length_invalid")
    root = root.resolve(strict=True)
    inventory, technologies, workspace_digest = _workspace_inventory(root)
    if not inventory:
        raise InitialPlanningError("workspace_has_no_safe_files_to_plan")
    strategy = detect_validation_strategy(root)
    allowed = {item.split("/", 1)[0] for item in inventory}
    if "python" in technologies:
        allowed.update(("src", "tests"))
    validation_scope = set()
    config_names = {"pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini",
                    "package.json", "package-lock.json", "npm-shrinkwrap.json",
                    "yarn.lock", "pnpm-lock.yaml", "tsconfig.json"}
    for item in inventory:
        path = PurePosixPath(item)
        if path.name.casefold() in config_names:
            validation_scope.add(path.parts[0])
        if ((path.name.casefold().startswith("test_") and path.suffix.casefold() == ".py")
                or path.name.casefold().endswith(("_test.py", ".test.js", ".test.jsx",
                                                  ".test.ts", ".test.tsx", ".spec.js",
                                                  ".spec.jsx", ".spec.ts", ".spec.tsx"))):
            validation_scope.add(path.parts[0])
    for check in strategy.checks:
        if check.package_directory:
            validation_scope.add(check.package_directory.split("/", 1)[0])
    validation_scope &= allowed
    allowed = {item for item in allowed if item and not _sensitive_path(item)}
    if not allowed:
        raise InitialPlanningError("workspace_has_no_safe_initial_scope")
    candidates, excerpts, graph_context = _planning_context(root, objective, inventory)
    return InitialPlanningContext(objective, root, inventory, technologies,
                                  tuple(sorted(allowed)), workspace_digest, strategy,
                                  tuple(sorted(validation_scope)), candidate_files=candidates,
                                  relevant_context=excerpts, code_graph_context=graph_context)


def _require_text(value: Any, where: str, *, max_bytes: int = 2048) -> str:
    if (type(value) is not str or not value.strip() or len(value.encode("utf-8")) > max_bytes
            or any(ord(char) < 32 and char not in "\n\t" for char in value)):
        raise InitialPlanningError(f"initial_plan_{where}_invalid")
    return value.strip()


def _id(value: Any, where: str) -> str:
    if type(value) is not str or not _ID.fullmatch(value):
        raise InitialPlanningError(f"initial_plan_{where}_invalid")
    return value


def normalize_initial_plan_ids(data: Any, workspace: Path) -> tuple[Any, tuple[dict, ...]]:
    """Normalize operational IDs without changing task intent or relationships.

    Invalid IDs and IDs already present in accepted historical plans are mapped
    deterministically. Dependency references follow the exact old ID mapping;
    ambiguous duplicates are left for the normal validator to reject.
    """
    import copy
    if type(data) is not dict or type(data.get("tasks")) is not list:
        return data, ()
    historical = _historical_task_ids(workspace)
    normalized = copy.deepcopy(data)
    tasks = normalized["tasks"]
    old_counts: dict[str, int] = {}
    for task in tasks:
        if type(task) is dict and type(task.get("id")) is str:
            old_counts[task["id"]] = old_counts.get(task["id"], 0) + 1
    mapping: dict[str, str] = {}
    reserved = set(historical)
    changes = []
    for index, task in enumerate(tasks):
        if type(task) is not dict or type(task.get("id")) is not str:
            continue
        original = task["id"]
        if _ID.fullmatch(original) and original not in reserved:
            reserved.add(original)
            continue
        if old_counts[original] > 1:
            continue  # references are ambiguous; validator must reject safely
        title = task.get("title", "")
        title_text = title.casefold() if type(title) is str else ""
        stem = re.sub(r"[^a-z0-9]+", "-", title_text).strip("-")[:32]
        base = stem if stem and stem[0].isalpha() else f"task-{index + 1}"
        candidate, suffix = base[:48], 1
        while candidate in reserved:
            suffix += 1
            tail = f"-{suffix}"
            candidate = base[:48-len(tail)] + tail
        task["id"] = candidate
        mapping[original] = candidate
        reserved.add(candidate)
        changes.append({"field": f"tasks[{index}].id", "from": original, "to": candidate})
    if mapping:
        for task in tasks:
            if type(task) is dict and type(task.get("depends_on")) is list:
                task["depends_on"] = [mapping.get(dep, dep) if type(dep) is str else dep
                                       for dep in task["depends_on"]]
    for task_index, task in enumerate(tasks):
        if type(task) is not dict or type(task.get("acceptance_criteria")) is not list:
            continue
        criteria = task["acceptance_criteria"]
        counts: dict[str, int] = {}
        for item in criteria:
            if type(item) is dict and type(item.get("id")) is str:
                counts[item["id"]] = counts.get(item["id"], 0) + 1
        criterion_map = {}
        criterion_reserved = set()
        for criterion_index, item in enumerate(criteria):
            if type(item) is not dict or type(item.get("id")) is not str:
                continue
            original = item["id"]
            if _ID.fullmatch(original) and original not in criterion_reserved:
                criterion_reserved.add(original)
                continue
            if counts[original] > 1:
                continue
            base = re.sub(r"[^a-z0-9]+", "-", str(item.get("description", "")).casefold()).strip("-")[:32]
            if not base or not base[0].isalpha():
                base = f"criterion-{criterion_index + 1}"
            candidate, suffix = base[:48], 1
            while candidate in criterion_reserved:
                suffix += 1
                tail = f"-{suffix}"
                candidate = base[:48-len(tail)] + tail
            item["id"] = candidate
            criterion_map[original] = candidate
            criterion_reserved.add(candidate)
            changes.append({"field": f"tasks[{task_index}].acceptance_criteria[{criterion_index}].id",
                            "from": original, "to": candidate})
        if criterion_map:
            for check in task.get("artifact_checks", []):
                if (type(check) is dict and type(check.get("criterion_id")) is str
                        and check.get("criterion_id") in criterion_map):
                    check["criterion_id"] = criterion_map[check["criterion_id"]]
        for check_index, check in enumerate(task.get("artifact_checks", [])):
            if (type(check) is dict and type(check.get("kind")) is str
                    and check.get("kind") in {"exists", "nonempty", "json"}
                    and type(check.get("expected")) is str and check["expected"]):
                changes.append({"field": f"tasks[{task_index}].artifact_checks[{check_index}].expected",
                                "from": "<non-empty>", "to": ""})
                check["expected"] = ""
    return normalized, tuple(changes)


def validate_initial_plan(data: Any, context: InitialPlanningContext) -> dict:
    expected_top = {"schema_version", "title", "rationale", "tasks", "completion_condition"}
    if not isinstance(data, dict) or set(data) != expected_top or data.get("schema_version") != 1:
        raise InitialPlanningError("initial_plan_schema_invalid")
    title = _require_text(data["title"], "title", max_bytes=160)
    rationale = _require_text(data["rationale"], "rationale", max_bytes=2048)
    completion = _require_text(data["completion_condition"], "completion_condition", max_bytes=1024)
    raw_tasks = data["tasks"]
    if not isinstance(raw_tasks, list) or not 1 <= len(raw_tasks) <= 12:
        raise InitialPlanningError("initial_plan_task_count_invalid")
    tasks = []
    seen = set()
    for index, raw in enumerate(raw_tasks):
        required = {"id", "title", "description", "depends_on", "paths", "acceptance_criteria"}
        if (not isinstance(raw, dict) or not required <= set(raw)
                or set(raw) - (required | {"artifact_checks"})):
            raise InitialPlanningError(f"initial_plan_task_{index}_schema_invalid")
        task_id = _id(raw["id"], f"task_{index}_id")
        if task_id in seen:
            raise InitialPlanningError("initial_plan_task_id_duplicate")
        seen.add(task_id)
        task_title = _require_text(raw["title"], f"task_{task_id}_title", max_bytes=160)
        description = _require_text(raw["description"], f"task_{task_id}_description")
        dependencies = raw["depends_on"]
        paths = raw["paths"]
        criteria = raw["acceptance_criteria"]
        if (not isinstance(dependencies, list) or len(dependencies) > 12
                or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in dependencies)
                or len(set(dependencies)) != len(dependencies)):
            raise InitialPlanningError(f"initial_plan_task_{task_id}_dependencies_invalid")
        if (not isinstance(paths, list) or not 1 <= len(paths) <= 32
                or any(type(item) is not str or item not in context.allowed_paths for item in paths)
                or len(set(paths)) != len(paths)):
            raise InitialPlanningError(f"initial_plan_task_{task_id}_scope_invalid")
        if not isinstance(criteria, list) or not 1 <= len(criteria) <= 8:
            raise InitialPlanningError(f"initial_plan_task_{task_id}_criteria_invalid")
        normalized_criteria = []
        criterion_ids = set()
        for criterion_index, criterion in enumerate(criteria):
            if not isinstance(criterion, dict) or set(criterion) != {"id", "description"}:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_criterion_schema_invalid")
            criterion_id = _id(criterion["id"], f"task_{task_id}_criterion_{criterion_index}")
            if criterion_id in criterion_ids:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_criterion_duplicate")
            criterion_ids.add(criterion_id)
            normalized_criteria.append((criterion_id,
                                       _require_text(criterion["description"],
                                                     f"task_{task_id}_criterion_description", max_bytes=1024)))
        artifacts = raw.get("artifact_checks", [])
        if not isinstance(artifacts, list) or len(artifacts) > 16:
            raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_checks_invalid")
        normalized_artifacts, artifact_criteria = [], set()
        for artifact_index, artifact in enumerate(artifacts):
            if (not isinstance(artifact, dict)
                    or set(artifact) != {"criterion_id", "path", "kind", "expected"}):
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_schema_invalid")
            criterion_id = _id(artifact["criterion_id"],
                               f"task_{task_id}_artifact_{artifact_index}_criterion")
            if criterion_id not in criterion_ids or criterion_id in artifact_criteria:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_criterion_invalid")
            artifact_path = _require_text(artifact["path"],
                                          f"task_{task_id}_artifact_{artifact_index}_path", max_bytes=512)
            pure = PurePosixPath(artifact_path)
            if (pure.is_absolute() or not pure.parts or ".." in pure.parts
                    or "\\" in artifact_path or _sensitive_path(artifact_path)
                    or pure.parts[0] not in context.allowed_paths):
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_path_invalid")
            kind = artifact["kind"]
            if type(kind) is not str or kind not in {"exists", "nonempty", "json", "contains", "contains_casefolded"}:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_kind_invalid")
            expected = artifact["expected"]
            if type(expected) is not str or len(expected.encode("utf-8")) > 1024:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_expected_invalid")
            if kind in {"contains", "contains_casefolded"} and not expected:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_expected_required")
            if kind not in {"contains", "contains_casefolded"} and expected:
                raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_unexpected_value")
            artifact_criteria.add(criterion_id)
            normalized_artifacts.append({"criterion_id": criterion_id, "path": artifact_path,
                                         "kind": kind, "expected": expected})
            paths = sorted(set(paths) | {pure.parts[0]})
        if not artifact_criteria.issubset(criterion_ids):
            raise InitialPlanningError(f"initial_plan_task_{task_id}_artifact_criterion_invalid")
        paths = sorted(set(paths) | set(context.validation_scope_paths))
        if len(paths) > 32:
            raise InitialPlanningError(f"initial_plan_task_{task_id}_scope_limit_exceeded")
        tasks.append({"id": task_id, "title": task_title, "description": description,
                      "depends_on": sorted(dependencies), "paths": sorted(paths),
                      "criteria": normalized_criteria, "artifact_checks": normalized_artifacts})
        planned_task = tasks[-1]
        covered = artifact_criteria | {
            criterion for check in _task_validation_checks(
                context.strategy.checks, planned_task, context.inventory)
            for criterion in check.criterion_ids
        }
        missing_evidence = criterion_ids - covered
        if missing_evidence:
            raise InitialPlanningError(
                f"initial_plan_task_{task_id}_validation_evidence_missing:"
                + ",".join(sorted(missing_evidence)))
    if any(dep not in seen for task in tasks for dep in task["depends_on"]):
        raise InitialPlanningError("initial_plan_dependency_missing")
    if any(dep == task["id"] for task in tasks for dep in task["depends_on"]):
        raise InitialPlanningError("initial_plan_dependency_self_reference")
    dependencies = {task["id"]: task["depends_on"] for task in tasks}
    visiting, visited = set(), set()

    def visit(task_id):
        if task_id in visiting:
            raise InitialPlanningError("initial_plan_dependency_cycle")
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency in dependencies[task_id]:
            visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in dependencies:
        visit(task_id)
    return {"title": title, "rationale": rationale, "completion_condition": completion,
            "tasks": tasks}


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


_TEST_SUFFIXES = (".test.py", "_test.py", ".test.js", ".test.jsx", ".test.ts",
                 ".test.tsx", ".spec.js", ".spec.jsx", ".spec.ts", ".spec.tsx")


def _is_test_path(path: str) -> bool:
    name = Path(path).name.casefold()
    return (name.startswith("test_") and name.endswith(".py")
            or name.endswith(_TEST_SUFFIXES))


def _documentation_only_task(task: dict) -> bool:
    paths = [*task.get("paths", ()),
             *(item.get("path", "") for item in task.get("artifact_checks", ())
               if isinstance(item, dict))]
    paths = [path.replace("\\", "/").strip("/").casefold() for path in paths if path]
    if not paths:
        return False
    prose_suffixes = (".md", ".mdx", ".rst", ".txt", ".adoc")
    return all(path == "docs" or path.startswith("docs/") or
               ("/" not in path and path.endswith(prose_suffixes)) for path in paths)


def _python_dependency_graph(root: Path, inventory: tuple[str, ...]) -> tuple[dict[str, list[str]], bool]:
    """Map local Python imports for ATI; return uncertain when static edges are incomplete."""
    module_paths: dict[str, str] = {}
    source_files = [path for path in inventory if path.endswith(".py")]
    for relative in source_files:
        parts = list(PurePosixPath(relative).parts)
        if parts and parts[0] == "src":
            parts.pop(0)
        if parts and parts[-1].endswith(".py"):
            parts[-1] = parts[-1][:-3]
        if parts and parts[-1] == "__init__":
            parts.pop()
        if parts:
            module_paths[".".join(parts)] = relative

    graph: dict[str, list[str]] = {}
    uncertain = False
    for relative in source_files:
        try:
            tree = ast.parse((root / PurePosixPath(relative)).read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, SyntaxError):
            uncertain = True
            continue
        dependencies: set[str] = set()
        dynamic_imports = False
        module = next((name for name, path in module_paths.items() if path == relative), "")
        package = module.split(".") if PurePosixPath(relative).name == "__init__.py" else module.split(".")[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    prefix = package[:max(0, len(package) - node.level + 1)]
                    base = ".".join((*prefix, base)) if base else ".".join(prefix)
                imported = [base] if base else []
                imported.extend(f"{base}.{item.name}" for item in node.names
                                if item.name != "*")
            else:
                if isinstance(node, ast.Call) and (
                        (isinstance(node.func, ast.Name)
                         and node.func.id in {"__import__", "exec", "eval"})
                        or (isinstance(node.func, ast.Attribute)
                            and node.func.attr == "import_module")):
                    literal_module = (node.args[0].value if node.args
                                      and isinstance(node.args[0], ast.Constant)
                                      and isinstance(node.args[0].value, str)
                                      else None)
                    if literal_module in module_paths:
                        dependencies.add(module_paths[literal_module])
                    elif literal_module is None:
                        dynamic_imports = True
                continue
            for name in imported:
                if name in module_paths:
                    dependencies.add(module_paths[name])
        if dynamic_imports:
            # Dynamic loading can hide edges; connect this node to all local
            # modules so only tests depending on it widen when those modules change.
            dependencies.update(module_paths.values())
        graph[relative] = sorted(dependencies)
    if any(not path.endswith(".py") for path in inventory if _is_test_path(path)):
        uncertain = True
    return graph, uncertain


_TEST_STOPWORDS = {"add", "and", "the", "for", "with", "from", "when", "after",
                   "before", "existing", "requested", "project", "tests", "test",
                   "focused", "behavior", "criteria", "criterion", "verify", "verification",
                   "implement", "implementation", "feature", "task", "code", "changes"}


def _task_validation_checks(checks: tuple[ValidationCheck, ...], task: dict,
                            inventory: tuple[str, ...], *, root: Path | None = None) -> tuple[ValidationCheck, ...]:
    """Bind each task gate only to tests named by its deliverables or affected modules."""
    artifacts = task.get("artifact_checks", ())
    documentation_only = _documentation_only_task(task)
    artifact_paths = [item.get("path", "") for item in artifacts if isinstance(item, dict)]
    test_paths = [path for path in artifact_paths if _is_test_path(path)]
    candidates = [path for path in inventory if _is_test_path(path)]
    source_stems = {Path(path).stem.casefold().removeprefix("test_").removesuffix("_test")
                    for path in artifact_paths
                    if path.casefold().endswith((".py", ".js", ".jsx", ".ts", ".tsx"))
                    and not _is_test_path(path)}
    for candidate in candidates:
        stem = Path(candidate).stem.casefold().removeprefix("test_").removesuffix("_test")
        if stem in source_stems or any(source and source in stem for source in source_stems):
            test_paths.append(candidate)
    criteria = task.get("criteria", task.get("acceptance_criteria", ()))
    criterion_tokens = {}
    for item in criteria:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            criterion_tokens[str(item[0])] = set(re.findall(
                r"[a-z0-9]+", f"{item[0]} {item[1]}".casefold())) - _TEST_STOPWORDS
        elif isinstance(item, dict):
            criterion_tokens[str(item.get("id", ""))] = set(re.findall(
                r"[a-z0-9]+", f"{item.get('id', '')} {item.get('description', '')}".casefold())) - _TEST_STOPWORDS
    matched = {criterion for criterion, words in criterion_tokens.items()
               if words and any(words & set(re.findall(
                   r"[a-z0-9]+", Path(path).stem.casefold())) for path in test_paths)}
    if len(criterion_tokens) > 1:
        scoped_roots = tuple(task.get("paths", ()))
        test_root = next((root for root in scoped_roots
                          if root.casefold() in {"tests", "test", "__tests__"}), "")
        if test_root:
            test_paths.extend(f"{test_root}/test_{criterion.replace('-', '_')}.py"
                              for criterion in criterion_tokens if criterion not in matched)
            test_paths = list(dict.fromkeys(test_paths))[:8]
    if not test_paths:
        fields = [task.get("id", ""), task.get("title", "")]
        fields.extend(f"{item[0]} {item[1]}" for item in task.get("criteria", ())
                      if isinstance(item, (tuple, list)) and len(item) >= 2)
        fields.extend(item.get("id", "") + " " + item.get("description", "")
                      for item in task.get("acceptance_criteria", ()) if isinstance(item, dict))
        tokens = {part for field in fields for part in re.findall(r"[a-z0-9]+", field.casefold())
                  if len(part) > 2 and part not in _TEST_STOPWORDS}
        scored = []
        for path in candidates:
            stem = Path(path).stem.casefold().replace("test_", "").replace("_test", "")
            stem_tokens = set(re.findall(r"[a-z0-9]+", stem))
            score = len(tokens & stem_tokens)
            if score >= 1:
                scored.append((score, path))
        test_paths.extend(path for _score, path in sorted(scored, key=lambda item: (-item[0], item[1]))[:4])
        if not test_paths:
            scoped_roots = tuple(task.get("paths", ()))
            test_root = next((root for root in scoped_roots
                              if root.casefold() in {"tests", "test", "__tests__"}), "")
            if test_root:
                if len(criterion_tokens) == 1 and candidates:
                    test_paths = [path for path in candidates
                                  if path == test_root or path.startswith(test_root.rstrip("/") + "/")]
                else:
                    test_paths = [f"{test_root}/test_{criterion.replace('-', '_')}.py"
                                  for criterion in criterion_tokens]
    test_paths = list(dict.fromkeys(test_paths))[:8]
    if test_paths:
        from agentflow.validation.ati import AdaptiveTestIntelligence
        dependency_graph, uncertain_graph = ({}, True) if root is None else _python_dependency_graph(
            root, inventory)
        changed_paths = list(dict.fromkeys(
            [*artifact_paths, *(str(path) for path in task.get("paths", ()))]))
        selected_by_ati = AdaptiveTestIntelligence.select_tests(
            changed_paths, test_paths, uncertain=uncertain_graph or not changed_paths,
            dependencies=dependency_graph)
        selected_set = set(selected_by_ati)
        # ATI may narrow execution only when every mandatory acceptance criterion
        # remains covered by the narrowed set; otherwise keep the conservative set.
        selected_criteria = {criterion for criterion, words in criterion_tokens.items()
                             if words and any(words & set(re.findall(
                                 r"[a-z0-9]+", Path(path).stem.casefold()))
                                              for path in selected_set)}
        if len(selected_criteria) == len(criterion_tokens):
            test_paths = [path for path in test_paths if path in selected_set]
    selected: list[ValidationCheck] = []
    dependency_paths = set(test_paths) | set(artifact_paths)
    for raw_root in task.get("paths", ()):
        normalized_root = PurePosixPath(str(raw_root).replace("\\", "/")).as_posix().rstrip("/")
        if normalized_root and normalized_root != ".":
            dependency_paths.update(path for path in inventory
                                    if path == normalized_root
                                    or path.startswith(normalized_root + "/"))
    dependency_paths.update(path for path in inventory
                            if PurePosixPath(path).name in {
                                "pyproject.toml", "pytest.ini", "setup.cfg", "conftest.py"})
    for check in checks:
        if check.check_id == "python-pytest":
            if documentation_only:
                continue
            if test_paths:
                covered = tuple(criterion for criterion, tokens in criterion_tokens.items()
                                if any(len(tokens & set(re.findall(
                                    r"[a-z0-9]+", Path(path).stem.casefold()))) >= 1
                                       for path in test_paths))
                if (not covered and len(criterion_tokens) == 1
                        and (any(path in artifact_paths for path in test_paths)
                             or any(any(path == root or path.startswith(root.rstrip("/") + "/")
                                        for root in task.get("paths", ()))
                                     for path in test_paths))):
                    covered = tuple(criterion_tokens)
                if not covered:
                    continue
                selected.append(replace(check, label="pytest " + ", ".join(test_paths),
                                        arguments=(*check.arguments, *test_paths),
                                        criterion_ids=covered,
                                        dependency_paths=tuple(sorted(dependency_paths))))
            continue
        if check.check_id == "python-unittest":
            continue
        package = check.package_directory.rstrip("/")
        related = any(not package or path == package or path.startswith(package + "/")
                      for path in artifact_paths)
        if related and test_paths:
            selected.append(replace(check, dependency_paths=tuple(sorted(dependency_paths))))
    return tuple(selected)


def _task_validation_coverage(task: dict, checks: tuple[ValidationCheck, ...]) -> set[str]:
    return ({item.get("criterion_id") for item in task.get("artifact_checks", ())}
            | {criterion for check in checks for criterion in check.criterion_ids})


def plan_toml_documents(data: dict, context: InitialPlanningContext) -> tuple[str, str]:
    project_slug = re.sub(r"[^a-z0-9-]+", "-", context.workspace.name.casefold()).strip("-")
    project_id = (project_slug[:40] or "local-project")
    spec_lines = ["schema_version = 2", f"project_id = {_toml_string(project_id)}",
                  f"title = {_toml_string(data['title'])}",
                  f"objective = {_toml_string(context.objective)}", "",
                  "[[acceptance_criteria]]", 'id = "objective-complete"',
                  f"description = {_toml_string(data['completion_condition'])}", "",
                  "[validation]"]
    task_lines = ["schema_version = 3"]
    for task in data["tasks"]:
        command_id = f"verify-{task['id']}"
        criterion_ids = [item[0] for item in task["criteria"]]
        criteria_json = json.dumps(criterion_ids, separators=(",", ":"))
        task_checks = _task_validation_checks(context.strategy.checks, task, context.inventory,
                                              root=context.workspace)
        planned_tests = {}
        for check in task_checks:
            if check.check_id != "python-pytest":
                continue
            for criterion in check.criterion_ids:
                for path in check.arguments:
                    if _is_test_path(path) and path not in context.inventory:
                        planned_tests.setdefault(criterion, set()).add(path)
        task_description = task["description"]
        if planned_tests:
            planned_test_lines = sorted({path for paths in planned_tests.values() for path in paths})
            task_description += (
                "\n\nCreate these planned functional tests as part of this task; "
                "the acceptance gate will execute them:\n" + "\n".join(planned_test_lines))
        checks_json = base64.urlsafe_b64encode(json.dumps(
            [item.to_mapping() for item in task_checks],
            sort_keys=True, separators=(",", ":")).encode("utf-8")).decode("ascii")
        artifacts_json = base64.urlsafe_b64encode(json.dumps(
            task["artifact_checks"], sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).decode("ascii")
        timeout_seconds = min(1860, max((item.timeout_seconds for item in task_checks), default=60) + 60)
        arguments = ["-m", "agentflow.validation.objective_gate", "--gate-id", "{gate_id}",
                     "--definition-revision", "{definition_revision}", "--snapshot-digest",
                     "{snapshot_digest}", "--criteria-json", criteria_json,
                     "--checks-b64", checks_json, "--artifacts-b64", artifacts_json]
        argument_text = ", ".join(_toml_string(item) for item in arguments)
        spec_lines.extend([
            "[[validation.commands]]", f"id = {_toml_string(command_id)}",
            f"platform = {_toml_string(context.strategy.host_platform)}",
            f"executable = {_toml_string(context.strategy.agentflow_executable)}",
            f"sha256 = {_toml_string(context.strategy.agentflow_executable_digest)}",
            f"arguments = [{argument_text}]", 'working_directory = "snapshot"',
            f"version = {_toml_string(platform.python_version())}", "",
        ])
        task_lines.extend([
            "", "[[tasks]]", f"id = {_toml_string(task['id'])}",
            f"title = {_toml_string(task['title'])}",
            f"description = {_toml_string(task_description)}",
            "depends_on = [" + ", ".join(_toml_string(item) for item in task["depends_on"]) + "]",
            "versioned_paths = [" + ", ".join(_toml_string(item) for item in task["paths"]) + "]",
        ])
        for criterion_id, description in task["criteria"]:
            task_lines.extend(["", "[[tasks.acceptance_criteria]]",
                               f"id = {_toml_string(criterion_id)}",
                               f"description = {_toml_string(description)}"])
        task_lines.extend(["", "[[tasks.gates]]",
                           f"id = {_toml_string('gate-' + task['id'])}",
                           "version = 1",
                           "criterion_ids = [" + ", ".join(_toml_string(item) for item in criterion_ids) + "]",
                           f"command_id = {_toml_string(command_id)}", "required = true",
                           f"timeout_seconds = {timeout_seconds}", "output_limit_bytes = 8388608"])
    return "\n".join(spec_lines).rstrip() + "\n", "\n".join(task_lines).lstrip() + "\n"


def write_generated_plan(directory: Path, data: dict,
                         context: InitialPlanningContext):
    from agentflow.planning import load_plan
    from agentflow.planning.loader import PlanError
    from agentflow.planning.models import Criterion, GateDefinition, Task, AllowlistedCommand, Specification, Plan

    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        raise InitialPlanningError("generated_plan_directory_symlink_forbidden")
    spec_path, tasks_path = directory / "spec.toml", directory / "tasks.toml"
    if spec_path.exists() or tasks_path.exists():
        if spec_path.is_file() and tasks_path.is_file():
            try:
                current = load_plan(directory)
                if current.specification.objective == context.objective:
                    return current
            except (PlanError, OSError, ValueError):
                pass
        raise InitialPlanningError("generated_plan_destination_conflict_preserved")
    spec_text, tasks_text = plan_toml_documents(data, context)
    staging = directory / (".initial-plan-stage-" + hashlib.sha256(
        (context.objective + context.workspace_digest).encode()).hexdigest()[:12])
    if staging.exists() or staging.is_symlink():
        if staging.is_symlink() or not staging.is_dir():
            raise InitialPlanningError("generated_plan_staging_conflict_preserved")
        try:
            staged_plan = load_plan(staging)
        except (PlanError, OSError, ValueError) as exc:
            raise InitialPlanningError("generated_plan_staging_invalid_preserved") from exc
        if (staged_plan.specification.objective != context.objective
                or not _run_ready(staged_plan)
                or spec_path.exists() or tasks_path.exists()):
            raise InitialPlanningError("generated_plan_staging_conflict_preserved")
        with spec_path.open("xb") as stream:
            stream.write((staging / "spec.toml").read_bytes())
        with tasks_path.open("xb") as stream:
            stream.write((staging / "tasks.toml").read_bytes())
        return load_plan(directory)
    staging.mkdir(exist_ok=False)
    try:
        (staging / "spec.toml").write_text(spec_text, encoding="utf-8", newline="\n")
        (staging / "tasks.toml").write_text(tasks_text, encoding="utf-8", newline="\n")
        plan = load_plan(staging)
        # Publishing uses exclusive creation so interrupted or concurrent
        # writers never replace an existing project-owned definition.
        with spec_path.open("xb") as stream:
            stream.write(spec_text.encode("utf-8"))
        with tasks_path.open("xb") as stream:
            stream.write(tasks_text.encode("utf-8"))
        return load_plan(directory)
    except Exception:
        # Keep the staging directory as a local recovery artifact; no existing
        # project file is removed or overwritten.
        raise


def persist_plan_manifest(root: Path, request_id: str, *, status: str,
                          objective_digest: str, plan_directory: Path | None = None,
                          plan_digest: str = "", detail: str = "") -> Path:
    if status not in {"planning", "planned", "failed"}:
        raise InitialPlanningError("objective_plan_manifest_state_invalid")
    control = root / ".agentflow"
    if control.is_symlink():
        raise InitialPlanningError("agentflow_control_directory_symlink_forbidden")
    directory = control / "objective-runs"
    if directory.is_symlink():
        raise InitialPlanningError("objective_run_manifest_directory_symlink_forbidden")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{request_id}.json"
    if target.is_symlink():
        raise InitialPlanningError("objective_plan_manifest_symlink_forbidden")
    events = []
    if target.exists():
        try:
            previous = json.loads(target.read_text(encoding="utf-8"))
            if previous.get("request_id") != request_id or previous.get("objective_digest") != objective_digest:
                raise InitialPlanningError("objective_plan_manifest_conflict")
            events = previous.get("events", [])
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            raise InitialPlanningError("objective_plan_manifest_invalid_preserved") from exc
    events.append({"state": status, "detail": detail[:160],
                   "plan_digest": plan_digest,
                   "plan_directory": str(plan_directory.resolve()) if plan_directory else ""})
    payload = {"schema_version": 1, "request_id": request_id,
               "objective_digest": objective_digest, "status": status,
               "plan_directory": str(plan_directory.resolve()) if plan_directory else "",
               "plan_digest": plan_digest, "events": events[-32:]}
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, target)
    return target


def load_plan_manifest(root: Path, request_id: str) -> dict | None:
    path = root / ".agentflow" / "objective-runs" / f"{request_id}.json"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InitialPlanningError("objective_plan_manifest_invalid_preserved") from exc
    if (data.get("schema_version") != 1 or data.get("request_id") != request_id
            or data.get("status") not in {"planning", "planned", "failed"}):
        raise InitialPlanningError("objective_plan_manifest_invalid_preserved")
    return data


def _plan_token(plan) -> str:
    return f"spec:{plan.spec_digest};tasks:{plan.tasks_digest}"


def _run_ready(plan) -> bool:
    platform_name = "windows" if os.name == "nt" else "linux"
    commands = {command.command_id for command in plan.specification.validation_commands
                if command.platform == platform_name}
    return bool(plan.tasks) and all(
        task.gates and task.acceptance_criteria and task.versioned_paths
        and {criterion.id for criterion in task.acceptance_criteria}
        <= {criterion for gate in task.gates for criterion in gate.criterion_ids}
        and all(gate.command_id in commands for gate in task.gates if gate.required)
        for task in plan.tasks)


def prepare_objective_plan(root: Path, objective: str, request_id: str,
                           planner) -> tuple[Any, Path, str]:
    """Recover or create one immutable plan without replacing workspace TOMLs."""
    control = root / ".agentflow"
    if control.is_symlink():
        raise InitialPlanningError("agentflow_control_directory_symlink_forbidden")
    control.mkdir(parents=True, exist_ok=True)
    objective_digest = hashlib.sha256(objective.encode("utf-8")).hexdigest()
    prior = load_plan_manifest(root, request_id)
    if prior and prior.get("status") == "planned":
        directory = Path(prior.get("plan_directory", "")).resolve(strict=True)
        if directory != control.resolve() and control.resolve() not in directory.parents:
            raise InitialPlanningError("objective_plan_directory_outside_agentflow_state")
        plan = load_plan(directory)
        if (plan.specification.objective != objective or not _run_ready(plan)
                or _plan_token(plan) != prior.get("plan_digest")):
            raise InitialPlanningError("persisted_objective_plan_integrity_mismatch")
        return plan, directory, request_id

    spec_path, tasks_path = control / "spec.toml", control / "tasks.toml"
    if spec_path.is_symlink() or tasks_path.is_symlink():
        raise InitialPlanningError("project_plan_symlink_forbidden")
    plan = None
    target = control
    if spec_path.is_file() and tasks_path.is_file():
        try:
            existing = load_plan(control)
        except Exception:
            existing = None
        if existing and existing.specification.objective == objective and _run_ready(existing):
            plan = existing
        else:
            target = control / "objective-plans" / request_id
    elif spec_path.exists() or tasks_path.exists():
        # Preserve a partial/manual configuration and isolate the new run plan.
        target = control / "objective-plans" / request_id

    context = create_context(root, objective) if plan is None else None
    persist_plan_manifest(root, request_id, status="planning",
                          objective_digest=objective_digest, detail="initial_plan_started")
    if plan is None:
        if not context.allowed_paths:
            raise InitialPlanningError("initial_plan_workspace_context_insufficient")
        try:
            staging = target / (".initial-plan-stage-" + hashlib.sha256(
                (context.objective + context.workspace_digest).encode()).hexdigest()[:12])
            if staging.exists() or staging.is_symlink():
                if staging.is_symlink() or not staging.is_dir():
                    raise InitialPlanningError("generated_plan_staging_conflict_preserved")
                try:
                    staged = load_plan(staging)
                except Exception as exc:
                    raise InitialPlanningError("generated_plan_staging_invalid_preserved") from exc
                if staged.specification.objective != objective or not _run_ready(staged):
                    raise InitialPlanningError("generated_plan_staging_conflict_preserved")
                if (target / "spec.toml").exists() or (target / "tasks.toml").exists():
                    raise InitialPlanningError("generated_plan_partial_publication_preserved")
                with (target / "spec.toml").open("xb") as stream:
                    stream.write((staging / "spec.toml").read_bytes())
                with (target / "tasks.toml").open("xb") as stream:
                    stream.write((staging / "tasks.toml").read_bytes())
                plan = load_plan(target)
            if plan is None:
                proposed = planner.plan_initial(context)
                if (target / "spec.toml").exists() or (target / "tasks.toml").exists():
                    try:
                        existing = load_plan(target)
                        if (existing.specification.objective == objective and _run_ready(existing)):
                            plan = existing
                    except Exception:
                        # Keep the interrupted/invalid target; use a new attempt dir.
                        attempt = 2
                        candidate = target.with_name(target.name + f"-attempt-{attempt}")
                        while candidate.exists():
                            attempt += 1
                            candidate = target.with_name(target.name + f"-attempt-{attempt}")
                        target = candidate
                if plan is None:
                    plan = write_generated_plan(target, proposed, context)
        except Exception as exc:
            persist_plan_manifest(root, request_id, status="failed",
                                  objective_digest=objective_digest,
                                  plan_directory=target if target.exists() else None,
                                  detail=type(exc).__name__)
            raise
    if not _run_ready(plan):
        persist_plan_manifest(root, request_id, status="failed",
                              objective_digest=objective_digest,
                              plan_directory=target, plan_digest=_plan_token(plan),
                              detail="initial_plan_missing_acceptance_gate")
        raise InitialPlanningError("initial_plan_missing_independent_acceptance_gate")
    persist_plan_manifest(root, request_id, status="planned",
                          objective_digest=objective_digest, plan_directory=target,
                          plan_digest=_plan_token(plan), detail="initial_plan_persisted")
    return plan, target, request_id
