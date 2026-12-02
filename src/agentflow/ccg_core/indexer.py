"""Workspace indexing through the existing SQLite generation publication boundary."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from .analyzers import Analysis, Import, Symbol, analyze
from .contracts import CONTRACT_VERSION
from .discovery import SourceFile, discover, load_exclusions
from .storage import connect, generation_write, initialize


PARSER_VERSION = "ccg-static-subset/0.1"


def workspace_id_for(root: Path) -> str:
    # Keep the M0 workspace identity derivation stable across existing databases.
    return "ws:" + hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:32]


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _node(tx, workspace_id: str, stable_key: str, kind: str) -> int:
    tx.execute(
        "INSERT INTO nodes(workspace_id,stable_key,kind,lifecycle_state) VALUES (?,?,?,'active') "
        "ON CONFLICT(workspace_id,stable_key) DO UPDATE SET kind=excluded.kind,lifecycle_state='active'",
        (workspace_id, stable_key, kind),
    )
    return int(tx.execute("SELECT node_id FROM nodes WHERE workspace_id=? AND stable_key=?", (workspace_id, stable_key)).fetchone()[0])


def _line_col(raw: bytes, offset: int) -> tuple[int, int]:
    prefix = raw[:offset].decode("utf-8", errors="replace")
    line = prefix.count("\n") + 1
    tail = prefix.rsplit("\n", 1)[-1]
    if tail.startswith("\ufeff"):
        tail = tail[1:]
    col = len(tail) + 1
    return line, col


def _insert_span(tx, workspace_id: str, file_node_id: int, raw: bytes, graph_generation: int, start: int, end: int) -> int:
    start_line, start_col = _line_col(raw, start)
    end_line, end_col = _line_col(raw, end)
    cursor = tx.execute(
        """INSERT INTO source_spans(workspace_id,file_node_id,region_id,start_offset,end_offset,offset_unit,
           start_line,end_line,column_unit,start_column,end_column,content_hash,graph_generation)
           VALUES (?,?,NULL,?,?,'utf8_byte',?,?,'unicode_scalar_1based',?,?,?,?)""",
        (workspace_id, file_node_id, start, end, start_line, end_line, start_col, end_col, _digest(raw), graph_generation),
    )
    return int(cursor.lastrowid)


def _module_name(path: str) -> str:
    return PurePosixPath(path).with_suffix("").as_posix().replace("/", ".")


def _resolve_import(source_path: str, specifier: str, language: str, paths: set[str]) -> str | None:
    p = PurePosixPath(source_path)
    suffixes = {"python": (".py", ".pyi"), "javascript": (".js", ".mjs", ".cjs", ".jsx"),
                "typescript": (".ts", ".mts", ".cts", ".tsx", ".js", ".jsx")}
    if language == "python":
        if specifier.startswith("."):
            dots = len(specifier) - len(specifier.lstrip("."))
            module = specifier[dots:]
            base = p.parent
            for _ in range(max(0, dots - 1)):
                base = base.parent
            stem = (base / module.replace(".", "/")).as_posix().strip(".")
        else:
            # Absolute imports depend on effective sys.path/package configuration;
            # M0 has no resolver context for that, so retain them as unresolved.
            return None
        candidates = [stem + ext for ext in suffixes["python"]] + [stem + "/__init__.py"]
        return next((name for name in candidates if name in paths), None)
    if not specifier.startswith("."):
        return None
    base = (p.parent / specifier).as_posix()
    candidates = [base] if PurePosixPath(base).suffix else []
    candidates += [base + ext for ext in suffixes[language]]
    candidates += [base.rstrip("/") + "/index" + ext for ext in suffixes[language]]
    return next((PurePosixPath(name).as_posix() for name in candidates if PurePosixPath(name).as_posix() in paths), None)


def _ensure_workspace(connection: sqlite3.Connection, workspace_id: str, root: Path) -> None:
    connection.execute("INSERT OR IGNORE INTO projects(project_id,name) VALUES (?,?)", (workspace_id, root.name or str(root)))
    connection.execute(
        "INSERT OR IGNORE INTO workspaces(workspace_id,project_id,root_path,analysis_policy) VALUES (?,?,?,'static_only')",
        (workspace_id, workspace_id, str(root.resolve())),
    )
    row = connection.execute("SELECT root_path FROM workspaces WHERE workspace_id=?", (workspace_id,)).fetchone()
    if row is None or Path(row[0]).resolve() != root.resolve():
        raise ValueError("workspace identity is already bound to a different root")


def _active_state(connection: sqlite3.Connection, workspace_id: str) -> tuple[int | None, dict[str, str], str | None]:
    row = connection.execute("SELECT active_generation_id FROM workspaces WHERE workspace_id=?", (workspace_id,)).fetchone()
    generation = row[0] if row else None
    if generation is None:
        return None, {}, None
    files = {r[0]: r[1] for r in connection.execute(
        "SELECT relative_path,content_hash FROM files WHERE workspace_id=?", (workspace_id,)
    )}
    gen = connection.execute("SELECT parser_manifest_json FROM graph_generations WHERE graph_generation=?", (generation,)).fetchone()
    return generation, files, gen[0] if gen else None


def _export_compact_map(root: Path, database: Path, workspace_id: str, graph_generation: int) -> str:
    """Atomically publish a small derived navigation map after SQLite commit."""
    # Keep AgentFlow's derived navigation map inside its dedicated CCG state
    # directory instead of creating or replacing a file in the project root.
    destination = database.parent / "codebase-graph.json"
    if destination.is_symlink():
        return "skipped_existing_unmanaged"
    if destination.exists():
        try:
            existing = json.loads(destination.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return "skipped_existing_unmanaged"
        if existing.get("generated_by") != "Code Context Graph":
            return "skipped_existing_unmanaged"
    connection = connect(database)
    try:
        files = [dict(row) for row in connection.execute(
            "SELECT relative_path,language,content_hash,analysis_status FROM files WHERE workspace_id=? ORDER BY relative_path",
            (workspace_id,),
        )]
        symbols = [dict(row) for row in connection.execute(
            """SELECT n.stable_key AS node_ref,sy.qualified_name,sy.symbol_kind,f.relative_path,sp.start_line
                 FROM symbols sy JOIN nodes n ON n.node_id=sy.node_id AND n.workspace_id=sy.workspace_id
                 JOIN files f ON f.node_id=sy.file_node_id AND f.workspace_id=sy.workspace_id
                 JOIN source_spans sp ON sp.span_id=sy.span_id AND sp.workspace_id=sy.workspace_id
                WHERE sy.workspace_id=? AND sy.graph_generation=? AND sy.symbol_kind<>'module'
                ORDER BY f.relative_path,sp.start_offset""",
            (workspace_id, graph_generation),
        )]
        relations = [dict(row) for row in connection.execute(
            """SELECT src.stable_key AS source_ref,dst.stable_key AS target_ref,r.relation_type
                 FROM relations r JOIN nodes src ON src.node_id=r.source_node_id
                 JOIN nodes dst ON dst.node_id=r.target_node_id
                WHERE r.workspace_id=? AND r.validated_generation_id=? ORDER BY source_ref,target_ref,r.relation_type""",
            (workspace_id, graph_generation),
        )]
    finally:
        connection.close()
    payload = {"generated_by": "Code Context Graph", "format_version": 1, "workspace_id": workspace_id,
               "graph_generation": graph_generation, "files": files, "symbols": symbols, "relations": relations}
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", delete=False,
                                         dir=destination.parent, prefix=".codebase-graph-", suffix=".tmp") as stream:
            temp_path = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
        os.replace(temp_path, destination)
        return "written"
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def _reuse_analysis(connection: sqlite3.Connection, workspace_id: str, generation: int, file: SourceFile) -> Analysis:
    row = connection.execute("SELECT node_id FROM files WHERE workspace_id=? AND relative_path=?", (workspace_id, file.relative_path)).fetchone()
    analysis = Analysis(file)
    if row is None:
        return analyze(file)
    file_id = row[0]
    for rec in connection.execute(
        """SELECT sy.name,sy.qualified_name,sy.symbol_kind,sp.start_offset,sp.end_offset,n.stable_key
             FROM symbols sy JOIN source_spans sp ON sp.span_id=sy.span_id AND sp.workspace_id=sy.workspace_id
             JOIN nodes n ON n.node_id=sy.node_id AND n.workspace_id=sy.workspace_id
            WHERE sy.workspace_id=? AND sy.graph_generation=? AND sy.file_node_id=? ORDER BY sp.start_offset""",
        (workspace_id, generation, file_id),
    ):
        if rec[2] != "module":
            analysis.symbols.append(Symbol(rec[0], rec[1], rec[2], rec[3], rec[4]))
    module = connection.execute("SELECT node_id FROM symbols WHERE workspace_id=? AND graph_generation=? AND file_node_id=? AND symbol_kind='module'", (workspace_id, generation, file_id)).fetchone()
    if module:
        for rec in connection.execute(
            """SELECT r.reference_kind,r.span_id,r.contract_ref,r.resolution_state,sp.start_offset,sp.end_offset
                 FROM code_references r JOIN source_spans sp ON sp.span_id=r.span_id
                WHERE r.workspace_id=? AND r.graph_generation=? AND r.source_node_id=?""",
            (workspace_id, generation, module[0]),
        ):
            try:
                metadata = json.loads(rec[2])
                specifier = metadata["specifier"]
                dynamic = bool(metadata.get("dynamic"))
            except (TypeError, ValueError, KeyError):
                continue
            analysis.imports.append(Import(specifier, rec[4], rec[5], rec[0], dynamic, metadata.get("member_name")))
    return analysis


def index_workspace(
    root: str | Path,
    database: str | Path | None = None,
    *,
    exclude: tuple[str, ...] = (),
    force: bool = False,
) -> dict[str, Any]:
    base = Path(root).expanduser().resolve(strict=True)
    if not base.is_dir():
        raise ValueError("workspace root must be a directory")
    db_path = Path(database).expanduser().resolve() if database else base / ".codegraph" / "graph.db"
    if db_path == base or base in db_path.parents:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    sources = discover(base, exclude=exclude)
    workspace_id = workspace_id_for(base)
    schema_version = initialize(db_path)
    connection = connect(db_path)
    try:
        _ensure_workspace(connection, workspace_id, base)
        active, old_hashes, old_manifest = _active_state(connection, workspace_id)
        patterns = load_exclusions(base, exclude)
        manifest = {"parser": PARSER_VERSION, "contract": CONTRACT_VERSION, "exclusions": list(patterns), "languages": ["python", "javascript", "typescript"]}
        manifest_json = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
        same = (active is not None and old_hashes == {f.relative_path: f.sha256 for f in sources}
                and old_manifest == manifest_json)
        if same and not force:
            json_export = _export_compact_map(base, db_path, workspace_id, active)
            return {"workspace_id": workspace_id, "graph_generation": active, "status": "unchanged",
                    "files": len(sources), "parsed_files": 0, "schema_version": schema_version,
                    "json_export": json_export, "database": str(db_path)}
        try:
            previous_manifest = json.loads(old_manifest) if old_manifest else {}
        except (TypeError, json.JSONDecodeError):
            previous_manifest = {}
        can_reuse = (active is not None and not force
                     and previous_manifest.get("parser") == PARSER_VERSION
                     and previous_manifest.get("contract") == CONTRACT_VERSION)
        analyses: list[Analysis] = []
        changed_paths = {f.relative_path for f in sources if old_hashes.get(f.relative_path) != f.sha256}
        for source in sources:
            if can_reuse and source.relative_path not in changed_paths:
                analyses.append(_reuse_analysis(connection, workspace_id, active, source))
            else:
                analyses.append(analyze(source))
        path_set = {source.relative_path for source in sources}
        by_path = {a.source.relative_path: a for a in analyses}
        resolved: dict[tuple[str, int, str, str | None], tuple[str, str | None] | None] = {}
        for analysis in analyses:
            for occurrence in analysis.imports:
                target = None if occurrence.dynamic else _resolve_import(analysis.source.relative_path, occurrence.specifier, analysis.source.language, path_set)
                target_symbol: str | None = None
                if target and occurrence.member_name:
                    matches = [symbol for symbol in by_path[target].symbols if symbol.name == occurrence.member_name]
                    if len(matches) == 1:
                        target_symbol = matches[0].qualified_name
                    else:
                        target = None
                resolved[(analysis.source.relative_path, occurrence.start, occurrence.specifier, occurrence.member_name)] = (target, target_symbol) if target else None

        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        all_hash = _digest(json.dumps([(f.relative_path, f.sha256) for f in sources], separators=(",", ":")).encode())
        diagnostic_count = sum(1 for a in analyses if a.diagnostic)
        coverage = 1.0 if not analyses else (len(analyses) - diagnostic_count) / len(analyses)
        cursor = connection.execute(
            "INSERT INTO graph_generations(workspace_id,generation_state,created_at,contract_version,parser_manifest_json,coverage,diagnostic_count,manifest_sha256) VALUES (?,'building',?,?,?,?,?,?)",
            (workspace_id, now, CONTRACT_VERSION, manifest_json, coverage, diagnostic_count, all_hash),
        )
        new_generation = int(cursor.lastrowid)
        try:
            with generation_write(connection, workspace_id, new_generation,
                                  generation_state="partial" if diagnostic_count else "committed", published_at=now) as tx:
                if active is not None:
                    tx.execute("UPDATE workspaces SET active_generation_id=NULL WHERE workspace_id=?", (workspace_id,))
                    tx.execute("DELETE FROM evidence_records WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM diagnostics WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM relation_occurrences WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM relation_candidates WHERE workspace_id=? AND reference_id IN (SELECT reference_id FROM code_references WHERE workspace_id=? AND graph_generation=?)", (workspace_id, workspace_id, active))
                    tx.execute("DELETE FROM code_references WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM relations WHERE workspace_id=? AND validated_generation_id=?", (workspace_id, active))
                    tx.execute("DELETE FROM facts WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("UPDATE symbols SET parent_node_id=NULL WHERE workspace_id=?", (workspace_id,))
                    tx.execute("DELETE FROM symbols WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM source_spans WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM code_regions WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                    tx.execute("DELETE FROM files WHERE workspace_id=?", (workspace_id,))
                    tx.execute("DELETE FROM graph_generations WHERE workspace_id=? AND graph_generation=?", (workspace_id, active))
                tx.execute("UPDATE nodes SET lifecycle_state='removed' WHERE workspace_id=?", (workspace_id,))
                file_nodes: dict[str, int] = {}
                module_nodes: dict[str, int] = {}
                symbol_nodes: dict[tuple[str, str], int] = {}
                file_bytes = {a.source.relative_path: a.source.content for a in analyses}
                for a in analyses:
                    src = a.source
                    fid = _node(tx, workspace_id, "file:" + src.relative_path, "file")
                    file_nodes[src.relative_path] = fid
                    tx.execute("INSERT INTO files(node_id,workspace_id,relative_path,language,content_hash,size_bytes,analysis_status) VALUES (?,?,?,?,?,?,?)",
                               (fid, workspace_id, src.relative_path, src.language, src.sha256, len(src.content), "failed" if a.diagnostic else "supported"))
                    module_key = "symbol:" + src.relative_path + "::<module>"
                    mid = _node(tx, workspace_id, module_key, "symbol")
                    module_nodes[src.relative_path] = mid
                    symbol_nodes[(src.relative_path, "<module>")] = mid
                    for symbol in a.symbols:
                        skey = "symbol:" + src.relative_path + ":" + symbol.qualified_name + ":" + symbol.kind
                        sid = _node(tx, workspace_id, skey, "symbol")
                        symbol_nodes[(src.relative_path, symbol.qualified_name)] = sid
                for a in analyses:
                    src = a.source
                    raw = src.content
                    # Module symbol is a stable anchor for file-level declarations and imports.
                    module_start = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
                    module_span = _insert_span(tx, workspace_id, file_nodes[src.relative_path], raw, new_generation, module_start, len(raw))
                    tx.execute("INSERT INTO symbols(node_id,workspace_id,file_node_id,parent_node_id,name,qualified_name,symbol_kind,span_id,graph_generation,confidence_level) VALUES (?,?,?,NULL,?,?, 'module',?,?, 'high')",
                               (module_nodes[src.relative_path], workspace_id, file_nodes[src.relative_path], _module_name(src.relative_path), _module_name(src.relative_path), module_span, new_generation))
                    if a.diagnostic:
                        code, _, line = a.diagnostic.partition(":")
                        subject = f"{src.relative_path}:{line}" if line else src.relative_path
                        tx.execute("INSERT INTO diagnostics(workspace_id,graph_generation,severity,diagnostic_code,message_sanitized,subject_ref) VALUES (?,?, 'warning',?,?,?)",
                                   (workspace_id, new_generation, code, "Static parser could not analyze this file; no source text was retained.", subject))
                    counts: dict[tuple[str, str], int] = {}
                    for symbol in a.symbols:
                        pair = (symbol.qualified_name, symbol.kind)
                        ordinal = counts.get(pair, 0); counts[pair] = ordinal + 1
                        stable_key = "symbol:" + src.relative_path + ":" + symbol.qualified_name + ":" + symbol.kind
                        if ordinal:
                            stable_key += f":{ordinal}"
                            # Keep duplicate declarations addressable without collapsing them.
                            sid = _node(tx, workspace_id, stable_key, "symbol")
                            symbol_nodes[(src.relative_path, symbol.qualified_name + f"#{ordinal}")] = sid
                        else:
                            sid = symbol_nodes[(src.relative_path, symbol.qualified_name)]
                        span = _insert_span(tx, workspace_id, file_nodes[src.relative_path], raw, new_generation, symbol.start, symbol.end)
                        parent = symbol_nodes.get((src.relative_path, symbol.parent)) if symbol.parent else module_nodes[src.relative_path]
                        tx.execute("INSERT INTO symbols(node_id,workspace_id,file_node_id,parent_node_id,name,qualified_name,symbol_kind,span_id,graph_generation,confidence_level) VALUES (?,?,?,?,?,?,?,?,?,'high')",
                                   (sid, workspace_id, file_nodes[src.relative_path], parent, symbol.name, symbol.qualified_name, symbol.kind, span, new_generation))
                # Imports are confirmed only if a repository-local destination file is identified.
                relation_groups: dict[tuple[int, int, str], list[tuple[int, int, str]]] = {}
                for a in analyses:
                    src = a.source
                    module_id = module_nodes[src.relative_path]
                    for index, imp in enumerate(a.imports):
                        span = _insert_span(tx, workspace_id, file_nodes[src.relative_path], src.content, new_generation, imp.start, imp.end)
                        target_resolution = resolved.get((src.relative_path, imp.start, imp.specifier, imp.member_name))
                        target_path, target_symbol = target_resolution if target_resolution else (None, None)
                        target_id = (symbol_nodes.get((target_path, target_symbol)) if target_symbol else module_nodes.get(target_path)) if target_path else None
                        state = "resolved" if target_id is not None else ("dynamic" if imp.dynamic else "unresolved")
                        ref_key = f"reference:{src.relative_path}:{imp.start}:{index}"
                        metadata = json.dumps({"reference_ref": ref_key, "specifier": imp.specifier, "dynamic": imp.dynamic,
                                               "member_name": imp.member_name}, separators=(",", ":"))
                        cur = tx.execute(
                            """INSERT INTO code_references(workspace_id,source_node_id,reference_kind,span_id,resolution_state,
                               resolved_target_node_id,resolution_method,confidence_level,graph_generation,contract_ref,evidence_refs_json)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                            (workspace_id, module_id, "import", span, state, target_id, "import_binding" if target_id is not None else None,
                             "high" if target_id is not None else "low", new_generation, metadata, "[]"),
                        )
                        reference_id = int(cur.lastrowid)
                        if target_id is not None:
                            claim_ref = metadata
                            evidence_ref = f"evidence:{workspace_id}:{ref_key}"
                            tx.execute("UPDATE code_references SET contract_ref=?,evidence_refs_json=? WHERE reference_id=?",
                                       (claim_ref, json.dumps([evidence_ref]), reference_id))
                            target_key = ("symbol:" + target_path + "::<module>" if target_symbol is None else
                                          "symbol:" + target_path + ":" + target_symbol + ":" + next(s.kind for s in by_path[target_path].symbols if s.qualified_name == target_symbol))
                            tx.execute("""INSERT INTO evidence_records(evidence_ref,workspace_id,graph_generation,evidence_kind,source_ref,
                              source_node_id,claim_ref,claim_type,claim_id,supports_node_id,supports_ref,span_id,freshness,limitations_json)
                              VALUES (?,?,?,'code',?,?,?,'reference',?,?,?,?,'verified_current','[]')""",
                                       (evidence_ref, workspace_id, new_generation, "symbol:" + src.relative_path + "::<module>", module_id,
                                        claim_ref, reference_id, target_id, target_key, span))
                            group = (module_id, target_id, "IMPORTS")
                            relation_groups.setdefault(group, []).append((span, reference_id, ref_key))
                for (source_id, target_id, relation_type), occurrences in relation_groups.items():
                    contract_ref = f"relation:{source_id}:{target_id}:{relation_type}"
                    cur = tx.execute("""INSERT INTO relations(workspace_id,source_node_id,target_node_id,relation_type,build_context_id,
                       resolution_method,confidence_level,validated_generation_id,contract_ref,evidence_refs_json)
                       VALUES (?,?,?, ?,NULL,'import_binding','high',?,?,?)""",
                                     (workspace_id, source_id, target_id, relation_type, new_generation, contract_ref, "[]"))
                    relation_id = int(cur.lastrowid)
                    evidence_refs: list[str] = []
                    for span, _reference_id, ref_key in occurrences:
                        ev_ref = f"evidence:{workspace_id}:relation:{ref_key}"
                        tx.execute("INSERT INTO relation_occurrences(relation_id,span_id,workspace_id,graph_generation) VALUES (?,?,?,?)",
                                   (relation_id, span, workspace_id, new_generation))
                        tx.execute("""INSERT INTO evidence_records(evidence_ref,workspace_id,graph_generation,evidence_kind,source_ref,
                          source_node_id,claim_ref,claim_type,claim_id,supports_node_id,supports_ref,span_id,freshness,limitations_json)
                          VALUES (?,?,?,'code',?,?,?,'relation',?,?,?,?,'verified_current','[]')""",
                                   (ev_ref, workspace_id, new_generation, "symbol:" + next(path for path, nid in module_nodes.items() if nid == source_id) + "::<module>",
                                    source_id, contract_ref, relation_id, target_id, "node:" + str(target_id), span))
                        evidence_refs.append(ev_ref)
                    tx.execute("UPDATE relations SET evidence_refs_json=? WHERE relation_id=?", (json.dumps(evidence_refs), relation_id))
            # Mark generation-local diagnostics for unsupported syntax as compact operational records.
            # The stored parser status carries the per-file outcome; no source text is copied to the graph.
        except BaseException:
            # generation_write rolls back staging. Remove its uncommitted building shell without touching old active data.
            connection.execute("DELETE FROM graph_generations WHERE graph_generation=? AND workspace_id=?", (new_generation, workspace_id))
            raise
        json_export = _export_compact_map(base, db_path, workspace_id, new_generation)
        return {"workspace_id": workspace_id, "graph_generation": new_generation, "status": "indexed" if active is None else "updated",
                "files": len(sources), "parsed_files": len(changed_paths) if can_reuse else len(sources),
                "symbols": sum(len(a.symbols) + 1 for a in analyses), "imports": sum(len(a.imports) for a in analyses),
                "resolved_imports": sum(1 for targets in resolved.values() if targets), "diagnostics": sum(1 for a in analyses if a.diagnostic),
                "coverage": coverage, "generation_state": "partial" if diagnostic_count else "committed",
                "schema_version": schema_version, "json_export": json_export, "database": str(db_path)}
    finally:
        connection.close()
