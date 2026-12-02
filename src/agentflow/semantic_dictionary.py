"""Persistent, deterministic scoped dictionaries for internal ACP payloads."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Mapping
from datetime import datetime, timezone


SCOPES = ("global", "project", "run", "specialty")


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SemanticDictionary:
    scope: str
    scope_id: str
    version: int
    parent_scope: str
    parent_scope_id: str
    parent_digest: str
    terms: Mapping[str, str]
    digest: str


class SemanticDictionaryRegistry:
    """Append-only dictionary versions with a recoverable active pointer."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS asd_dictionary_versions(
                    scope TEXT NOT NULL, scope_id TEXT NOT NULL, version INTEGER NOT NULL,
                    digest TEXT NOT NULL, parent_scope TEXT NOT NULL, parent_scope_id TEXT NOT NULL,
                    parent_digest TEXT NOT NULL, terms_json TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(scope,scope_id,digest), UNIQUE(scope,scope_id,version));
                CREATE TABLE IF NOT EXISTS asd_active_dictionaries(
                    scope TEXT NOT NULL, scope_id TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY(scope,scope_id),
                    FOREIGN KEY(scope,scope_id,digest)
                    REFERENCES asd_dictionary_versions(scope,scope_id,digest));
                CREATE TRIGGER IF NOT EXISTS asd_dictionary_versions_no_update
                    BEFORE UPDATE ON asd_dictionary_versions BEGIN
                    SELECT RAISE(ABORT,'ASD dictionary versions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS asd_dictionary_versions_no_delete
                    BEFORE DELETE ON asd_dictionary_versions BEGIN
                    SELECT RAISE(ABORT,'ASD dictionary versions are immutable'); END;
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=10)
        db.execute("PRAGMA busy_timeout=10000")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _validate_scope(scope: str, scope_id: str) -> None:
        if scope not in SCOPES or type(scope_id) is not str:
            raise ValueError("asd_scope_invalid")
        if scope == "global" and scope_id or scope != "global" and not scope_id.strip():
            raise ValueError("asd_scope_id_invalid")

    @staticmethod
    def _body(scope: str, scope_id: str, parent_scope: str,
              parent_scope_id: str, parent_digest: str,
              terms: Mapping[str, str]) -> dict:
        return {"schema_version": 1, "scope": scope, "scope_id": scope_id,
                "parent_scope": parent_scope, "parent_scope_id": parent_scope_id,
                "parent_digest": parent_digest, "terms": dict(terms)}

    def _load(self, scope: str, scope_id: str, digest: str) -> SemanticDictionary | None:
        with closing(self._connect()) as db:
            row = db.execute("""SELECT version,parent_scope,parent_scope_id,parent_digest,terms_json
                FROM asd_dictionary_versions WHERE scope=? AND scope_id=? AND digest=?""",
                (scope, scope_id, digest)).fetchone()
        if row is None:
            return None
        version, parent_scope, parent_scope_id, parent_digest, terms_json = row
        try:
            terms = json.loads(terms_json)
            if _canonical(terms) != terms_json:
                raise ValueError
            body = self._body(scope, scope_id, parent_scope, parent_scope_id, parent_digest, terms)
            if _digest(body) != digest:
                raise ValueError
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("asd_dictionary_integrity_failure") from exc
        return SemanticDictionary(scope, scope_id, version, parent_scope, parent_scope_id,
                                  parent_digest, terms, digest)

    def active(self, scope: str, scope_id: str = "") -> SemanticDictionary | None:
        self._validate_scope(scope, scope_id)
        with closing(self._connect()) as db:
            row = db.execute("SELECT digest FROM asd_active_dictionaries WHERE scope=? AND scope_id=?",
                             (scope, scope_id)).fetchone()
        if row is None:
            return None
        result = self._load(scope, scope_id, row[0])
        if result is None:
            raise ValueError("asd_active_dictionary_missing")
        return result

    def update(self, scope: str, terms: Mapping[str, str], *, scope_id: str = "",
               parent_scope: str | None = None, parent_scope_id: str = "",
               overrides: tuple[str, ...] = ()) -> SemanticDictionary:
        self._validate_scope(scope, scope_id)
        if parent_scope is None:
            if parent_scope_id:
                raise ValueError("asd_parent_scope_invalid")
            parent = None
            parent_kind, parent_id = "", ""
        else:
            self._validate_scope(parent_scope, parent_scope_id)
            parent = self.active(parent_scope, parent_scope_id)
            if parent is None:
                raise ValueError("asd_parent_unavailable")
            parent_kind, parent_id = parent_scope, parent_scope_id
        clean = dict(terms)
        if any(type(key) is not str or not key.strip() or type(value) is not str or not value.strip()
               for key, value in clean.items()):
            raise ValueError("asd_term_invalid")
        inherited = dict(parent.terms) if parent else {}
        conflicts = (set(inherited) & set(clean)) - set(overrides)
        if conflicts:
            raise ValueError("asd_term_conflict:" + ",".join(sorted(conflicts)))
        resolved = {**inherited, **clean}
        parent_digest = parent.digest if parent else ""
        body = self._body(scope, scope_id, parent_kind, parent_id, parent_digest, resolved)
        version_digest = _digest(body)
        prior = self._load(scope, scope_id, version_digest)
        if prior is not None:
            with closing(self._connect()) as db:
                db.execute("INSERT INTO asd_active_dictionaries VALUES(?,?,?) ON CONFLICT(scope,scope_id) DO UPDATE SET digest=excluded.digest",
                           (scope, scope_id, version_digest))
                db.commit()
            return prior
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT version FROM asd_dictionary_versions WHERE scope=? AND scope_id=? AND digest=?",
                                  (scope, scope_id, version_digest)).fetchone()
            if existing is not None:
                db.execute("INSERT INTO asd_active_dictionaries VALUES(?,?,?) ON CONFLICT(scope,scope_id) DO UPDATE SET digest=excluded.digest",
                           (scope, scope_id, version_digest))
                db.commit()
                return self._load(scope, scope_id, version_digest)
            current = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM asd_dictionary_versions WHERE scope=? AND scope_id=?",
                                 (scope, scope_id)).fetchone()[0]
            now = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO asd_dictionary_versions VALUES(?,?,?,?,?,?,?,?,?)",
                       (scope, scope_id, current, version_digest, parent_kind, parent_id,
                        parent_digest, _canonical(resolved), now))
            db.execute("INSERT INTO asd_active_dictionaries VALUES(?,?,?) ON CONFLICT(scope,scope_id) DO UPDATE SET digest=excluded.digest",
                       (scope, scope_id, version_digest))
            db.commit()
        return SemanticDictionary(scope, scope_id, current, parent_kind, parent_id,
                                  parent_digest, resolved, version_digest)

    def get(self, scope: str, digest: str, scope_id: str = "") -> SemanticDictionary | None:
        self._validate_scope(scope, scope_id)
        return self._load(scope, scope_id, digest)

    def resolve(self, scope: str, term: str, *, scope_id: str = "",
                expected_digest: str | None = None) -> str | None:
        dictionary = (self.get(scope, expected_digest, scope_id) if expected_digest
                      else self.active(scope, scope_id))
        if dictionary is None:
            return None
        if dictionary.parent_digest:
            parent = self.get(dictionary.parent_scope, dictionary.parent_digest,
                              dictionary.parent_scope_id)
            if parent is None:
                return None
        return dictionary.terms.get(term)
