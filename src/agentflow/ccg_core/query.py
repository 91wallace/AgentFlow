"""Compact read-only queries shared by the CLI and MCP transports."""

from __future__ import annotations

import sqlite3
import json
from pathlib import Path
from typing import Any

from .indexer import workspace_id_for
from .storage import connect

FRESHNESS_NOTE = "Hashes were verified at graph publication; this read does not rescan workspace files. Run update after source changes."


def open_graph(root: str | Path, database: str | Path | None = None) -> tuple[sqlite3.Connection | None, str, int | None]:
    base = Path(root).expanduser().resolve(strict=True)
    db_path = Path(database).expanduser().resolve() if database else base / ".codegraph" / "graph.db"
    if not db_path.is_file():
        return None, workspace_id_for(base), None
    connection = connect(db_path)
    row = connection.execute("SELECT active_generation_id FROM workspaces WHERE workspace_id=?", (workspace_id_for(base),)).fetchone()
    return connection, workspace_id_for(base), row[0] if row else None


def status(root: str | Path, database: str | Path | None = None) -> dict[str, Any]:
    connection, workspace_id, generation = open_graph(root, database)
    if connection is None:
        return {"workspace_id": workspace_id, "graph_generation": None, "freshness": "stale_or_unknown", "indexed": False}
    try:
        if generation is None:
            return {"workspace_id": workspace_id, "graph_generation": None, "freshness": "stale_or_unknown", "indexed": False}
        counts = {}
        for table, generation_column in (("files", "1=1"), ("symbols", "graph_generation=?"),
                                         ("code_references", "graph_generation=?"), ("relations", "validated_generation_id=?"),
                                         ("diagnostics", "graph_generation=?")):
            sql = f"SELECT count(*) FROM {table} WHERE workspace_id=?" + ("" if generation_column == "1=1" else f" AND {generation_column}")
            args = (workspace_id,) if generation_column == "1=1" else (workspace_id, generation)
            counts[table] = connection.execute(sql, args).fetchone()[0]
        gen = connection.execute("SELECT generation_state,published_at FROM graph_generations WHERE graph_generation=? AND workspace_id=?", (generation, workspace_id)).fetchone()
        return {"workspace_id": workspace_id, "graph_generation": generation,
                "generation_state": gen[0], "published_at": gen[1], "freshness": "likely_current",
                "freshness_note": FRESHNESS_NOTE, "indexed": True, **counts}
    finally:
        connection.close()


