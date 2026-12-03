"""Run a pinned set of project checks and objective artifact assertions."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath


def _json_list(value: str, name: str):
    try:
        result = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name}_json_invalid") from exc
    if not isinstance(result, list):
        raise ValueError(f"{name}_must_be_list")
    return result


def _encoded_list(value: str, name: str):
    try:
        raw = base64.b64decode(value, altchars=b"-_", validate=True).decode("utf-8")
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"{name}_base64_invalid") from exc
    return _json_list(raw, name)


def _validate_check(check: object) -> dict:
    fields = {"id", "label", "executable", "sha256", "arguments", "version",
              "package_directory", "script_name", "script_sha256"}
    optional = {"timeout_seconds", "idle_timeout_seconds", "criterion_ids"}
    optional.add("dependency_paths")
    if not isinstance(check, dict) or not fields <= set(check) or set(check) - fields - optional:
        raise ValueError("project_check_schema_invalid")
    executable = check["executable"]
    path = Path(executable) if isinstance(executable, str) else Path()
    if (type(executable) is not str or not path.is_absolute() or not path.is_file()
            or path.is_symlink()):
        raise ValueError("project_check_executable_invalid")
    if (type(check["sha256"]) is not str or not check["sha256"].startswith("sha256:")
            or hashlib.sha256(path.read_bytes()).hexdigest() != check["sha256"][7:]):
        raise ValueError("project_check_executable_digest_mismatch")
    arguments = check["arguments"]
    if (not isinstance(arguments, list) or any(type(item) is not str or "\0" in item
                                               for item in arguments)
            or any(item in {"-c", "-e", "-Command", "/c", "/k"} for item in arguments)):
        raise ValueError("project_check_arguments_invalid")
    if any(type(check[key]) is not str or not check[key].strip()
           for key in ("id", "label", "version")):
        raise ValueError("project_check_identity_invalid")
    package_directory = check["package_directory"]
    if type(package_directory) is not str:
        raise ValueError("project_check_package_directory_invalid")
    if package_directory:
        package_path = PurePosixPath(package_directory)
        if package_path.is_absolute() or ".." in package_path.parts or "\\" in package_directory:
            raise ValueError("project_check_package_directory_invalid")
    script_name, script_digest = check["script_name"], check["script_sha256"]
    if (type(script_name) is not str or type(script_digest) is not str
            or bool(script_name) != bool(script_digest)):
        raise ValueError("project_check_script_binding_invalid")
    if script_name:
        if (script_name not in {"test", "test:unit", "lint", "typecheck", "type-check",
                                "build", "check"}
                or not script_digest.startswith("sha256:")
                or "--ignore-scripts" not in arguments
                or arguments[-2:] != ["run", script_name]):
            raise ValueError("project_check_script_binding_invalid")
    criterion_ids = check.get("criterion_ids", [])
    if (not isinstance(criterion_ids, list)
            or any(type(item) is not str or not item for item in criterion_ids)
            or len(criterion_ids) != len(set(criterion_ids))):
        raise ValueError("project_check_criterion_ids_invalid")
    dependency_paths = check.get("dependency_paths", [])
    if (not isinstance(dependency_paths, list)
            or any(type(item) is not str or not item or "\\" in item
                   or PurePosixPath(item).is_absolute() or ".." in PurePosixPath(item).parts
                   for item in dependency_paths)
            or len(dependency_paths) != len(set(dependency_paths))):
        raise ValueError("project_check_dependency_paths_invalid")
    timeout = check.get("timeout_seconds", 600)
    idle_timeout = check.get("idle_timeout_seconds", 180)
    if (type(timeout) is not int or not 1 <= timeout <= 1800
            or type(idle_timeout) is not int or not 1 <= idle_timeout <= timeout):
        raise ValueError("project_check_timeout_invalid")
    return {**check, "criterion_ids": criterion_ids, "dependency_paths": dependency_paths,
            "timeout_seconds": timeout,
            "idle_timeout_seconds": idle_timeout, "path": path}


def _verify_npm_script_binding(root: Path, check: dict) -> bool:
    if not check["script_name"]:
        return True
    package_path = root / PurePosixPath(check["package_directory"]) / "package.json"
    current = root
    for part in PurePosixPath(check["package_directory"]).parts + ("package.json",):
        current = current / part
        if current.is_symlink():
            return False
    try:
        if package_path.stat().st_size > 1024 * 1024:
            return False
        package = json.loads(package_path.read_text(encoding="utf-8"))
        script = package.get("scripts", {}).get(check["script_name"])
    except (OSError, UnicodeError, json.JSONDecodeError, AttributeError):
        return False
    return (type(script) is str and "sha256:" + hashlib.sha256(script.encode("utf-8")).hexdigest()
            == check["script_sha256"])


def _check_artifact(root: Path, artifact: object) -> tuple[str, str]:
    fields = {"criterion_id", "path", "kind", "expected"}
    if not isinstance(artifact, dict) or set(artifact) != fields:
        raise ValueError("artifact_check_schema_invalid")
    raw_path = artifact["path"]
    if type(raw_path) is not str or not raw_path or "\\" in raw_path:
        raise ValueError("artifact_check_path_invalid")
    relative = PurePosixPath(raw_path)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("artifact_check_path_invalid")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return "fail", f"artifact symlink rejected: {raw_path}"
    if not current.is_file():
        return "fail", f"artifact file missing: {raw_path}"
    if current.stat().st_size > 1024 * 1024:
        return "fail", f"artifact exceeds 1 MiB: {raw_path}"
    data = current.read_bytes()
    kind = artifact["kind"]
    expected = artifact["expected"]
    if kind == "exists":
        passed = True
    elif kind == "nonempty":
        passed = bool(data)
    elif kind == "json":
        try:
            json.loads(data.decode("utf-8"))
            passed = True
        except (UnicodeError, json.JSONDecodeError):
            passed = False
    elif kind in {"contains", "contains_casefolded"} and type(expected) is str and expected:
        try:
            actual = data.decode("utf-8")
            passed = (expected.casefold() in actual.casefold()
                      if kind == "contains_casefolded" else expected in actual)
        except UnicodeError:
            passed = False
    else:
        raise ValueError("artifact_check_kind_invalid")
    summary = f"artifact {kind} {'passed' if passed else 'failed'}: {raw_path}"
    return ("pass" if passed else "fail"), summary


def _failure_diagnostic(kind: str, *, check_id: str = "", effects=(), details=None) -> None:
    """Emit bounded, content-free failure facts for the outer APL verifier."""
    value = {"schema_version": 1, "kind": kind,
             "check_id": check_id,
             "effects": list(effects)}
    if details is not None:
        value["details"] = details
    sys.stderr.write("AGENTFLOW_GATE_DIAGNOSTIC:" + json.dumps(
        value, sort_keys=True, separators=(",", ":")) + "\n")
    sys.stderr.flush()


def _ati_identity(snapshot_digest: str, check: dict, root: Path) -> tuple[str, str, str]:
    """Bind reusable evidence to the immutable source snapshot and full check contract."""
    from .ati import _scope_digest
    check_contract = {key: value for key, value in check.items() if key != "path"}
    encoded = json.dumps(check_contract, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode("utf-8")
    test_digest = "sha256:" + hashlib.sha256(encoded).hexdigest()
    dependencies = check.get("dependency_paths") or ()
    source_digest = (_scope_digest(dependencies, root) if dependencies else
                     "sha256:" + hashlib.sha256(snapshot_digest.encode("utf-8")).hexdigest())
    scope_digest = "sha256:" + hashlib.sha256(
        json.dumps([source_digest, test_digest], separators=(",", ":")).encode("ascii")
    ).hexdigest()
    return scope_digest, source_digest, test_digest


def _cpu_progress(pid: int) -> tuple[int, int] | None:
    if os.name == "posix":
        try:
            fields = Path(f"/proc/{pid}/stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()
            return int(fields[11]), int(fields[12])
        except (OSError, IndexError, ValueError):
            return None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            class FILETIME(ctypes.Structure):
                _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]
            api = ctypes.WinDLL("kernel32", use_last_error=True)
            api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            api.OpenProcess.restype = wintypes.HANDLE
            api.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(FILETIME)] * 4)]
            api.GetProcessTimes.restype = wintypes.BOOL
            api.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = api.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                values = [FILETIME() for _ in range(4)]
                if not api.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
                    return None
                return tuple((item.high << 32) | item.low for item in values[1:3])
            finally:
                api.CloseHandle(handle)
        except (OSError, ValueError):
            return None
    return None


def _stop_check_process(process: subprocess.Popen, *, process_group: bool) -> bool:
    if os.name == "posix" and process_group:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                return False
        except ProcessLookupError:
            pass
        try:
            os.killpg(process.pid, 0)
            return False
        except ProcessLookupError:
            return process.poll() is not None
        except PermissionError:
            return False
    if os.name == "nt" and process.poll() is None:
        import shutil
        taskkill = shutil.which("taskkill")
        if taskkill:
            try:
                subprocess.run([taskkill, "/PID", str(process.pid), "/T", "/F"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10, check=False)
                process.wait(timeout=2)
                return process.poll() is not None
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            process.kill()
            process.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            return False
        return False
    return process.poll() is not None


def _run_check(check: dict, cwd: Path) -> tuple[int | None, dict | None]:
    """Observe output/CPU progress; distinguish a hard limit from an idle timeout."""
    process_group = os.name == "posix"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            [str(check["path"]), *check["arguments"]], cwd=cwd,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            shell=False, start_new_session=process_group, creationflags=flags,
            bufsize=0)
    except OSError:
        raise
    chunks: queue.Queue[bytes | None] = queue.Queue()

    def drain():
        try:
            assert process.stdout is not None
            while chunk := process.stdout.read(65536):
                chunks.put(chunk)
        finally:
            chunks.put(None)
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    last_progress = started
    cpu = _cpu_progress(process.pid)
    progress_bytes = 0
    timed_out = ""
    while process.poll() is None:
        now = time.monotonic()
        if now - started >= check["timeout_seconds"]:
            timed_out = "process_timeout"
            break
        current_cpu = _cpu_progress(process.pid)
        if cpu is not None and current_cpu is not None and current_cpu != cpu:
            cpu = current_cpu
            last_progress = now
        if now - last_progress >= check["idle_timeout_seconds"]:
            timed_out = "no_progress_timeout"
            break
        try:
            chunk = chunks.get(timeout=0.1)
        except queue.Empty:
            continue
        if chunk is None:
            continue
        progress_bytes += len(chunk)
        last_progress = time.monotonic()
        target = getattr(sys.stderr, "buffer", None)
        if target is not None:
            target.write(chunk)
            target.flush()
        else:
            sys.stderr.write(chunk.decode("utf-8", errors="replace"))
            sys.stderr.flush()
    if timed_out:
        try:
            from .runtime import process_identity
            identity = process_identity(process.pid, process_group=process.pid if process_group else None)
        except (OSError, RuntimeError, ValueError):
            identity = ""
        stopped = _stop_check_process(process, process_group=process_group)
        return process.returncode, {
            "kind": "check_timeout", "timeout_kind": timed_out,
            "timeout_seconds": check["timeout_seconds"],
            "idle_timeout_seconds": check["idle_timeout_seconds"],
            "progress_bytes": progress_bytes,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "process_identity": identity, "process_stopped": stopped,
            "effect_status": "unknown",
        }
    process.wait()
    reader.join(timeout=1)
    return process.returncode, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentflow-objective-gate")
    parser.add_argument("--gate-id", required=True)
    parser.add_argument("--definition-revision", required=True, type=int)
    parser.add_argument("--snapshot-digest", required=True)
    parser.add_argument("--criteria-json", required=True)
    parser.add_argument("--checks-json")
    parser.add_argument("--checks-b64")
    parser.add_argument("--artifacts-json")
    parser.add_argument("--artifacts-b64")
    parser.add_argument("--ati-db")
    args = parser.parse_args(argv)
    try:
        criteria = _json_list(args.criteria_json, "criteria")
        if bool(args.checks_json) == bool(args.checks_b64):
            raise ValueError("checks_argument_ambiguous")
        if bool(args.artifacts_json) == bool(args.artifacts_b64):
            raise ValueError("artifacts_argument_ambiguous")
        raw_checks = (_json_list(args.checks_json, "checks") if args.checks_json
                      else _encoded_list(args.checks_b64, "checks"))
        artifacts = (_json_list(args.artifacts_json, "artifacts") if args.artifacts_json
                     else _encoded_list(args.artifacts_b64, "artifacts"))
        if (not criteria or any(type(item) is not str or not item for item in criteria)
                or len(criteria) != len(set(criteria))):
            raise ValueError("criteria_invalid")
        checks = [_validate_check(item) for item in raw_checks]
        if len({item["id"] for item in checks}) != len(checks):
            raise ValueError("project_check_ids_duplicate")
        artifact_ids = [item.get("criterion_id") for item in artifacts if isinstance(item, dict)]
        if (len(artifact_ids) != len(artifacts) or len(set(artifact_ids)) != len(artifact_ids)
                or not set(artifact_ids) <= set(criteria)):
            raise ValueError("artifact_check_criteria_invalid")
        evidence_criteria = {criterion for check in checks
                             for criterion in check.get("criterion_ids", [])}
        if not set(evidence_criteria) <= set(criteria):
            raise ValueError("project_check_unknown_criterion")
        if not checks and not artifacts:
            raise ValueError("objective_evidence_required")
    except (ValueError, TypeError) as exc:
        print(f"objective_gate_invalid:{exc}", file=sys.stderr)
        return 64

    root = Path.cwd().resolve(strict=True)
    check_results = []
    check_execution = []
    state_db = Path(args.ati_db) if args.ati_db else root / ".agentflow" / "state.sqlite3"
    if args.ati_db:
        if (not state_db.is_absolute() or state_db.name != "state.sqlite3"
                or state_db.is_symlink() or not state_db.parent.is_dir()
                or state_db.parent.is_symlink()):
            return 65
    try:
        from .ati import AdaptiveTestIntelligence
        ati = AdaptiveTestIntelligence(state_db) if state_db.is_file() else None
    except Exception:
        ati = None
    for check in checks:
        if not _verify_npm_script_binding(root, check):
            return 65
        cwd = root
        if check["package_directory"]:
            try:
                cwd = (root / PurePosixPath(check["package_directory"])).resolve(strict=True)
            except OSError:
                return 69
            if root != cwd and root not in cwd.parents:
                return 65
        scope_digest, source_digest, test_digest = _ati_identity(args.snapshot_digest, check, root)
        cached = None
        if ati is not None:
            try:
                cached = ati.valid_cached_result(
                    scope_digest, check["id"], source_digest=source_digest,
                    test_digest=test_digest)
            except Exception:
                cached = None
        if cached is not None:
            returncode, timeout = cached["exit_code"], None
            check_execution.append({"check_id": check["id"], "status": "reused",
                                   "source_digest": source_digest,
                                   "test_digest": test_digest,
                                   "provenance": cached["provenance"]})
        else:
            invalidated = []
            if ati is not None and check.get("dependency_paths"):
                try:
                    invalidated = ati.invalidated_evidence(
                        check["id"], source_digest=source_digest, test_digest=test_digest)
                except Exception:
                    invalidated = []
            try:
                returncode, timeout = _run_check(check, cwd)
            except OSError:
                return 69
            check_execution.append({"check_id": check["id"], "status": "executed",
                                   "source_digest": source_digest,
                                   "test_digest": test_digest,
                                   **({"invalidated": invalidated} if invalidated else {})})
        if timeout:
            _failure_diagnostic("check_timeout", check_id=check["id"], details=timeout)
            return 70 if timeout["timeout_kind"] == "process_timeout" else 71
        check_results.append((check["id"], returncode))
        if ati is not None and cached is None:
            try:
                ati.record_result(scope_digest, check["id"],
                                  "passed" if returncode == 0 else "failed",
                                  returncode if returncode is not None else 1,
                                  source_digest=source_digest, test_digest=test_digest,
                                  provenance={"gate_id": args.gate_id,
                                              "definition_revision": args.definition_revision,
                                              "check_id": check["id"]})
            except Exception:
                pass
        if returncode != 0:
            from .runtime import classify_pytest_exit_code
            _failure_diagnostic(
                "check_failed",
                check_id=check["id"],
                details={"exit_code": returncode,
                         "exit_classification": classify_pytest_exit_code(returncode or 1)},
            )
            return returncode or 1

    if not check_results and not artifacts:
        _failure_diagnostic("objective_evidence_required")
        return 64
    artifact_results = []
    for artifact in artifacts:
        try:
            status, summary = _check_artifact(root, artifact)
        except (OSError, RuntimeError, ValueError):
            return 65
        artifact_results.append((artifact["criterion_id"], status, summary))
    failed_artifacts = [
        {"criterion_id": criterion_id, "path": artifact["path"],
         "effect_status": ("missing" if summary.startswith("artifact file missing:")
                           or " failed:" in summary else "inconclusive")}
        for artifact, (criterion_id, status, summary) in zip(artifacts, artifact_results)
        if status != "pass"
    ]
    if failed_artifacts:
        _failure_diagnostic("artifact_check_failed", effects=failed_artifacts)
        return 1

    check_summary = ("general project checks passed: " + ", ".join(item["id"] for item in checks)
                     if checks else "no configured general project checks")
    artifact_summaries = {criterion_id: summary for criterion_id, _status, summary in artifact_results}
    evidence = []
    for criterion in criteria:
        objective_summary = artifact_summaries.get(criterion)
        related_checks = [check["id"] for check in checks
                          if criterion in check.get("criterion_ids", [])]
        if objective_summary is None and not related_checks:
            _failure_diagnostic("objective_criterion_evidence_missing",
                                effects=[{"criterion_id": criterion, "effect_status": "missing"}])
            return 1
        sources = []
        if objective_summary:
            sources.append(f"artifact: {objective_summary}")
        if related_checks:
            sources.append("functional checks passed: " + ", ".join(related_checks))
            for state in ("executed", "reused", "invalidated"):
                state_ids = [item["check_id"] for item in check_execution
                             if ((item["status"] == state)
                                 or (state == "invalidated" and item.get("invalidated")))
                             and item["check_id"] in related_checks]
                if state_ids:
                    sources.append("ATI " + state + ": " + ", ".join(state_ids))
        criterion_source = "objective criterion evidence (" + "; ".join(sources) + ")"
        summary = criterion_source[:512]
        evidence.append({"criterion_id": criterion, "status": "declared", "summary": summary})
    report = {
        "schema_version": 1,
        "gate_id": args.gate_id,
        "definition_revision": args.definition_revision,
        "snapshot_digest": args.snapshot_digest,
        "status": "declared",
        "evidence": evidence,
    }
    sys.stdout.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
