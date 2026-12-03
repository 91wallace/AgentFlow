"""Read-only Git snapshots and conservative attribution, over the local provider."""

import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import unicodedata

from .contracts import GitConflict, GitError
from .digests import operation_digest
from .locking import WorkspaceLock


def content_digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def private_path(name):
    return any(part.casefold() in {".env", ".npmrc", ".pypirc", ".netrc", ".ssh", ".aws", "credentials.json", "id_rsa"}
               or part.casefold().startswith(".env.") for part in PurePosixPath(name).parts)


def safe_path(root, name):
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or ".." in path.parts or "\\" in name
            or ":" in name or any(part.casefold() in {".git", ".agentflow"} for part in path.parts)):
        raise GitConflict("review_path_forbidden")
    target = root.joinpath(*path.parts)
    for parent in (target, *target.parents):
        if parent == root:
            break
        if parent.is_symlink():
            raise GitConflict("review_symlink_forbidden")
    return target


def file_state(root, name, *, text_limit=262144):
    target = safe_path(root, name)
    try:
        before = target.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise GitConflict("review_nonregular_or_linked_file")
    digest = hashlib.sha256()
    chunks = []
    with target.open("rb") as stream:
        while data := stream.read(65536):
            digest.update(data)
            if before.st_size <= text_limit:
                chunks.append(data)
    after = target.lstat()
    signature = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    if signature(before) != signature(after):
        raise GitConflict("review_file_changed_during_capture")
    try:
        text = b"".join(chunks).decode("utf-8") if before.st_size <= text_limit else None
        if text is not None and "\x00" in text:
            text = None
    except UnicodeError:
        text = None
    if private_path(name):
        text = None
    return {"sha256": "sha256:" + digest.hexdigest(), "size": before.st_size,
            "mode": stat.S_IMODE(before.st_mode), "text": text}