def search(root: str | Path, query: str, *, limit: int = 20, database: str | Path | None = None) -> dict[str, Any]:
    connection, workspace_id, generation = open_graph(root, database)
    if connection is None:
        return {"results": [], "graph_generation": None, "freshness": "stale_or_unknown"}
    try:
        if generation is None:
            return {"results": [], "graph_generation": None, "freshness": "stale_or_unknown"}
        q = query.strip()
        if not q:
            return {"results": [], "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE}
        like = "%" + q.replace("%", "\\%").replace("_", "\\_") + "%"
        rows = connection.execute(
            """SELECT n.node_id,n.stable_key,n.kind,f.relative_path,f.language,sy.name,sy.qualified_name,
                      sy.symbol_kind,sp.start_line,sp.start_column
                 FROM nodes n LEFT JOIN symbols sy ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id AND sy.graph_generation=?
                 LEFT JOIN files f ON f.node_id=COALESCE(sy.file_node_id,n.node_id) AND f.workspace_id=n.workspace_id
                 LEFT JOIN source_spans sp ON sp.span_id=sy.span_id AND sp.workspace_id=sy.workspace_id
                WHERE n.workspace_id=? AND n.lifecycle_state='active'
                  AND ((f.relative_path LIKE ? ESCAPE '\\') OR (sy.name LIKE ? ESCAPE '\\') OR (sy.qualified_name LIKE ? ESCAPE '\\'))
                ORDER BY CASE WHEN sy.name=? THEN 0 WHEN sy.qualified_name=? THEN 1 ELSE 2 END,
                         COALESCE(f.relative_path,''),COALESCE(sy.qualified_name,'') LIMIT ?""",
            (generation, workspace_id, like, like, like, q, q, max(1, min(int(limit), 100))),
        ).fetchall()
        return {"query": q, "graph_generation": generation, "freshness": "likely_current",
                "freshness_note": FRESHNESS_NOTE,
                "results": [{"node_ref": r[1], "node_id": r[0], "kind": r[2], "path": r[3], "language": r[4],
                             "name": r[5], "qualified_name": r[6], "symbol_kind": r[7], "line": r[8], "column": r[9]}
                            for r in rows]}
    finally:
        connection.close()


def context(root: str | Path, node_ref: str, *, limit: int = 50, database: str | Path | None = None,
            evidence_ref: str | None = None, expected_graph_generation: int | None = None) -> dict[str, Any]:
    connection, workspace_id, generation = open_graph(root, database)
    if connection is None:
        return {"node": None, "graph_generation": None, "freshness": "stale_or_unknown"}
    try:
        if generation is None:
            return {"node": None, "graph_generation": None, "freshness": "stale_or_unknown"}
        if expected_graph_generation is not None and expected_graph_generation != generation:
            return {"node": None, "graph_generation": generation, "freshness": "stale_or_unknown",
                    "evidence_status": "generation_changed", "expected_graph_generation": expected_graph_generation}
        if evidence_ref is not None:
            evidence = connection.execute(
                """SELECT evidence_ref,evidence_kind,source_ref,claim_ref,claim_type,claim_id,span_id,freshness,limitations_json
                     FROM evidence_records WHERE workspace_id=? AND graph_generation=? AND evidence_ref=?""",
                (workspace_id, generation, evidence_ref),
            ).fetchone()
            if evidence is None:
                return {"node": None, "graph_generation": generation, "freshness": "stale_or_unknown",
                        "evidence_status": "not_found_in_active_generation", "evidence_ref": evidence_ref}
            span = None
            if evidence[6] is not None:
                span = connection.execute(
                    "SELECT f.relative_path,s.start_line,s.start_column,s.end_line,s.end_column FROM source_spans s JOIN files f ON f.node_id=s.file_node_id WHERE s.span_id=? AND s.workspace_id=? AND s.graph_generation=?",
                    (evidence[6], workspace_id, generation),
                ).fetchone()
            return {"node": None, "graph_generation": generation, "freshness": evidence[7],
                    "freshness_note": FRESHNESS_NOTE, "evidence_status": "found",
                    "evidence": {"evidence_ref": evidence[0], "evidence_kind": evidence[1], "source_ref": evidence[2],
                                 "claim_ref": evidence[3], "claim_type": evidence[4], "claim_id": evidence[5],
                                 "location": dict(span) if span else None, "limitations": json.loads(evidence[8])}}
        row = connection.execute(
            """SELECT n.node_id,n.stable_key,n.kind,f.relative_path,f.language,sy.name,sy.qualified_name,
                      sy.symbol_kind,sp.start_line,sp.start_column
                 FROM nodes n LEFT JOIN symbols sy ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id AND sy.graph_generation=?
                 LEFT JOIN files f ON f.node_id=COALESCE(sy.file_node_id,n.node_id) AND f.workspace_id=n.workspace_id
                 LEFT JOIN source_spans sp ON sp.span_id=sy.span_id AND sp.workspace_id=sy.workspace_id
                WHERE n.workspace_id=? AND n.lifecycle_state='active'
                  AND (n.stable_key=? OR sy.qualified_name=? OR CAST(n.node_id AS TEXT)=? OR f.relative_path=?) LIMIT 1""",
            (generation, workspace_id, node_ref, node_ref, node_ref, node_ref),
        ).fetchone()
        if row is None:
            return {"node": None, "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE}
        relation_node_id = row[0]
        if row[2] == "file":
            module_row = connection.execute(
                "SELECT node_id FROM symbols WHERE workspace_id=? AND graph_generation=? AND file_node_id=? AND symbol_kind='module'",
                (workspace_id, generation, row[0]),
            ).fetchone()
            if module_row:
                relation_node_id = module_row[0]
        refs = connection.execute(
            """SELECT r.reference_kind,r.resolution_state,r.reference_id,
                      src.stable_key,dst.stable_key,sp.start_line,sp.start_column,r.resolution_method,r.evidence_refs_json
                 FROM code_references r JOIN nodes src ON src.node_id=r.source_node_id
                 LEFT JOIN nodes dst ON dst.node_id=r.resolved_target_node_id
                 JOIN source_spans sp ON sp.span_id=r.span_id
                WHERE r.workspace_id=? AND r.graph_generation=? AND (r.source_node_id=? OR r.resolved_target_node_id=?)
                ORDER BY sp.start_line LIMIT ?""",
            (workspace_id, generation, relation_node_id, relation_node_id, max(1, min(int(limit), 100))),
        ).fetchall()
        rels = connection.execute(
            """SELECT r.relation_id,r.relation_type,src.stable_key,dst.stable_key,r.confidence_level,r.resolution_method,r.evidence_refs_json,
                      (SELECT s.start_line FROM relation_occurrences o JOIN source_spans s ON s.span_id=o.span_id
                        WHERE o.relation_id=r.relation_id ORDER BY s.start_line LIMIT 1)
                 FROM relations r JOIN nodes src ON src.node_id=r.source_node_id JOIN nodes dst ON dst.node_id=r.target_node_id
                WHERE r.workspace_id=? AND r.validated_generation_id=? AND (r.source_node_id=? OR r.target_node_id=?)
                ORDER BY r.relation_type LIMIT ?""",
            (workspace_id, generation, relation_node_id, relation_node_id, max(1, min(int(limit), 100))),
        ).fetchall()
        return {"node": {"node_ref": row[1], "node_id": row[0], "kind": row[2], "path": row[3], "language": row[4],
                         "name": row[5], "qualified_name": row[6], "symbol_kind": row[7], "line": row[8], "column": row[9]},
                "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE,
                "references": [{"kind": r[0], "state": r[1], "reference_ref": f"reference:{r[2]}", "source": r[3], "target": r[4], "line": r[5], "column": r[6],
                                "method": r[7], "evidence_refs": json.loads(r[8])} for r in refs],
                "relations": [{"relation_id": r[0], "type": r[1], "source": r[2], "target": r[3], "confidence": r[4], "method": r[5],
                               "evidence_refs": json.loads(r[6]), "line": r[7]} for r in rels]}
    finally:
        connection.close()


def impact(root: str | Path, node_ref: str, *, limit: int = 50, database: str | Path | None = None) -> dict[str, Any]:
    connection, workspace_id, generation = open_graph(root, database)
    if connection is None:
        return {"impacts": [], "graph_generation": None, "freshness": "stale_or_unknown", "scope": "one-hop confirmed only"}
    try:
        if generation is None:
            return {"impacts": [], "graph_generation": None, "freshness": "stale_or_unknown", "scope": "one-hop confirmed only"}
        node = connection.execute("SELECT node_id FROM nodes WHERE workspace_id=? AND lifecycle_state='active' AND (stable_key=? OR CAST(node_id AS TEXT)=?)", (workspace_id, node_ref, node_ref)).fetchone()
        if node is None:
            return {"impacts": [], "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE, "scope": "one-hop confirmed only"}
        rows = connection.execute(
            """SELECT src.node_id,src.stable_key,f.relative_path,r.relation_type,
                      (SELECT s.start_line FROM relation_occurrences o JOIN source_spans s ON s.span_id=o.span_id
                        WHERE o.relation_id=r.relation_id ORDER BY s.start_line LIMIT 1)
                 FROM relations r JOIN nodes src ON src.node_id=r.source_node_id
                 LEFT JOIN files f ON f.node_id=COALESCE((SELECT sy.file_node_id FROM symbols sy WHERE sy.node_id=src.node_id AND sy.workspace_id=src.workspace_id AND sy.graph_generation=?),src.node_id)
                WHERE r.workspace_id=? AND r.validated_generation_id=? AND r.target_node_id=?
                ORDER BY src.stable_key,r.relation_type LIMIT 1001""",
            (generation, workspace_id, generation, node[0]),
        ).fetchall()
        grouped: dict[int, dict[str, Any]] = {}
        reasons_truncated = False
        for row in rows[:1000]:
            item = grouped.setdefault(row[0], {"node_id": row[0], "node_ref": row[1], "path": row[2],
                                               "state": "confirmed", "justifications": []})
            reason = {"relation": row[3], "line": row[4]}
            if reason not in item["justifications"]:
                if len(item["justifications"]) < 10:
                    item["justifications"].append(reason)
                else:
                    reasons_truncated = True
        ordered = [grouped[key] for key in sorted(grouped, key=lambda item: grouped[item]["node_ref"])]
        bounded_limit = max(1, min(int(limit), 100))
        impacts = ordered[:bounded_limit]
        has_more = len(ordered) > bounded_limit or len(rows) > 1000
        return {"target": node_ref, "graph_generation": generation, "freshness": "likely_current",
                "freshness_note": FRESHNESS_NOTE,
                "scope": "one-hop confirmed relations only; potential paths are not traversed",
                "complete": not has_more, "has_more": has_more,
                "justifications_may_be_incomplete": reasons_truncated or len(rows) > 1000,
                "impacts": impacts}
    finally:
        connection.close()


def imports(root: str | Path, node_ref: str, *, limit: int = 100, database: str | Path | None = None) -> dict[str, Any]:
    connection, workspace_id, generation = open_graph(root, database)
    if connection is None:
        return {"imports": [], "graph_generation": None, "freshness": "stale_or_unknown"}
    try:
        if generation is None:
            return {"imports": [], "graph_generation": None, "freshness": "stale_or_unknown"}
        row = connection.execute("SELECT n.node_id,n.stable_key FROM nodes n LEFT JOIN symbols sy ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id AND sy.graph_generation=? LEFT JOIN files f ON f.node_id=COALESCE(sy.file_node_id,n.node_id) AND f.workspace_id=n.workspace_id WHERE n.workspace_id=? AND n.lifecycle_state='active' AND (n.stable_key=? OR CAST(n.node_id AS TEXT)=? OR f.relative_path=?)", (generation, workspace_id, node_ref, node_ref, node_ref)).fetchone()
        if row is None:
            return {"imports": [], "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE}
        module_id = row[0]
        module = connection.execute("SELECT node_id FROM symbols WHERE workspace_id=? AND graph_generation=? AND file_node_id=? AND symbol_kind='module'", (workspace_id, generation, module_id)).fetchone()
        if module is None and row[1].startswith("symbol:"):
            file_id = connection.execute("SELECT file_node_id FROM symbols WHERE workspace_id=? AND graph_generation=? AND node_id=?", (workspace_id, generation, module_id)).fetchone()
            if file_id:
                module = connection.execute("SELECT node_id FROM symbols WHERE workspace_id=? AND graph_generation=? AND file_node_id=? AND symbol_kind='module'", (workspace_id, generation, file_id[0])).fetchone()
        if module is None:
            file_node = connection.execute("SELECT node_id FROM files WHERE workspace_id=? AND node_id=?", (workspace_id, module_id)).fetchone()
            if file_node is None:
                return {"imports": [], "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE}
            module = connection.execute("SELECT node_id FROM symbols WHERE workspace_id=? AND graph_generation=? AND file_node_id=? AND symbol_kind='module'", (workspace_id, generation, module_id)).fetchone()
        if module is None:
            return {"imports": [], "graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE}
        rows = connection.execute(
            """SELECT r.resolution_state,r.contract_ref,src.stable_key,dst.stable_key,sp.start_line,sp.start_column
                 FROM code_references r JOIN nodes src ON src.node_id=r.source_node_id
                 LEFT JOIN nodes dst ON dst.node_id=r.resolved_target_node_id
                 JOIN source_spans sp ON sp.span_id=r.span_id
                WHERE r.workspace_id=? AND r.graph_generation=? AND r.source_node_id=?
                ORDER BY sp.start_line LIMIT ?""",
            (workspace_id, generation, module[0], max(1, min(int(limit), 100))),
        ).fetchall()
        values = []
        for r in rows:
            try:
                metadata = json.loads(r[1])
            except (ValueError, TypeError):
                metadata = {}
            values.append({"specifier": metadata.get("specifier"), "kind": "import", "state": r[0],
                           "source": r[2], "target": r[3], "line": r[4], "column": r[5]})
        return {"graph_generation": generation, "freshness": "likely_current", "freshness_note": FRESHNESS_NOTE, "imports": values}
    finally:
        connection.close()
