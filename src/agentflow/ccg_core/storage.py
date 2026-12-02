"""Transactional SQLite schema initialization for the CCG foundation."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable, Iterator

from .contracts import resolution_method_compatible


MIGRATION_DIR = Path(__file__).resolve().parent / "migrations" / "sqlite"
SCHEMA_VERSION = 4


class MigrationError(RuntimeError):
    """Raised when the local schema cannot be safely migrated."""


class _CursorView:
    """Cursor surface without the back-reference to its owning connection."""

    __slots__ = ("__cursor",)

    def __init__(self, cursor: sqlite3.Cursor) -> None:
        self.__cursor = cursor

    def fetchone(self):
        return self.__cursor.fetchone()

    def fetchmany(self, size: int | None = None):
        return self.__cursor.fetchmany() if size is None else self.__cursor.fetchmany(size)

    def fetchall(self):
        return self.__cursor.fetchall()

    @property
    def rowcount(self) -> int:
        return self.__cursor.rowcount

    @property
    def lastrowid(self) -> int | None:
        return self.__cursor.lastrowid

    @property
    def description(self):
        return self.__cursor.description

    def __iter__(self):
        return iter(self.__cursor)

    def __enter__(self):
        self.__cursor.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        return self.__cursor.__exit__(exc_type, exc, traceback)


class _GenerationWriteView:
    """Supported write surface; transaction ownership stays with generation_write."""

    __slots__ = ("__connection",)

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.__connection = connection

    def execute(self, sql: str, parameters=()) -> _CursorView:
        return _CursorView(self.__connection.execute(sql, parameters))

    def executemany(self, sql: str, seq_of_parameters) -> _CursorView:
        return _CursorView(self.__connection.executemany(sql, seq_of_parameters))


def connect(database: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection with referential integrity enabled and verified."""
    connection = sqlite3.connect(str(database), isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.create_function("ccg_publish_authorized", 0, lambda: 0)
    connection.execute("PRAGMA foreign_keys = ON")
    enabled = connection.execute("PRAGMA foreign_keys").fetchone()[0]
    if enabled != 1:
        connection.close()
        raise MigrationError("SQLite foreign-key enforcement is unavailable")
    return connection


@contextmanager
def generation_write(
    connection: sqlite3.Connection,
    workspace_id: str,
    graph_generation: int,
    *,
    generation_state: str = "committed",
    published_at: str = "",
) -> Iterator[_GenerationWriteView]:
    """Stage writes and publish only after generation-wide semantic checks.

    Direct SQL is an unsupported write path. This boundary provides atomicity for
    trusted CCG callers; it is not a security boundary against the local DB owner.
    """
    if generation_state not in {"committed", "partial"} or not published_at:
        raise ValueError("publication requires committed/partial state and published_at")
    if connection.in_transaction:
        raise MigrationError("generation_write() requires a connection outside a transaction")
    authorized = {"value": False}
    transaction_control = {"internal": False}
    connection.create_function("ccg_publish_authorized", 0, lambda: int(authorized["value"]))
    connection.execute("BEGIN IMMEDIATE")
    def deny_caller_transaction_control(action: int, arg1: str | None, arg2: str | None, database: str | None, source: str | None) -> int:
        if action in {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT} and not transaction_control["internal"]:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    connection.set_authorizer(deny_caller_transaction_control)
    try:
        row = connection.execute(
            "SELECT generation_state,published_at FROM graph_generations WHERE graph_generation=? AND workspace_id=?",
            (graph_generation, workspace_id),
        ).fetchone()
        if row is None or row["generation_state"] != "building" or row["published_at"] is not None:
            raise MigrationError("only an existing building generation can be published")
        yield _GenerationWriteView(connection)
        if not connection.in_transaction:
            raise MigrationError("generation_write transaction was ended before final validation")
        _validate_generation_for_publish(connection, workspace_id, graph_generation)
        authorized["value"] = True
        connection.execute(
            "UPDATE graph_generations SET generation_state=?, published_at=? WHERE graph_generation=? AND workspace_id=?",
            (generation_state, published_at, graph_generation, workspace_id),
        )
        transaction_control["internal"] = True
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            transaction_control["internal"] = True
            connection.execute("ROLLBACK")
        raise
    finally:
        authorized["value"] = False
        connection.set_authorizer(None)
        connection.create_function("ccg_publish_authorized", 0, lambda: 0)


def _validate_generation_for_publish(
    connection: sqlite3.Connection, workspace_id: str, graph_generation: int
) -> None:
    _assert_identity_invariants(connection, workspace_id, graph_generation)
    invalid_path = connection.execute(
        "SELECT relative_path FROM files WHERE workspace_id=? AND (relative_path LIKE '/%' OR relative_path GLOB '[A-Za-z]:*' OR relative_path='..' OR relative_path LIKE '../%' OR relative_path LIKE '%/../%' OR relative_path LIKE '%/..' OR instr(relative_path,char(92))>0)",
        (workspace_id,),
    ).fetchone()
    if invalid_path:
        raise MigrationError(f"generation contains non-relative path: {invalid_path[0]!r}")
    invalid_span = connection.execute(
        "SELECT s.span_id FROM source_spans s JOIN files f ON f.node_id=s.file_node_id WHERE s.workspace_id=? AND s.graph_generation=? AND (s.end_offset>f.size_bytes OR s.content_hash<>f.content_hash)",
        (workspace_id, graph_generation),
    ).fetchone()
    if invalid_span:
        raise MigrationError(f"generation contains invalid source span {invalid_span[0]}")
    invalid_region = connection.execute(
        "SELECT r.region_id FROM code_regions r JOIN files f ON f.node_id=r.file_node_id WHERE r.workspace_id=? AND r.graph_generation=? AND (r.end_offset>f.size_bytes OR r.graph_generation<>?)",
        (workspace_id, graph_generation, graph_generation),
    ).fetchone()
    if invalid_region:
        raise MigrationError(f"generation contains invalid code region {invalid_region[0]}")
    invalid_candidates = connection.execute(
        "SELECT r.reference_id FROM code_references r LEFT JOIN relation_candidates c ON c.reference_id=r.reference_id WHERE r.workspace_id=? AND r.graph_generation=? AND r.resolution_state='multiple_candidates' GROUP BY r.reference_id HAVING count(c.candidate_node_id)<2",
        (workspace_id, graph_generation),
    ).fetchone()
    if invalid_candidates:
        raise MigrationError(f"multiple_candidates reference {invalid_candidates[0]} has fewer than two candidates")
    for reference in connection.execute(
        "SELECT reference_id,reference_kind,resolution_method FROM code_references WHERE workspace_id=? AND graph_generation=? AND resolution_state='resolved'",
        (workspace_id, graph_generation),
    ):
        if not resolution_method_compatible(reference["reference_kind"], reference["resolution_method"]):
            raise MigrationError(f"reference {reference['reference_id']} has an incompatible resolution method")
    invalid_external = connection.execute(
        """SELECT r.reference_id FROM code_references r
           LEFT JOIN nodes n ON n.node_id=r.external_target_node_id AND n.workspace_id=r.workspace_id
           LEFT JOIN source_spans s ON s.span_id=r.manifest_evidence_span_id AND s.workspace_id=r.workspace_id AND s.graph_generation=r.graph_generation
           LEFT JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
           LEFT JOIN nodes fn ON fn.node_id=f.node_id AND fn.workspace_id=f.workspace_id
           LEFT JOIN build_contexts b ON b.build_context_id=r.build_context_id AND b.workspace_id=r.workspace_id
           WHERE r.workspace_id=? AND r.graph_generation=? AND r.resolution_state='external'
             AND (COALESCE(n.kind,'')<>'external' OR s.span_id IS NULL OR COALESCE(b.effective,0)<>1
               OR r.manifest_binding_target_node_id IS NULL OR r.manifest_binding_target_node_id<>r.external_target_node_id
               OR NOT EXISTS (SELECT 1 FROM json_each(b.config_files_json) c
                 WHERE c.value IN (fn.stable_key,f.relative_path,CAST(f.node_id AS TEXT)))
               OR NOT EXISTS (SELECT 1 FROM json_each(b.external_bindings_json) x
                 WHERE json_type(x.value,'$.target_node_id')='integer'
                   AND json_extract(x.value,'$.target_node_id')=r.manifest_binding_target_node_id
                   AND json_type(x.value,'$.span_id')='integer'
                   AND json_extract(x.value,'$.span_id')=r.manifest_evidence_span_id))""",
        (workspace_id, graph_generation),
    ).fetchone()
    if invalid_external:
        raise MigrationError(f"external reference {invalid_external[0]} has incomplete manifest provenance")
    invalid_relation = connection.execute(
        """SELECT r.relation_id FROM relations r WHERE r.workspace_id=? AND r.validated_generation_id=?
           AND NOT EXISTS (SELECT 1 FROM relation_occurrences o JOIN source_spans s
             ON s.span_id=o.span_id AND s.workspace_id=o.workspace_id AND s.graph_generation=o.graph_generation
             WHERE o.relation_id=r.relation_id AND o.workspace_id=r.workspace_id
               AND o.graph_generation=r.validated_generation_id
               AND (EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.source_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
                 OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.source_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)
                 OR EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.target_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
                 OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.target_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)))
           LIMIT 1""",
        (workspace_id, graph_generation),
    ).fetchone()
    if invalid_relation:
        raise MigrationError(f"confirmed relation {invalid_relation[0]} has no same-generation occurrence evidence")
    _assert_typed_provenance(connection, workspace_id, graph_generation)


def _assert_identity_invariants(
    connection: sqlite3.Connection,
    workspace_id: str | None = None,
    graph_generation: int | None = None,
) -> None:
    """Apply the cross-record identity rules shared by publication and migration."""
    scoped = workspace_id is not None and graph_generation is not None

    def check(label: str, sql: str, alias: str, generation_column: str = "graph_generation") -> None:
        where = f" AND {alias}.workspace_id=? AND {alias}.{generation_column}=?" if scoped else ""
        parameters = (workspace_id, graph_generation) if scoped else ()
        row = connection.execute(sql + where + " LIMIT 1", parameters).fetchone()
        if row is not None:
            raise MigrationError(f"{label}: {row[0]}")

    check(
        "source span references an incompatible code region",
        """SELECT s.span_id FROM source_spans s LEFT JOIN code_regions r
             ON r.region_id=s.region_id AND r.workspace_id=s.workspace_id
           WHERE s.region_id IS NOT NULL AND (r.region_id IS NULL OR r.file_node_id<>s.file_node_id
             OR r.graph_generation<>s.graph_generation OR s.start_offset<r.start_offset
             OR s.end_offset>r.end_offset)""",
        "s",
    )
    check(
        "symbol file/span identity mismatch",
        """SELECT sy.node_id FROM symbols sy JOIN source_spans sp
             ON sp.span_id=sy.span_id AND sp.workspace_id=sy.workspace_id
           WHERE sp.file_node_id<>sy.file_node_id""",
        "sy",
        "graph_generation",
    )
    check(
        "symbol parent belongs to another generation",
        """SELECT child.node_id FROM symbols child JOIN symbols parent
             ON parent.node_id=child.parent_node_id AND parent.workspace_id=child.workspace_id
           WHERE child.parent_node_id IS NOT NULL AND parent.graph_generation<>child.graph_generation""",
        "child",
    )
    check(
        "reference source symbol belongs to another workspace or generation",
        """SELECT r.reference_id FROM code_references r LEFT JOIN symbols src
             ON src.node_id=r.source_node_id AND src.workspace_id=r.workspace_id
           WHERE src.node_id IS NULL OR src.graph_generation<>r.graph_generation""",
        "r",
    )
    check(
        "reference occurrence does not belong to its source symbol file",
        """SELECT r.reference_id FROM code_references r JOIN symbols src
             ON src.node_id=r.source_node_id AND src.workspace_id=r.workspace_id
           JOIN source_spans sp ON sp.span_id=r.span_id AND sp.workspace_id=r.workspace_id
             AND sp.graph_generation=r.graph_generation
           WHERE src.file_node_id<>sp.file_node_id""",
        "r",
    )
    check(
        "resolved reference target symbol belongs to another workspace or generation",
        """SELECT r.reference_id FROM code_references r JOIN nodes n
             ON n.node_id=r.resolved_target_node_id AND n.workspace_id=r.workspace_id
           LEFT JOIN symbols dst ON dst.node_id=n.node_id AND dst.workspace_id=n.workspace_id
           WHERE r.resolution_state='resolved' AND n.kind='symbol'
             AND (dst.node_id IS NULL OR dst.graph_generation<>r.graph_generation)""",
        "r",
    )
    check(
        "reference candidate symbol belongs to another workspace or generation",
        """SELECT c.reference_id FROM relation_candidates c JOIN nodes n
             ON n.node_id=c.candidate_node_id AND n.workspace_id=c.workspace_id
           LEFT JOIN symbols dst ON dst.node_id=n.node_id AND dst.workspace_id=n.workspace_id
           JOIN code_references r ON r.reference_id=c.reference_id AND r.workspace_id=c.workspace_id
           WHERE n.kind='symbol' AND (dst.node_id IS NULL OR dst.graph_generation<>r.graph_generation)""",
        "r",
    )
    check(
        "relation endpoint symbol belongs to another workspace or generation",
        """SELECT r.relation_id FROM relations r JOIN nodes n
             ON n.node_id IN (r.source_node_id,r.target_node_id) AND n.workspace_id=r.workspace_id
           LEFT JOIN symbols sy ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id
           WHERE n.kind='symbol' AND (sy.node_id IS NULL OR sy.graph_generation<>r.validated_generation_id)""",
        "r",
        "validated_generation_id",
    )
    check(
        "relation occurrence is disconnected from same-generation endpoints",
        """SELECT r.relation_id FROM relations r WHERE NOT EXISTS (
             SELECT 1 FROM relation_occurrences o JOIN source_spans sp
               ON sp.span_id=o.span_id AND sp.workspace_id=o.workspace_id
                 AND sp.graph_generation=o.graph_generation
             WHERE o.relation_id=r.relation_id AND o.workspace_id=r.workspace_id
               AND o.graph_generation=r.validated_generation_id
               AND EXISTS (SELECT 1 FROM nodes n WHERE n.node_id IN (r.source_node_id,r.target_node_id)
                 AND n.workspace_id=r.workspace_id AND (
                   (EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=n.node_id
                       AND sy.workspace_id=n.workspace_id AND sy.graph_generation=r.validated_generation_id
                       AND sy.file_node_id=sp.file_node_id)) OR
                   (EXISTS (SELECT 1 FROM files f WHERE f.node_id=n.node_id
                       AND f.workspace_id=n.workspace_id AND f.node_id=sp.file_node_id))
                 ))
           )""",
        "r",
        "validated_generation_id",
    )
    check(
        "fact subject symbol belongs to another workspace or generation",
        """SELECT f.fact_id FROM facts f JOIN nodes n
             ON n.node_id=f.subject_node_id AND n.workspace_id=f.workspace_id
           LEFT JOIN symbols sy ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id
           WHERE n.kind='symbol' AND (sy.node_id IS NULL OR sy.graph_generation<>f.graph_generation)""",
        "f",
    )


def _evidence_refs(raw: str, label: str) -> list[str]:
    try:
        refs = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise MigrationError(f"{label} has malformed evidence_refs_json") from exc
    if not isinstance(refs, list) or any(not isinstance(item, str) or not item for item in refs):
        raise MigrationError(f"{label} evidence_refs_json must be an array of non-empty evidence_ref strings")
    if len(refs) != len(set(refs)):
        raise MigrationError(f"{label} evidence_refs_json contains duplicate evidence references")
    return refs


def _assert_typed_provenance(
    connection: sqlite3.Connection, workspace_id: str, graph_generation: int
) -> None:
    """Require evidence identity, type, source, claim, workspace and generation to close."""
    collections = (
        ("code_references", "reference", "reference_id", "graph_generation", "contract_ref", "resolution_state IN ('resolved','external')"),
        ("relations", "relation", "relation_id", "validated_generation_id", "contract_ref", "1=1"),
        ("facts", "fact", "fact_id", "graph_generation", "contract_ref", "claim_kind IN ('static_behavior','test_exercised_behavior','explicit_obligation')"),
    )
    linked: set[str] = set()
    for table, claim_type, id_column, generation_column, contract_column, required_condition in collections:
        rows = connection.execute(
            f"SELECT {id_column}, {contract_column}, evidence_refs_json FROM {table} "
            f"WHERE workspace_id=? AND {generation_column}=?",
            (workspace_id, graph_generation),
        )
        for row in rows:
            claim_id = row[id_column]
            claim_ref = row[contract_column]
            refs = _evidence_refs(row["evidence_refs_json"], f"{table} {claim_id}")
            required = connection.execute(
                f"SELECT CASE WHEN {required_condition} THEN 1 ELSE 0 END FROM {table} "
                f"WHERE {id_column}=? AND workspace_id=?",
                (claim_id, workspace_id),
            ).fetchone()[0]
            if required and not refs:
                raise MigrationError(f"{table} {claim_id} requires typed evidence")
            for evidence_ref in refs:
                evidence = connection.execute(
                    """SELECT evidence_ref,claim_ref,claim_type,claim_id,evidence_kind,workspace_id,
                              graph_generation,source_ref,source_node_id,source_diagnostic_id,span_id,supports_node_id
                         FROM evidence_records WHERE evidence_ref=?""",
                    (evidence_ref,),
                ).fetchone()
                if evidence is None or evidence["workspace_id"] != workspace_id or evidence["graph_generation"] != graph_generation:
                    raise MigrationError(f"{table} {claim_id} references missing or out-of-context evidence {evidence_ref!r}")
                if evidence["claim_type"] != claim_type or evidence["claim_id"] != claim_id or evidence["claim_ref"] != claim_ref:
                    raise MigrationError(f"evidence {evidence_ref!r} is linked to a different claim")
                linked.add(evidence_ref)
                if evidence["source_node_id"] is not None:
                    source = connection.execute(
                        """SELECT n.kind,n.stable_key,n.node_id,sy.graph_generation,sy.file_node_id,
                                  fi.relative_path,fi.node_id AS source_file_id
                             FROM nodes n LEFT JOIN symbols sy
                               ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id
                             LEFT JOIN files fi ON fi.node_id=n.node_id AND fi.workspace_id=n.workspace_id
                            WHERE n.node_id=? AND n.workspace_id=?""",
                        (evidence["source_node_id"], workspace_id),
                    ).fetchone()
                    if source is None or source["kind"] not in {"file", "symbol"}:
                        raise MigrationError(f"evidence {evidence_ref!r} has no typed source node")
                    if evidence["source_ref"] not in {
                        source["stable_key"], source["relative_path"], str(source["node_id"])
                    }:
                        raise MigrationError(f"evidence {evidence_ref!r} source_ref does not identify its source node")
                    if source["graph_generation"] is not None and source["graph_generation"] != graph_generation:
                        raise MigrationError(f"evidence {evidence_ref!r} source symbol belongs to another generation")
                    if evidence["span_id"] is not None:
                        span = connection.execute(
                            "SELECT file_node_id FROM source_spans WHERE span_id=? AND workspace_id=? AND graph_generation=?",
                            (evidence["span_id"], workspace_id, graph_generation),
                        ).fetchone()
                        source_file_id = source["file_node_id"] if source["kind"] == "symbol" else source["source_file_id"]
                        if span is None or source_file_id != span["file_node_id"]:
                            raise MigrationError(f"evidence {evidence_ref!r} span is outside its typed source")
                else:
                    diagnostic = connection.execute(
                        "SELECT diagnostic_code,graph_generation,span_id FROM diagnostics WHERE diagnostic_id=? AND workspace_id=?",
                        (evidence["source_diagnostic_id"], workspace_id),
                    ).fetchone()
                    if (diagnostic is None or diagnostic["graph_generation"] != graph_generation
                            or evidence["source_ref"] not in {diagnostic["diagnostic_code"], str(evidence["source_diagnostic_id"])}
                            or (evidence["span_id"] is not None and diagnostic["span_id"] != evidence["span_id"])):
                        raise MigrationError(f"evidence {evidence_ref!r} diagnostic source is disconnected")
                if table == "facts":
                    fact = connection.execute(
                        "SELECT claim_kind,subject_node_id FROM facts WHERE fact_id=? AND workspace_id=?",
                        (claim_id, workspace_id),
                    ).fetchone()
                    expected_kind = {
                        "static_behavior": "code",
                        "test_exercised_behavior": "test",
                        "explicit_obligation": "documentation",
                        "unknown": "diagnostic",
                    }.get(fact["claim_kind"])
                    if expected_kind is not None and evidence["evidence_kind"] != expected_kind:
                        raise MigrationError(f"fact {claim_id} requires {expected_kind} evidence, not {evidence['evidence_kind']}")
                    subject_file = connection.execute(
                        "SELECT COALESCE(s.file_node_id,f.node_id) FROM nodes n "
                        "LEFT JOIN symbols s ON s.node_id=n.node_id AND s.workspace_id=n.workspace_id "
                        "LEFT JOIN files f ON f.node_id=n.node_id AND f.workspace_id=n.workspace_id "
                        "WHERE n.node_id=? AND n.workspace_id=?",
                        (fact["subject_node_id"], workspace_id),
                    ).fetchone()[0]
                    if evidence["span_id"] is not None and subject_file is not None:
                        span_file = connection.execute("SELECT file_node_id FROM source_spans WHERE span_id=?", (evidence["span_id"],)).fetchone()
                        if span_file is None or span_file[0] != subject_file:
                            raise MigrationError(f"fact {claim_id} evidence is disconnected from its subject")
                if table == "code_references":
                    ref = connection.execute(
                        "SELECT resolution_state,span_id,external_target_node_id,manifest_evidence_span_id FROM code_references WHERE reference_id=? AND workspace_id=?",
                        (claim_id, workspace_id),
                    ).fetchone()
                    expected_span = ref["manifest_evidence_span_id"] if ref["resolution_state"] == "external" else ref["span_id"]
                    if evidence["span_id"] != expected_span:
                        raise MigrationError(f"reference {claim_id} evidence does not identify its occurrence or manifest span")
                    if ref["resolution_state"] == "external" and evidence["supports_node_id"] != ref["external_target_node_id"]:
                        raise MigrationError(f"external reference {claim_id} evidence does not support its target")
                    if ref["resolution_state"] == "external":
                        manifest_source = connection.execute(
                            """SELECT b.effective, b.config_files_json, f.relative_path, n.stable_key, f.node_id
                                 FROM code_references r JOIN build_contexts b
                                   ON b.build_context_id=r.build_context_id AND b.workspace_id=r.workspace_id
                                 JOIN source_spans sp ON sp.span_id=r.manifest_evidence_span_id
                                   AND sp.workspace_id=r.workspace_id AND sp.graph_generation=r.graph_generation
                                 JOIN files f ON f.node_id=sp.file_node_id AND f.workspace_id=sp.workspace_id
                                 JOIN nodes n ON n.node_id=f.node_id AND n.workspace_id=f.workspace_id
                                WHERE r.reference_id=? AND r.workspace_id=?""",
                            (claim_id, workspace_id),
                        ).fetchone()
                        if (evidence["evidence_kind"] != "code" or manifest_source is None
                                or manifest_source["effective"] != 1
                                or not isinstance(json.loads(manifest_source["config_files_json"]), list)
                                or not any(value in {
                                    manifest_source["relative_path"], manifest_source["stable_key"],
                                    str(manifest_source["node_id"]),
                                } for value in json.loads(manifest_source["config_files_json"]))):
                            raise MigrationError(f"external reference {claim_id} evidence is not a code span in its effective configured manifest")
                if table == "relations":
                    occurrence = connection.execute(
                        "SELECT 1 FROM relation_occurrences WHERE relation_id=? AND workspace_id=? AND graph_generation=? AND span_id=?",
                        (claim_id, workspace_id, graph_generation, evidence["span_id"]),
                    ).fetchone()
                    if evidence["span_id"] is None or occurrence is None:
                        raise MigrationError(f"relation {claim_id} evidence has no corresponding same-generation occurrence")
    # Candidate evidence is attached to its reference claim and the candidate target.
    for candidate in connection.execute(
        """SELECT c.reference_id,c.candidate_node_id,c.evidence_refs_json,r.workspace_id,r.graph_generation,r.contract_ref
             FROM relation_candidates c JOIN code_references r
               ON r.reference_id=c.reference_id AND r.workspace_id=c.workspace_id
            WHERE r.workspace_id=? AND r.graph_generation=?""",
        (workspace_id, graph_generation),
    ):
        refs = _evidence_refs(candidate["evidence_refs_json"], f"candidate {candidate['candidate_node_id']}")
        for evidence_ref in refs:
            evidence = connection.execute("SELECT * FROM evidence_records WHERE evidence_ref=?", (evidence_ref,)).fetchone()
            if (evidence is None or evidence["workspace_id"] != workspace_id
                    or evidence["graph_generation"] != graph_generation
                    or evidence["claim_type"] != "reference" or evidence["claim_id"] != candidate["reference_id"]
                    or evidence["claim_ref"] != candidate["contract_ref"]
                    or evidence["supports_node_id"] != candidate["candidate_node_id"]):
                raise MigrationError(f"candidate evidence {evidence_ref!r} is not linked to that candidate and reference")
            linked.add(evidence_ref)
    for evidence in connection.execute(
        "SELECT evidence_ref FROM evidence_records WHERE workspace_id=? AND graph_generation=?",
        (workspace_id, graph_generation),
    ):
        if evidence["evidence_ref"] not in linked:
            raise MigrationError(f"evidence {evidence['evidence_ref']!r} is orphaned from its claim")


def _migrations() -> Iterable[tuple[int, Path, bytes, str]]:
    for path in sorted(MIGRATION_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        try:
            version = int(path.name[:4])
            contents = path.read_bytes()
        except (OSError, ValueError) as exc:
            raise MigrationError(f"Cannot read migration {path.name}: {exc}") from exc
        yield version, path, contents, hashlib.sha256(contents).hexdigest()


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _column_exists(connection: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row["name"] == column for row in connection.execute(f"PRAGMA table_info({table})"))


def _preflight_legacy_data(connection: sqlite3.Connection, current_version: int) -> None:
    """Fail closed before an upgrade can publish semantically invalid legacy rows."""
    if current_version < 1 or not _table_exists(connection, "graph_generations"):
        return
    _assert_identity_invariants(connection)
    for row in connection.execute("SELECT relative_path FROM files") if _table_exists(connection, "files") else ():
        path = row["relative_path"]
        windows = PureWindowsPath(path)
        posix = PurePosixPath(path)
        if (not path or posix.is_absolute() or windows.is_absolute() or windows.drive
                or "\\" in path or ".." in posix.parts or ".." in windows.parts):
            raise MigrationError(f"legacy upgrade blocked by non-relative file path {path!r}; original database is preserved")
    if _table_exists(connection, "source_spans") and _table_exists(connection, "files"):
        invalid = connection.execute(
            """SELECT s.span_id FROM source_spans s JOIN files f ON f.node_id=s.file_node_id
               WHERE s.end_offset>f.size_bytes OR s.start_offset<0 OR s.end_offset<s.start_offset
                 OR s.content_hash<>f.content_hash LIMIT 1"""
        ).fetchone()
        if invalid:
            raise MigrationError(f"legacy upgrade blocked by invalid source span {invalid['span_id']}; original database is preserved")
    if _table_exists(connection, "code_regions") and _table_exists(connection, "files"):
        invalid = connection.execute(
            """SELECT r.region_id FROM code_regions r JOIN files f ON f.node_id=r.file_node_id
               WHERE r.end_offset>f.size_bytes OR r.start_offset<0 OR r.end_offset<r.start_offset LIMIT 1"""
        ).fetchone()
        if invalid:
            raise MigrationError(f"legacy upgrade blocked by invalid code region {invalid['region_id']}; original database is preserved")
    if _table_exists(connection, "workspaces"):
        invalid = connection.execute(
            """SELECT w.workspace_id FROM workspaces w JOIN graph_generations g
                 ON g.graph_generation=w.active_generation_id AND g.workspace_id=w.workspace_id
               WHERE g.generation_state NOT IN ('committed','partial') LIMIT 1"""
        ).fetchone()
        if invalid:
            raise MigrationError(f"legacy upgrade blocked by unpublished active generation for workspace {invalid['workspace_id']!r}; original database is preserved")
    if _table_exists(connection, "code_references"):
        for ref in connection.execute(
            "SELECT reference_id,reference_kind,resolution_state,resolution_method FROM code_references"
        ):
            if ref["resolution_state"] == "resolved" and not resolution_method_compatible(ref["reference_kind"], ref["resolution_method"]):
                raise MigrationError(f"legacy upgrade blocked by incompatible resolved reference {ref['reference_id']}; original database is preserved")
            if ref["resolution_state"] == "multiple_candidates":
                count = connection.execute(
                    "SELECT count(*) FROM relation_candidates WHERE reference_id=?", (ref["reference_id"],)
                ).fetchone()[0]
                if count < 2:
                    raise MigrationError(f"legacy upgrade blocked by ambiguous reference {ref['reference_id']} without candidates; original database is preserved")
            if ref["resolution_state"] == "external":
                if current_version < 3 or not _column_exists(connection, "code_references", "manifest_binding_target_node_id"):
                    raise MigrationError(f"legacy upgrade blocked by external reference {ref['reference_id']} without target-linked manifest proof; original database is preserved")
                proof = connection.execute(
                    """SELECT 1 FROM code_references r JOIN nodes n
                         ON n.node_id=r.external_target_node_id AND n.workspace_id=r.workspace_id AND n.kind='external'
                       JOIN source_spans s ON s.span_id=r.manifest_evidence_span_id
                         AND s.workspace_id=r.workspace_id AND s.graph_generation=r.graph_generation
                       JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
                       JOIN nodes fn ON fn.node_id=f.node_id AND fn.workspace_id=f.workspace_id
                       JOIN build_contexts b ON b.build_context_id=r.build_context_id AND b.workspace_id=r.workspace_id AND b.effective=1
                       WHERE r.reference_id=? AND r.resolution_method='external_manifest_binding'
                         AND r.manifest_binding_target_node_id=r.external_target_node_id
                         AND EXISTS (SELECT 1 FROM json_each(b.config_files_json) c WHERE c.value IN (fn.stable_key,f.relative_path,CAST(f.node_id AS TEXT)))
                         AND EXISTS (SELECT 1 FROM json_each(b.external_bindings_json) x
                           WHERE json_extract(x.value,'$.target_node_id')=r.manifest_binding_target_node_id
                             AND json_extract(x.value,'$.span_id')=r.manifest_evidence_span_id)""",
                    (ref["reference_id"],),
                ).fetchone()
                if proof is None:
                    raise MigrationError(f"legacy upgrade blocked by invalid external manifest binding for reference {ref['reference_id']}; original database is preserved")
    if _table_exists(connection, "relations") and _table_exists(connection, "relation_occurrences"):
        invalid = connection.execute(
            """SELECT r.relation_id FROM relations r WHERE NOT EXISTS (
                 SELECT 1 FROM relation_occurrences o JOIN source_spans s
                   ON s.span_id=o.span_id AND s.workspace_id=o.workspace_id AND s.graph_generation=o.graph_generation
                 WHERE o.relation_id=r.relation_id AND o.workspace_id=r.workspace_id
                   AND o.graph_generation=r.validated_generation_id
                   AND (EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.source_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
                     OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.source_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)
                     OR EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.target_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
                     OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.target_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id))) LIMIT 1"""
        ).fetchone()
        if invalid:
            raise MigrationError(f"legacy upgrade blocked by relation {invalid['relation_id']} without same-generation occurrence evidence; original database is preserved")
    if _table_exists(connection, "facts"):
        facts = connection.execute(
            "SELECT fact_id,workspace_id,subject_node_id,claim_kind,evidence_refs_json,graph_generation FROM facts"
        )
        for fact in facts:
            try:
                evidence = json.loads(fact["evidence_refs_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise MigrationError(f"legacy upgrade blocked by malformed fact evidence for fact {fact['fact_id']}; original database is preserved") from exc
            if not isinstance(evidence, list) or (fact["claim_kind"] in {"static_behavior", "test_exercised_behavior", "explicit_obligation"} and not evidence):
                raise MigrationError(f"legacy upgrade blocked by incomplete fact evidence for fact {fact['fact_id']}; original database is preserved")
            for span_id in evidence:
                if isinstance(span_id, bool) or not isinstance(span_id, int):
                    raise MigrationError(f"legacy upgrade blocked by unverifiable fact evidence for fact {fact['fact_id']}; original database is preserved")
                span = connection.execute(
                    """SELECT s.file_node_id FROM source_spans s WHERE s.span_id=?
                         AND s.workspace_id=? AND s.graph_generation=?""",
                    (span_id, fact["workspace_id"], fact["graph_generation"]),
                ).fetchone()
                if span is None:
                    raise MigrationError(f"legacy upgrade blocked by dangling fact evidence for fact {fact['fact_id']}; original database is preserved")
                subject_file = connection.execute(
                    "SELECT file_node_id FROM symbols WHERE node_id=? AND workspace_id=? UNION ALL SELECT node_id FROM files WHERE node_id=? AND workspace_id=? LIMIT 1",
                    (fact["subject_node_id"], fact["workspace_id"], fact["subject_node_id"], fact["workspace_id"]),
                ).fetchone()
                if subject_file is not None and subject_file[0] != span["file_node_id"]:
                    raise MigrationError(f"legacy upgrade blocked by disconnected fact evidence for fact {fact['fact_id']}; original database is preserved")
    if current_version == 3 and not _table_exists(connection, "evidence_records"):
        # v1-v3 persisted fact evidence as bare spans and relation/reference evidence
        # without a type or claim_ref. The missing provenance cannot be inferred
        # without inventing semantics, so fail closed before adding the v4 contract.
        legacy_fact = connection.execute(
            "SELECT fact_id FROM facts WHERE json_array_length(evidence_refs_json)>0 "
            "OR claim_kind IN ('static_behavior','test_exercised_behavior','explicit_obligation') LIMIT 1"
        ).fetchone() if _table_exists(connection, "facts") else None
        legacy_reference = connection.execute(
            "SELECT reference_id FROM code_references WHERE resolution_state IN ('resolved','external') LIMIT 1"
        ).fetchone() if _table_exists(connection, "code_references") else None
        legacy_relation = connection.execute(
            "SELECT relation_id FROM relations LIMIT 1"
        ).fetchone() if _table_exists(connection, "relations") else None
        if legacy_fact or legacy_reference or legacy_relation:
            detail = (f"fact {legacy_fact['fact_id']}" if legacy_fact else
                      f"reference {legacy_reference['reference_id']}" if legacy_reference else
                      f"relation {legacy_relation['relation_id']}")
            raise MigrationError(
                f"legacy upgrade blocked: {detail} lacks typed evidence/claim provenance; "
                "the original schema version, data, and active generation are preserved"
            )
    if current_version >= 4 and _table_exists(connection, "evidence_records"):
        for generation in connection.execute(
            "SELECT workspace_id,graph_generation FROM graph_generations"
        ):
            _assert_typed_provenance(connection, generation["workspace_id"], generation["graph_generation"])


def migrate(connection: sqlite3.Connection) -> int:
    """Apply pending migrations atomically and reject drift or unknown versions."""
    if connection.in_transaction:
        raise MigrationError("migrate() requires a connection outside a transaction")
    connection.execute("PRAGMA foreign_keys = ON")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise MigrationError("Foreign keys must be enabled before migration")
    migrations = list(_migrations())
    known_versions = {version for version, *_ in migrations}
    if len(known_versions) != len(migrations):
        raise MigrationError("Duplicate migration version")
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                   version INTEGER PRIMARY KEY CHECK(version > 0),
                   name TEXT NOT NULL,
                   checksum_sha256 TEXT NOT NULL CHECK(length(checksum_sha256) = 64),
                   applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
               ) STRICT"""
        )
        if known_versions and max(known_versions) != SCHEMA_VERSION:
            raise MigrationError("SCHEMA_VERSION does not match the latest migration")
        applied = {
            row["version"]: row["checksum_sha256"]
            for row in connection.execute("SELECT version, checksum_sha256 FROM schema_migrations")
        }
        unknown = set(applied) - known_versions
        if unknown:
            raise MigrationError(f"Database has unknown migration versions: {sorted(unknown)}")
        current_version = max(applied, default=0)
        for version, path, contents, checksum in migrations:
            if version in applied:
                if applied[version] != checksum:
                    raise MigrationError(f"Applied migration checksum changed: {path.name}")
                continue
            if version != current_version + 1:
                raise MigrationError(f"Migration sequence gap before version {version}")
            # Keep the writer lock from preflight through every pending version so
            # an upgrade either reaches the latest schema or remains at its start.
            _preflight_legacy_data(connection, current_version)
            script = contents.decode("utf-8")
            for statement in _split_sql(script):
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations(version, name, checksum_sha256) VALUES (?, ?, ?)",
                (version, path.name, checksum),
            )
            current_version = version
        connection.execute("COMMIT")
    except (sqlite3.Error, UnicodeError, MigrationError) as exc:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError(f"Migration failed and all pending versions were rolled back: {exc}") from exc
    return current_version


def _split_sql(script: str) -> list[str]:
    """Split migration SQL with SQLite's parser-aware completeness check."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise MigrationError("Migration ends with an incomplete SQL statement")
    return statements


def initialize(database: str | Path) -> int:
    """Open, migrate and close a database, returning its schema version."""
    connection = connect(database)
    try:
        return migrate(connection)
    finally:
        connection.close()