class GitChangeTracker:
    def __init__(self, provider, root, *, max_files=4000):
        self.provider, self.root, self.max_files = provider, root.resolve(strict=True), max_files

    def _read(self, *arguments):
        return self.provider._run(self.root, *arguments, env_extra={"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"})

    def check_scope(self, scope):
        # Ignored source is absent from Git's normal untracked inventory. Never
        # allow an unobserved preimage to be overwritten or approved as reviewed.
        if not scope:
            raise GitConflict("review_empty_scope")
        # The shared provider already sets --literal-pathspecs globally.
        ignored = self._read("ls-files", "--others", "--ignored", "--exclude-standard", "-z", "--", *scope)
        def is_operational_ignored(name: bytes) -> bool:
            relative = name.decode("utf-8")
            parts = PurePosixPath(relative).parts
            return (any(OperationalWorkspace._excluded_directory(part) for part in parts)
                    or OperationalWorkspace._excluded_file(relative))
        if any(not is_operational_ignored(name) for name in ignored.split(b"\0") if name):
            raise GitConflict("review_ignored_source_in_task_scope")
        untracked = self._read("ls-files", "--others", "--exclude-standard", "-z")
        for raw_name in untracked.split(b"\0"):
            if not raw_name:
                continue
            name = raw_name.decode("utf-8")
            relative = name.rstrip("/")
            if any(part.casefold() in {".git", ".agentflow"}
                   for part in PurePosixPath(relative).parts):
                continue
            target = safe_path(self.root, relative)
            if target.is_symlink():
                raise GitConflict("review_symlink_forbidden")
            if not target.is_dir() or not ((target / ".git").is_dir() or (target / ".git").is_file()):
                continue
            overlaps = any(
                relative == item or relative.startswith(item.rstrip("/") + "/")
                or item.startswith(relative.rstrip("/") + "/")
                for item in scope if not item.startswith(("network:", "task:")))
            if overlaps:
                raise GitConflict("review_nested_repository_in_task_scope")

    def _identity(self):
        top = Path(os.fsdecode(self._read("rev-parse", "--show-toplevel").strip())).resolve(strict=True)
        if top != self.root:
            raise GitConflict("review_repository_root_changed")
        common = Path(os.fsdecode(self._read("rev-parse", "--git-common-dir").strip()))
        common = (self.root / common).resolve(strict=True) if not common.is_absolute() else common.resolve(strict=True)
        try:
            head = self._read("rev-parse", "--verify", "HEAD").decode("ascii").strip()
        except GitError:
            ref = self._read("symbolic-ref", "HEAD").decode("ascii").strip()
            if self._read("for-each-ref", "--format=%(objectname)", ref).strip():
                raise GitConflict("review_invalid_head")
            head = "unborn:" + ref
        index = Path(os.fsdecode(self._read("rev-parse", "--git-path", "index").strip()))
        index = index if index.is_absolute() else self.root / index
        if index.is_symlink() or common.is_symlink():
            raise GitConflict("review_git_identity_symlink")
        root_stat = self.root.stat()
        return {"head": head, "common": str(common), "root": str(self.root),
                "head_ref": head.removeprefix("unborn:") if head.startswith("unborn:") else self._read("rev-parse", "--symbolic-full-name", "HEAD").decode("utf-8").strip(),
                "root_identity": [root_stat.st_dev, root_stat.st_ino],
                "index_sha256": content_digest(index.read_bytes()) if index.exists() else None}

    def lock(self, operation_id):
        identity = self._identity()
        common = Path(identity["common"])
        key = hashlib.sha256(str(common).encode("utf-8")).hexdigest()[:32]
        # Same repository lease as core.git, also available on unborn repositories.
        directory = common / "agentflow" / "locks"
        if (common / "agentflow").is_symlink() or directory.is_symlink():
            raise GitConflict("review_lock_symlink")
        # GitLocalProvider uses workspace_id[3:] for both ws-/repo- IDs.
        # Keep that historical repo lock filename instead of creating another lease.
        return WorkspaceLock(directory / ("o-" + key + ".lock"), operation_id)

    def capture(self):
        self.provider._configuration(self.root)
        first = self._capture()
        second = self._capture()
        if first != second:
            raise GitConflict("review_repository_changed_during_capture")
        first["fingerprint"] = operation_digest(first)
        return first

    def _capture(self):
        identity = self._identity()
        staged = self._read("ls-files", "--stage", "-z")
        index = {}
        for entry in staged.split(b"\0"):
            if not entry:
                continue
            metadata, path = entry.split(b"\t", 1)
            mode, oid, stage = metadata.decode("ascii").split()
            if stage != "0" or mode == "160000":
                raise GitConflict("review_conflict_or_submodule")
            index[path.decode("utf-8")] = [mode, oid]
        names = set(index)
        if not identity["head"].startswith("unborn:"):
            names.update(name.decode("utf-8") for name in self._read("ls-tree", "-r", "--name-only", "-z", "HEAD").split(b"\0") if name)
        untracked = {name.decode("utf-8") for name in self._read("ls-files", "--others", "--exclude-standard", "-z").split(b"\0") if name}
        opaque_repositories = set()
        for name in tuple(untracked):
            relative = name.rstrip("/")
            if any(part.casefold() in {".git", ".agentflow"}
                   for part in PurePosixPath(relative).parts):
                continue
            target = safe_path(self.root, relative)
            if target.is_symlink():
                raise GitConflict("review_symlink_forbidden")
            if target.is_dir():
                if not ((target / ".git").is_dir() or (target / ".git").is_file()):
                    raise GitConflict("review_untracked_directory_not_repository")
                opaque_repositories.add(relative)
                untracked.remove(name)
        untracked = {name for name in untracked if not any(part in {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
                                                          for part in PurePosixPath(name).parts)}
        names.update(untracked)
        dirty = set(untracked)
        for arguments in (("diff", "--name-only", "-z", "--no-ext-diff", "--no-textconv"),
                          ("diff", "--cached", "--name-only", "-z", "--no-ext-diff", "--no-textconv")):
            dirty.update(name.decode("utf-8") for name in self._read(*arguments).split(b"\0") if name)
        # AgentFlow operational data is not project source/context. Tracked control
        # paths still affect HEAD/index identity; they can never be corrected here.
        names = {name for name in names if not any(part.casefold() in {".agentflow", ".git"} for part in PurePosixPath(name).parts)}
        if len(names) > self.max_files:
            raise GitConflict("review_inventory_limit")
        if any(name != unicodedata.normalize("NFC", name) for name in names):
            raise GitConflict("review_noncanonical_unicode_path")
        if os.name == "nt" and len({name.casefold() for name in names}) != len(names):
            raise GitConflict("review_case_collision")
        files = {name: file_state(self.root, name) for name in sorted(names)}
        return {"schema_version": 1, **identity, "index": index, "dirty": sorted(dirty & names),
                "files": files, "opaque_repositories": sorted(opaque_repositories)}

    def _index_text(self, entry):
        if entry is None:
            return ""
        oid = entry[1]
        size = int(self._read("cat-file", "-s", oid))
        if size > 262144:
            return None
        data = self._read("cat-file", "blob", oid)
        algorithm = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
        if algorithm(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != oid:
            raise GitConflict("review_corrupt_index_blob")
        try:
            return data.decode("utf-8") if b"\0" not in data else None
        except UnicodeError:
            return None

    def changes(self, before, after, scope, prior_owned=()):
        if before.get("opaque_repositories", []) != after.get("opaque_repositories", []):
            raise GitConflict("review_nested_repository_inventory_changed")
        for relative in after.get("opaque_repositories", []):
            if any(relative == item or relative.startswith(item.rstrip("/") + "/")
                   or item.startswith(relative.rstrip("/") + "/")
                   for item in scope if not item.startswith(("network:", "task:"))):
                raise GitConflict("review_nested_repository_in_task_scope")
        changes = []
        metadata_changed = any(before[key] != after[key] for key in ("head", "head_ref", "root_identity", "root", "common"))
        for name in sorted(set(before["files"]) | set(after["files"]) | set(before["index"]) | set(after["index"])):
            old, new = before["files"].get(name), after["files"].get(name)
            index_changed = before["index"].get(name) != after["index"].get(name)
            if old == new and not index_changed:
                continue
            in_scope = any(name == path or name.startswith(path.rstrip("/") + "/") for path in scope)
            ambiguous = metadata_changed or name in before["dirty"] and name not in prior_owned or not in_scope
            old_text, new_text = (old or {}).get("text"), (new or {}).get("text")
            diff = None
            if (old is None or old_text is not None) and (new is None or new_text is not None):
                diff = "".join(difflib.unified_diff((old_text or "").splitlines(keepends=True),
                    (new_text or "").splitlines(keepends=True), fromfile="a/" + name, tofile="b/" + name, n=5))
            changes.append({"path": name, "kind": "added" if old is None else "deleted" if new is None else "modified",
                "before": old, "after": new, "index_changed": index_changed, "diff": diff,
                "attribution": "ambiguous" if ambiguous else "executor_candidate"})
            if index_changed:
                old_index = None if private_path(name) else self._index_text(before["index"].get(name))
                new_index = None if private_path(name) else self._index_text(after["index"].get(name))
                changes[-1]["index_before_text"] = old_index
                changes[-1]["index_after_text"] = new_index
                changes[-1]["staged_diff"] = ("".join(difflib.unified_diff(
                    old_index.splitlines(keepends=True), new_index.splitlines(keepends=True),
                    fromfile="index-before/" + name, tofile="index-after/" + name))
                    if old_index is not None and new_index is not None else None)
        deleted = [item for item in changes if item["kind"] == "deleted"]
        added = [item for item in changes if item["kind"] == "added"]
        for old in deleted:
            matches = [new for new in added if new["after"]["sha256"] == old["before"]["sha256"]]
            if len(matches) == 1 and sum(item["before"]["sha256"] == old["before"]["sha256"] for item in deleted) == 1:
                matches[0]["kind"] = "renamed"
                matches[0]["old_path"] = old["path"]
                if old["attribution"] == "ambiguous":
                    matches[0]["attribution"] = "ambiguous"
                old["renamed_to"] = matches[0]["path"]
        return changes

    def publish(self, expected, edits, allowed):
        """Guarded working-tree writes only. Never stages, resets or rolls back Git."""
        if self.capture()["fingerprint"] != expected["fingerprint"]:
            raise GitConflict("review_state_changed_before_publication")
        if type(edits) is not list or not edits:
            raise GitConflict("review_empty_correction")
        paths = set()
        encoded = {}
        for edit in edits:
            if type(edit) is not dict or set(edit) != {"path", "before_sha256", "content"}:
                raise GitConflict("review_correction_schema_invalid")
            name = edit["path"]
            if type(name) is not str or name not in allowed or name in paths or type(edit["content"]) is not str:
                raise GitConflict("review_correction_path_not_owned")
            paths.add(name)
            encoded[name] = edit["content"].encode("utf-8")
            if b"\0" in encoded[name] or len(encoded[name]) > 262144:
                raise GitConflict("review_correction_not_reviewable_text")
            current = expected["files"].get(name)
            if not current or current["sha256"] != edit["before_sha256"]:
                raise GitConflict("review_correction_preimage_mismatch")
            safe_path(self.root, name)
        # Reuse the provider's canonical path policy, including Windows aliases,
        # protected prototype files, caches and credentials, before any write.
        self.provider.validate_paths(self.root, tuple(sorted(paths)), allow_missing=False)
        for edit in edits:
            name = edit["path"]
            target = safe_path(self.root, name)
            current = file_state(self.root, name)
            if current != expected["files"][name]:
                raise GitConflict("review_correction_concurrent_writer")
            handle, temporary_name = tempfile.mkstemp(prefix=".agentflow-edit-", dir=target.parent)
            temporary = Path(temporary_name)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(encoded[name])
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.chmod(current["mode"])
                if file_state(self.root, name) != current:
                    raise GitConflict("review_correction_concurrent_writer")
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        result = self.capture()
        if any(expected[key] != result[key] for key in ("head", "head_ref", "root_identity", "index", "index_sha256", "common")):
            raise GitConflict("review_git_changed_during_publication")
        for name in set(expected["files"]) | set(result["files"]):
            if name not in paths and expected["files"].get(name) != result["files"].get(name):
                raise GitConflict("review_unrelated_writer_during_publication")
        for edit in edits:
            if result["files"][edit["path"]]["sha256"] != content_digest(edit["content"].encode("utf-8")):
                raise GitConflict("review_publication_content_changed")
        return result

    def publish_operational(self, source_baseline, baseline_files, isolated_root,
                            isolated_files, paths, scope, operation_id):
        """Publish a reviewed isolated delta without staging or changing HEAD/index."""
        if (not isinstance(source_baseline, dict) or not isinstance(baseline_files, dict)
                or not isinstance(isolated_files, dict) or type(paths) is not tuple
                or not paths or type(operation_id) is not str or not operation_id):
            raise GitConflict("operational_publication_request_invalid")
        selected = tuple(sorted(set(paths)))
        if len(selected) > 128:
            raise GitConflict("operational_publication_file_limit")
        if any(not OperationalWorkspace._within_scope(path, scope) for path in selected):
            raise GitConflict("operational_publication_scope_invalid")
        self.check_scope(scope)
        current = self.capture()
        for key in ("head", "head_ref", "root_identity", "root", "common", "index", "index_sha256"):
            if current[key] != source_baseline[key]:
                raise GitConflict("operational_baseline_git_identity_changed")
        for path in selected:
            expected = baseline_files.get(path)
            actual = file_state(self.root, path)
            if actual != expected:
                raise GitConflict("operational_baseline_file_changed")
            isolated = isolated_files.get(path)
            if isolated is not None:
                stage_state = file_state(Path(isolated_root), path)
                if stage_state != isolated:
                    raise GitConflict("operational_workspace_file_changed_before_publication")
        self.provider.validate_paths(self.root, selected, allow_missing=True)
        # Recheck every source preimage immediately before the first filesystem
        # effect. The Git index is read-only throughout this publication.
        if self.capture()["index_sha256"] != source_baseline["index_sha256"]:
            raise GitConflict("operational_index_changed_before_publication")
        for path in selected:
            target = safe_path(self.root, path)
            expected = baseline_files.get(path)
            if file_state(self.root, path) != expected:
                raise GitConflict("operational_baseline_file_changed")
            desired = isolated_files.get(path)
            if desired is None:
                if expected is not None:
                    target.unlink()
                continue
            source = Path(isolated_root).joinpath(*path.split("/"))
            data = source.read_bytes()
            if content_digest(data) != desired["sha256"]:
                raise GitConflict("operational_workspace_file_changed_before_publication")
            target.parent.mkdir(parents=True, exist_ok=True)
            # Revalidate parents created for a new artifact before the atomic replace.
            safe_path(self.root, path)
            handle, temporary_name = tempfile.mkstemp(prefix=".agentflow-publish-", dir=target.parent)
            temporary = Path(temporary_name)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.chmod(desired["mode"])
                if file_state(self.root, path) != expected:
                    raise GitConflict("operational_publication_concurrent_writer")
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        after = self.capture()
        if after["index_sha256"] != source_baseline["index_sha256"]:
            raise GitConflict("operational_index_changed_during_publication")
        for path in selected:
            desired = isolated_files.get(path)
            if file_state(self.root, path) != desired:
                raise GitConflict("operational_publication_effect_unconfirmed")
        return {"state": "published", "operation_id": operation_id,
                "paths": list(selected),
                "source_baseline_fingerprint": source_baseline["fingerprint"],
                "source_after_fingerprint": after["fingerprint"],
                "index_sha256": after["index_sha256"], "index_preserved": True,
                "head_preserved": after["head"] == source_baseline["head"]}


class OperationalWorkspace:
    """Isolated, commit-free worktree snapshot for reviewing dirty repositories.

    The original repository is read-only while the agent works. Its Git identity,
    index and scoped file digests are captured before dispatch; approved changes
    are published with guarded per-file writes only after independent review.
    """

    schema_version = 1
    max_files = 4000
    max_bytes = 1024 ** 3
    _skip_directories = {
        ".git", ".agentflow", ".venv", "venv", "node_modules", "__pycache__",
        ".pytest_cache", ".pytest-run", ".mypy_cache", ".ruff_cache", ".tox", ".nox", "build", "dist",
    }
    _skip_suffixes = (".egg-info",)
    _skip_files = {".ds_store", "thumbs.db"}
    _skip_extensions = {".pyc", ".pyo", ".sqlite", ".sqlite3", ".db", ".log"}

    def __init__(self, source_tracker: GitChangeTracker, workspace_root: Path,
                 cycle_id: str, *, max_files: int | None = None,
                 max_bytes: int | None = None):
        if not isinstance(source_tracker, GitChangeTracker):
            raise ValueError("operational_workspace_source_tracker_required")
        if (not isinstance(cycle_id, str) or not cycle_id
                or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in cycle_id)):
            raise ValueError("operational_workspace_cycle_id_invalid")
        self.source = source_tracker
        self.root = Path(workspace_root).resolve(strict=False)
        self.cycle_id = cycle_id
        self.max_files = max_files if max_files is not None else self.max_files
        self.max_bytes = max_bytes if max_bytes is not None else self.max_bytes
        if (type(self.max_files) is not int or self.max_files < 1
                or type(self.max_bytes) is not int or self.max_bytes < 1):
            raise ValueError("operational_workspace_limits_invalid")
        self.manifest_path = self.root.parent / "manifest.json"
        self._source_before = None
        self._source_files = None
        self._scope: tuple[str, ...] = ()
        self._stage_tracker: GitChangeTracker | None = None
        self._before = None
        self._metadata = None
        self._published = False
        self._published_files = None
        self._ensure_workspace()

    @property
    def path(self) -> Path:
        return self.root

    def _ensure_workspace(self) -> None:
        parent = self.root.parent
        protected_parents = (self.source.root / ".agentflow",
                             self.source.root / ".agentflow" / "operational-workspaces",
                             parent)
        if any(path.is_symlink() for path in protected_parents if path.exists()):
            raise GitConflict("operational_workspace_parent_symlink")
        parent.mkdir(parents=True, exist_ok=True)
        if parent.is_symlink() or self.root.is_symlink():
            raise GitConflict("operational_workspace_symlink")
        if self.manifest_path.exists():
            if self.manifest_path.is_symlink() or not self.manifest_path.is_file():
                raise GitConflict("operational_workspace_manifest_invalid")
            try:
                manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise GitConflict("operational_workspace_manifest_invalid") from exc
            if (manifest.get("managed_by") != "agentflow"
                    or manifest.get("schema_version") != self.schema_version
                    or manifest.get("cycle_id") != self.cycle_id
                    or manifest.get("source_root") != str(self.source.root)
                    or manifest.get("workspace_root") != str(self.root)):
                raise GitConflict("operational_workspace_manifest_binding_conflict")
        elif self.root.exists() and any(self.root.iterdir()):
            raise GitConflict("operational_workspace_unmanaged_content_preserved")
        self.root.mkdir(parents=True, exist_ok=True)
        manifest = {"managed_by": "agentflow", "schema_version": self.schema_version,
                    "cycle_id": self.cycle_id, "source_root": str(self.source.root),
                    "workspace_root": str(self.root)}
        self.manifest_path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
        if not (self.root / ".git").exists():
            self.source.provider._run(self.root, "init", "-q")
        if (self.root / ".git").is_symlink():
            raise GitConflict("operational_workspace_git_metadata_symlink")
        self._stage_tracker = GitChangeTracker(self.source.provider, self.root,
                                               max_files=self.max_files)
        identity = self._stage_tracker._identity()
        if not identity["head"].startswith("unborn:"):
            raise GitConflict("operational_workspace_commit_forbidden")

    @classmethod
    def _excluded_directory(cls, name: str) -> bool:
        folded = name.casefold()
        return (folded in cls._skip_directories
                or folded.endswith(cls._skip_suffixes)
                or private_path(name))

    @classmethod
    def _excluded_file(cls, name: str) -> bool:
        path = PurePosixPath(name)
        return (private_path(name) or path.name.casefold() in cls._skip_files
                or path.suffix.casefold() in cls._skip_extensions
                or any(part.casefold().endswith(cls._skip_suffixes)
                       for part in path.parts))

    def _walk_source(self, scope: tuple[str, ...] = ()) -> tuple[dict[str, dict], int]:
        root = self.source.root
        files: dict[str, dict] = {}
        total = 0
        for directory, dirs, names in os.walk(root, topdown=True, followlinks=False):
            current = Path(directory)
            dirs[:] = sorted((name for name in dirs
                              if not self._excluded_directory(name)),
                             key=str.casefold)
            for name in dirs:
                if (current / name).is_symlink():
                    raise GitConflict("operational_workspace_symlink_forbidden")
            for name in sorted(names, key=str.casefold):
                source = current / name
                relative = source.relative_to(root).as_posix()
                if self._excluded_file(relative):
                    continue
                if scope and not any(relative == item or relative.startswith(item.rstrip("/") + "/")
                                     for item in scope if not item.startswith(("network:", "task:"))):
                    continue
                state = file_state(root, relative)
                if state is None:
                    continue
                total += state["size"]
                if len(files) >= self.max_files or total > self.max_bytes:
                    raise GitConflict("operational_workspace_snapshot_quota_exceeded")
                files[relative] = state
        return files, total

    @staticmethod
    def _within_scope(path: str, scope: tuple[str, ...]) -> bool:
        return any(not item.startswith(("network:", "task:"))
                   and (path == item or path.startswith(item.rstrip("/") + "/"))
                   for item in scope)

    def _clear_managed_contents(self) -> None:
        for child in self.root.iterdir():
            if child.name == ".git":
                continue
            if child.is_symlink():
                raise GitConflict("operational_workspace_symlink_forbidden")
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        git_dir = self.root / ".git"
        index_path = git_dir / "index"
        if (git_dir / "index.lock").exists():
            raise GitConflict("operational_workspace_index_lock_active")
        index_path.unlink(missing_ok=True)
        if self._stage_tracker is None or not self._stage_tracker._identity()["head"].startswith("unborn:"):
            raise GitConflict("operational_workspace_commit_forbidden")

    def prepare(self, scope: tuple[str, ...]) -> dict:
        if type(scope) is not tuple or not scope or any(type(item) is not str for item in scope):
            raise GitConflict("operational_workspace_scope_invalid")
        self._scope = tuple(sorted(set(scope)))
        self.source.check_scope(self._scope)
        source_before = self.source.capture()
        source_files, _size = self._walk_source()
        self._clear_managed_contents()
        for relative, state in source_files.items():
            source = self.source.root.joinpath(*relative.split("/"))
            target = self.root.joinpath(*relative.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            if file_state(self.root, relative) != state:
                raise GitConflict("operational_workspace_copy_digest_mismatch")
        self.source.provider._configuration(self.root)
        self.source.provider._run(self.root, "add", "-f", "--all")
        stage_before = self._stage_tracker.capture()
        source_scope_files, _ = self._walk_source(self._scope)
        scope_digest = operation_digest({key: {"sha256": value["sha256"], "size": value["size"],
                                               "mode": value["mode"]}
                                        for key, value in sorted(source_scope_files.items())})
        index_digest = operation_digest({key: value for key, value in sorted(source_before["index"].items())})
        self._source_before = source_before
        self._source_files = source_files
        self._published = False
        self._published_files = None
        self._metadata = {
            "source_baseline_fingerprint": source_before["fingerprint"],
            "source_identity": {key: source_before[key] for key in
                                ("head", "head_ref", "root_identity", "root", "common")},
            "source_index_sha256": source_before["index_sha256"],
            "source_index_manifest_digest": index_digest,
            "source_scope_manifest_digest": scope_digest,
            "source_scope_paths": sorted(source_scope_files),
        }
        before = {**stage_before, "dirty": [], "operational_baseline": self._metadata}
        before["fingerprint"] = operation_digest(before)
        self._before = before
        self._assert_source_compatible()
        return before

    def restore_baseline(self, baseline: dict, scope: tuple[str, ...], *,
                         rebase_paths: tuple[str, ...] = ()) -> dict:
        """Rehydrate an isolated workspace baseline from its durable review snapshot.

        Unlike ``prepare``, this is read-only with respect to the workspace: it
        never clears or recopies candidate changes. Both the source tree and
        commit-free workspace index must still match the recorded baseline.
        """
        if (type(baseline) is not dict or not isinstance(baseline.get("operational_baseline"), dict)
                or type(scope) is not tuple or not scope):
            raise GitConflict("operational_workspace_baseline_restore_invalid")
        metadata = baseline["operational_baseline"]
        if (metadata.get("source_scope_paths") is None
                or self.manifest_path.is_symlink() or not self.manifest_path.is_file()):
            raise GitConflict("operational_workspace_baseline_restore_unavailable")
        source_before = self.source.capture()
        source_fingerprint_matches = (source_before.get("fingerprint")
                                      == metadata.get("source_baseline_fingerprint"))
        source_identity = metadata.get("source_identity")
        if not source_fingerprint_matches and (isinstance(source_identity, dict)
                and any(source_before.get(key) != source_identity.get(key)
                        for key in ("head", "head_ref", "root_identity", "root", "common"))):
            raise GitConflict("operational_baseline_git_identity_changed")
        if not source_fingerprint_matches and source_identity is None and not rebase_paths:
            raise GitConflict("operational_baseline_source_changed_since_review")
        source_files, _ = self._walk_source()
        index_digest = operation_digest({key: value
            for key, value in sorted(source_before["index"].items())})
        if (index_digest != metadata.get("source_index_manifest_digest")
                or source_before.get("index_sha256") != metadata.get("source_index_sha256")):
            raise GitConflict("operational_workspace_source_baseline_changed")
        if source_before.get("fingerprint") != metadata.get("source_baseline_fingerprint"):
            if not rebase_paths:
                raise GitConflict("operational_baseline_source_changed_since_review")
            for path in set(rebase_paths):
                if (not isinstance(path, str) or not self._within_scope(path, tuple(scope))
                        or file_state(self.source.root, path) != baseline.get("files", {}).get(path)):
                    raise GitConflict("operational_baseline_candidate_path_changed")
        stage = self._stage_tracker.capture()
        if any(stage.get(key) != baseline.get(key)
               for key in ("head", "head_ref", "root_identity", "root", "common", "index", "index_sha256")):
            raise GitConflict("operational_workspace_index_baseline_changed")
        if not stage["head"].startswith("unborn:"):
            raise GitConflict("operational_workspace_commit_forbidden")
        self._scope = tuple(sorted(set(scope)))
        self._source_before, self._source_files = source_before, source_files
        self._metadata, self._before = metadata, baseline
        self._published, self._published_files = False, None
        return baseline

    def _assert_source_compatible(self, paths: set[str] | None = None) -> dict:
        if self._source_before is None or self._source_files is None:
            raise GitConflict("operational_workspace_baseline_missing")
        current = self.source.capture()
        baseline = self._source_before
        for key in ("head", "head_ref", "root_identity", "root", "common", "index", "index_sha256"):
            if current[key] != baseline[key]:
                raise GitConflict("operational_baseline_git_identity_changed")
        expected_files = self._published_files if self._published else baseline["files"]
        selected = paths if paths is not None else {
            path for path in set(current["files"]) | set(expected_files)
            if self._within_scope(path, self._scope)
        }
        for path in selected:
            if current["files"].get(path) != expected_files.get(path):
                raise GitConflict("operational_baseline_file_changed")
        # Include ignored scoped files omitted by Git's regular inventory.
        current_scope, _ = self._walk_source(self._scope)
        baseline_scope = (self._published_scope_files() if self._published
                          else self._walk_scope_from_captured_source()[0])
        for path in set(current_scope) | set(baseline_scope):
            if (paths is None or path in selected) and current_scope.get(path) != baseline_scope.get(path):
                raise GitConflict("operational_baseline_file_changed")
        return current

    def _walk_scope_from_captured_source(self) -> tuple[dict[str, dict], int]:
        if self._source_files is None:
            raise GitConflict("operational_workspace_baseline_missing")
        files = {path: state for path, state in self._source_files.items()
                 if self._within_scope(path, self._scope)}
        return files, sum(item["size"] for item in files.values())

    def _published_scope_files(self) -> dict[str, dict]:
        return {path: value for path, value in (self._published_files or {}).items()
                if self._within_scope(path, self._scope)}

    def capture(self) -> dict:
        self._assert_source_compatible()
        after = self._stage_tracker.capture()
        # The stage index is the commit-free representation of the effective
        # source baseline, so its staged entries are baseline state, not work
        # performed during this task. Later index mutations remain visible via
        # the before/after index manifests in GitChangeTracker.changes().
        after["dirty"] = []
        after["operational_baseline"] = self._metadata
        after["fingerprint"] = operation_digest(after)
        return after

    def stage_capture(self) -> dict:
        """Return isolated state for conservative recovery after source conflict."""
        after = self._stage_tracker.capture()
        after["dirty"] = []
        after["operational_baseline"] = self._metadata
        after["fingerprint"] = operation_digest(after)
        return after

    def check_scope(self, scope) -> None:
        if tuple(sorted(set(scope))) != self._scope:
            raise GitConflict("operational_workspace_scope_changed")
        self._assert_source_compatible()
        self._stage_tracker.check_scope(scope)

    def changes(self, before, after, scope, prior_owned=()):
        if before.get("operational_baseline") != self._metadata or after.get("operational_baseline") != self._metadata:
            raise GitConflict("operational_workspace_baseline_binding_changed")
        return self._stage_tracker.changes(before, after, scope, prior_owned)

    def lock(self, operation_id):
        return self.source.lock(operation_id)

    def publish(self, expected, edits, allowed):
        self._assert_source_compatible()
        stage_before = self._stage_tracker.capture()
        normalized = {**stage_before, "dirty": [], "operational_baseline": self._metadata}
        normalized["fingerprint"] = operation_digest(normalized)
        if normalized["fingerprint"] != expected.get("fingerprint"):
            raise GitConflict("review_state_changed_before_publication")
        # The public capture carries baseline metadata and a normalized dirty
        # set. Pass the corresponding raw stage capture to the existing guarded
        # publisher so it can still detect a concurrent writer atomically.
        return self._stage_tracker.publish(stage_before, edits, allowed)

    def publish_to_source(self, before, after, changes, scope, operation_id: str) -> dict:
        if (before.get("operational_baseline") != self._metadata
                or after.get("operational_baseline") != self._metadata):
            raise GitConflict("operational_workspace_baseline_binding_changed")
        candidates = {item["path"] for item in changes
                      if item["before"] != item["after"]}
        if not candidates:
            return {"state": "no_changes", "paths": [],
                    "source_baseline_fingerprint": self._source_before["fingerprint"],
                    "index_preserved": True}
        if (not candidates <= set(self._source_files) | set(after["files"])
                or any(not self._within_scope(path, scope) for path in candidates)):
            raise GitConflict("operational_publication_scope_invalid")
        # Require the entire task scope to remain at its captured baseline before
        # writing any output. This protects concurrent additions and removals too.
        self._assert_source_compatible({path for path in set(self._source_before["files"])
                                       | set(self._source_files) if self._within_scope(path, scope)})
        result = self.source.publish_operational(self._source_before, self._source_files,
            self.root, after["files"], tuple(sorted(candidates)), scope, operation_id)
        self._published = True
        self._published_files = after["files"]
        return result
