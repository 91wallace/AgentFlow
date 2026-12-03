"""Adaptive test selection and durable, content-bound validation evidence."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import sqlite3
from typing import Any


def _scope_digest(paths: tuple[str, ...] | list[str], root: Path | None = None) -> str:
    """Digest normalized path identities and bytes; missing/unreadable inputs fail closed."""
    items: list[tuple[str, str]] = []
    for raw in sorted(set(paths)):
        rel = PurePosixPath(raw.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("ati_path_invalid")
        content_hash = "unavailable"
        if root is not None:
            candidate = root.joinpath(*rel.parts)
            if candidate.is_file() and not candidate.is_symlink():
                content_hash = sha256(candidate.read_bytes()).hexdigest()
        items.append((rel.as_posix(), content_hash))
    return "sha256:" + sha256(json.dumps(items, separators=(",", ":")).encode()).hexdigest()


class AdaptiveTestIntelligence:
    """Impact selection plus SQLite evidence keyed by complete source/test identity."""

    _SHARED_FILES = frozenset({"pyproject.toml", "conftest.py", "__init__.py", "pytest.ini", "setup.cfg"})

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("""CREATE TABLE IF NOT EXISTS ati_test_cache(
                scope_digest TEXT NOT NULL, test_id TEXT NOT NULL, status TEXT NOT NULL,
                exit_code INTEGER NOT NULL, recorded_at TEXT NOT NULL,
                PRIMARY KEY(scope_digest, test_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS ati_evidence(
                test_id TEXT NOT NULL, source_digest TEXT NOT NULL, test_digest TEXT NOT NULL,
                status TEXT NOT NULL, exit_code INTEGER NOT NULL, recorded_at TEXT NOT NULL,
                provenance_json TEXT NOT NULL,
                PRIMARY KEY(test_id, source_digest, test_digest))""")

    @classmethod
    def select_tests(cls, changed_paths, candidate_tests, *, uncertain: bool = False,
                     dependencies: dict[str, list[str] | tuple[str, ...]] | None = None) -> list[str]:
        """Select direct/transitive dependents; widen if mapping is absent or uncertain."""
        candidates = sorted(set(candidate_tests))
        if uncertain or not changed_paths:
            return candidates
        changed = {PurePosixPath(p.replace("\\", "/")).as_posix() for p in changed_paths}
        if any(PurePosixPath(p).name in cls._SHARED_FILES for p in changed):
            return candidates
        if dependencies is None:
            # Filename matching cannot prove completeness of arbitrary import graphs.
            guessed = cls._legacy_filename_selection(changed, candidates)
            return guessed if guessed else candidates
        reverse: dict[str, set[str]] = {}
        for consumer, inputs in dependencies.items():
            for dependency in inputs:
                key = PurePosixPath(dependency.replace("\\", "/")).as_posix()
                reverse.setdefault(key, set()).add(consumer)
        impacted = set(changed)
        frontier = list(changed)
        while frontier:
            current = frontier.pop()
            for consumer in reverse.get(current, ()):
                if consumer not in impacted:
                    impacted.add(consumer)
                    frontier.append(consumer)
        selected = [test for test in candidates if test in impacted or
                    PurePosixPath(test.replace("\\", "/")).as_posix() in impacted]
        return selected if selected else candidates

    @staticmethod
    def _legacy_filename_selection(changed: set[str], candidates: list[str]) -> list[str]:
        stems = {PurePosixPath(path).stem.removeprefix("test_") for path in changed}
        return [test for test in candidates
                if PurePosixPath(test.replace("\\", "/")).stem.removeprefix("test_") in stems]

    def record_result(self, scope_digest: str, test_id: str, status: str, exit_code: int,
                      *, source_digest: str | None = None, test_digest: str | None = None,
                      provenance: dict[str, Any] | None = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            db.execute("""INSERT INTO ati_test_cache VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(scope_digest,test_id) DO UPDATE SET status=excluded.status,
                exit_code=excluded.exit_code,recorded_at=excluded.recorded_at""",
                (scope_digest, test_id, status, int(exit_code), now))
            if source_digest is not None and test_digest is not None:
                db.execute("""INSERT INTO ati_evidence VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(test_id,source_digest,test_digest) DO UPDATE SET
                    status=excluded.status,exit_code=excluded.exit_code,
                    recorded_at=excluded.recorded_at,provenance_json=excluded.provenance_json""",
                    (test_id, source_digest, test_digest, status, int(exit_code), now,
                     json.dumps(provenance or {}, sort_keys=True, separators=(",", ":"))))

    def valid_cached_result(self, scope_digest: str, test_id: str, *,
                            source_digest: str | None = None,
                            test_digest: str | None = None) -> dict[str, Any] | None:
        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            if source_digest is not None and test_digest is not None:
                row = db.execute("""SELECT status,exit_code,recorded_at,provenance_json
                    FROM ati_evidence WHERE test_id=? AND source_digest=? AND test_digest=?""",
                    (test_id, source_digest, test_digest)).fetchone()
                if not row or row[0] != "passed" or int(row[1]) != 0:
                    return None
                return {"status": row[0], "exit_code": 0, "recorded_at": row[2],
                        "scope_digest": scope_digest, "provenance": json.loads(row[3])}
            row = db.execute("SELECT status,exit_code,recorded_at FROM ati_test_cache WHERE scope_digest=? AND test_id=?",
                             (scope_digest, test_id)).fetchone()
        if not row or row[0] != "passed" or int(row[1]) != 0:
            return None
        return {"status": row[0], "exit_code": int(row[1]), "recorded_at": row[2], "scope_digest": scope_digest}

    def invalidated_evidence(self, test_id: str, *, source_digest: str,
                              test_digest: str) -> list[dict[str, str]]:
        """Return prior evidence identities for this test that cannot match current inputs."""
        with closing(sqlite3.connect(self.db_path, timeout=10, isolation_level=None)) as db:
            rows = db.execute("SELECT source_digest,test_digest,status FROM ati_evidence WHERE test_id=?",
                              (test_id,)).fetchall()
        return [{"source_digest": row[0], "test_digest": row[1], "status": row[2]}
                for row in rows if row[0] != source_digest or row[1] != test_digest]
