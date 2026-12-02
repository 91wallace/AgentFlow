"""Safe, bounded filesystem discovery for local CCG workspaces."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path


SUPPORTED_EXTENSIONS = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "typescript",
}
DEFAULT_EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", ".codegraph", ".venv", "venv", "env", "__pycache__",
    "node_modules", "dist", "build", "coverage", ".next", ".turbo", ".tox",
}
SENSITIVE_NAMES = {".env", ".env.local", ".npmrc", "id_rsa", "id_ed25519", "credentials.json"}
MAX_SOURCE_BYTES = 2_000_000


@dataclass(frozen=True)
class SourceFile:
    relative_path: str
    absolute_path: Path
    language: str
    content: bytes
    sha256: str


def load_exclusions(root: Path, extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    patterns: list[str] = list(extra)
    ignore = root / ".codegraphignore"
    if ignore.is_file() and not ignore.is_symlink():
        try:
            patterns.extend(
                line.strip() for line in ignore.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"cannot read .codegraphignore: {exc}") from exc
    return tuple(pattern.replace("\\", "/").strip("/") for pattern in patterns if pattern.strip())


def _excluded(relative: str, is_dir: bool, patterns: tuple[str, ...]) -> bool:
    parts = relative.split("/")
    if any(part in DEFAULT_EXCLUDED_DIRS for part in parts):
        return True
    if any(part.lower() in SENSITIVE_NAMES or part.lower().startswith(".env.") for part in parts):
        return True
    for pattern in patterns:
        normalized = pattern.rstrip("/")
        if fnmatch.fnmatchcase(relative, normalized) or fnmatch.fnmatchcase(parts[-1], normalized):
            return True
        if is_dir and (relative == normalized or relative.startswith(normalized + "/")):
            return True
    return False


def discover(root: str | Path, *, exclude: tuple[str, ...] = ()) -> list[SourceFile]:
    """Read only supported bounded source files; never follows directory symlinks."""
    base = Path(root).expanduser().resolve(strict=True)
    if not base.is_dir():
        raise ValueError(f"workspace root is not a directory: {base}")
    patterns = load_exclusions(base, exclude)
    result: list[SourceFile] = []
    for current, dirs, names in os.walk(base, topdown=True, followlinks=False):
        current_path = Path(current)
        kept: list[str] = []
        for name in dirs:
            path = current_path / name
            rel = path.relative_to(base).as_posix()
            if not path.is_symlink() and not _excluded(rel, True, patterns):
                kept.append(name)
        dirs[:] = kept
        for name in names:
            path = current_path / name
            language = SUPPORTED_EXTENSIONS.get(path.suffix.lower())
            if language is None or path.is_symlink():
                continue
            relative = path.relative_to(base).as_posix()
            if _excluded(relative, False, patterns):
                continue
            try:
                info = path.stat(follow_symlinks=False)
                if not path.is_file() or info.st_size > MAX_SOURCE_BYTES:
                    continue
                content = path.read_bytes()
            except OSError:
                continue
            import hashlib
            result.append(SourceFile(relative, path, language, content, hashlib.sha256(content).hexdigest()))
    result.sort(key=lambda item: item.relative_path.casefold())
    return result
