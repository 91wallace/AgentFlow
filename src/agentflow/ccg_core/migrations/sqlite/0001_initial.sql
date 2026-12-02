-- CCG SQLite schema v1. SQLite is authoritative; all paths are workspace-relative.
CREATE TABLE projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 300)
) STRICT;

CREATE TABLE workspaces (
    workspace_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    root_path TEXT NOT NULL CHECK(length(root_path) BETWEEN 1 AND 4096),
    analysis_policy TEXT NOT NULL CHECK(analysis_policy = 'static_only'),
    active_generation_id INTEGER,
    UNIQUE(workspace_id, project_id),
    FOREIGN KEY(active_generation_id, workspace_id)
        REFERENCES graph_generations(graph_generation, workspace_id)
) STRICT;

CREATE TABLE graph_generations (
    graph_generation INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    generation_state TEXT NOT NULL CHECK(generation_state IN ('building','committed','partial','invalid')),
    created_at TEXT NOT NULL,
    published_at TEXT,
    contract_version TEXT NOT NULL,
    parser_manifest_json TEXT NOT NULL CHECK(json_valid(parser_manifest_json)),
    coverage REAL NOT NULL CHECK(coverage BETWEEN 0 AND 1),
    diagnostic_count INTEGER NOT NULL DEFAULT 0 CHECK(diagnostic_count >= 0),
    manifest_sha256 TEXT NOT NULL CHECK(length(manifest_sha256) = 64),
    UNIQUE(graph_generation, workspace_id)
) STRICT;

CREATE TABLE build_contexts (
    build_context_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    config_digest TEXT NOT NULL CHECK(length(config_digest) = 64),
    config_files_json TEXT NOT NULL CHECK(json_valid(config_files_json)),
    language TEXT NOT NULL,
    effective INTEGER NOT NULL DEFAULT 0 CHECK(effective IN (0,1)),
    UNIQUE(build_context_id, workspace_id)
) STRICT;

CREATE TABLE nodes (
    node_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    stable_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    lifecycle_state TEXT NOT NULL DEFAULT 'active' CHECK(lifecycle_state IN ('active','removed','unknown')),
    UNIQUE(workspace_id, stable_key),
    UNIQUE(node_id, workspace_id)
) STRICT;

CREATE TABLE files (
    node_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    relative_path TEXT NOT NULL CHECK(length(relative_path) > 0 AND relative_path NOT LIKE '/%' AND relative_path NOT LIKE '../%' AND relative_path NOT LIKE '%/../%' AND relative_path NOT LIKE '%/..' AND instr(relative_path,char(92)) = 0),
    language TEXT NOT NULL,
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64),
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    analysis_status TEXT NOT NULL CHECK(analysis_status IN ('supported','partial','failed','skipped')),
    build_context_id TEXT,
    FOREIGN KEY(node_id, workspace_id) REFERENCES nodes(node_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(build_context_id, workspace_id) REFERENCES build_contexts(build_context_id, workspace_id),
    UNIQUE(workspace_id, relative_path),
    UNIQUE(node_id, workspace_id)
) STRICT;

CREATE TABLE code_regions (
    region_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    file_node_id INTEGER NOT NULL,
    language TEXT NOT NULL,
    scope TEXT NOT NULL,
    start_offset INTEGER NOT NULL CHECK(start_offset >= 0),
    end_offset INTEGER NOT NULL CHECK(end_offset >= start_offset),
    offset_unit TEXT NOT NULL DEFAULT 'utf8_byte' CHECK(offset_unit = 'utf8_byte'),
    graph_generation INTEGER NOT NULL,
    FOREIGN KEY(file_node_id, workspace_id) REFERENCES files(node_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(graph_generation, workspace_id) REFERENCES graph_generations(graph_generation, workspace_id),
    UNIQUE(region_id, workspace_id)
) STRICT;

CREATE TABLE source_spans (
    span_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    file_node_id INTEGER NOT NULL,
    region_id INTEGER,
    start_offset INTEGER NOT NULL CHECK(start_offset >= 0),
    end_offset INTEGER NOT NULL CHECK(end_offset >= start_offset),
    offset_unit TEXT NOT NULL DEFAULT 'utf8_byte' CHECK(offset_unit = 'utf8_byte'),
    start_line INTEGER NOT NULL CHECK(start_line >= 1),
    end_line INTEGER NOT NULL CHECK(end_line >= start_line),
    column_unit TEXT NOT NULL DEFAULT 'unicode_scalar_1based' CHECK(column_unit = 'unicode_scalar_1based'),
    start_column INTEGER CHECK(start_column IS NULL OR start_column >= 0),
    end_column INTEGER CHECK(end_column IS NULL OR end_column >= 0),
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64),
    graph_generation INTEGER NOT NULL,
    FOREIGN KEY(file_node_id, workspace_id) REFERENCES files(node_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(region_id, workspace_id) REFERENCES code_regions(region_id, workspace_id),
    FOREIGN KEY(graph_generation, workspace_id) REFERENCES graph_generations(graph_generation, workspace_id),
    UNIQUE(span_id, workspace_id),
    UNIQUE(span_id, workspace_id, graph_generation)
) STRICT;

CREATE TABLE symbols (
    node_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    file_node_id INTEGER NOT NULL,
    parent_node_id INTEGER,
    name TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    symbol_kind TEXT NOT NULL,
    span_id INTEGER NOT NULL,
    graph_generation INTEGER NOT NULL,
    confidence_level TEXT NOT NULL CHECK(confidence_level IN ('low','medium','high')),
    FOREIGN KEY(node_id, workspace_id) REFERENCES nodes(node_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(file_node_id, workspace_id) REFERENCES files(node_id, workspace_id),
    FOREIGN KEY(parent_node_id, workspace_id) REFERENCES symbols(node_id, workspace_id),
    FOREIGN KEY(span_id, workspace_id, graph_generation) REFERENCES source_spans(span_id, workspace_id, graph_generation),
    UNIQUE(node_id, workspace_id),
    UNIQUE(workspace_id, file_node_id, qualified_name, span_id)
) STRICT;

CREATE TABLE code_references (
    reference_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    source_node_id INTEGER NOT NULL,
    reference_kind TEXT NOT NULL,
    span_id INTEGER NOT NULL,
    resolution_state TEXT NOT NULL CHECK(resolution_state IN ('resolved','multiple_candidates','unresolved','external','dynamic')),
    resolved_target_node_id INTEGER,
    build_context_id TEXT,
    resolution_method TEXT,
    confidence_level TEXT NOT NULL CHECK(confidence_level IN ('low','medium','high')),
    graph_generation INTEGER NOT NULL,
    FOREIGN KEY(source_node_id, workspace_id) REFERENCES nodes(node_id, workspace_id),
    FOREIGN KEY(resolved_target_node_id, workspace_id) REFERENCES nodes(node_id, workspace_id),
    FOREIGN KEY(build_context_id, workspace_id) REFERENCES build_contexts(build_context_id, workspace_id),
    FOREIGN KEY(span_id, workspace_id, graph_generation) REFERENCES source_spans(span_id, workspace_id, graph_generation),
    UNIQUE(reference_id, workspace_id),
    CHECK((resolution_state = 'resolved' AND resolved_target_node_id IS NOT NULL AND resolution_method IN ('lexical_scope_binding','import_binding','type_checker_binding','framework_adapter_binding','configuration_binding','selector_binding','external_manifest_binding')) OR
          (resolution_state <> 'resolved' AND resolved_target_node_id IS NULL))
) STRICT;

CREATE TABLE relation_candidates (
    reference_id INTEGER NOT NULL,
    candidate_node_id INTEGER NOT NULL,
    workspace_id TEXT NOT NULL,
    rank INTEGER NOT NULL CHECK(rank >= 1),
    rationale TEXT NOT NULL,
    PRIMARY KEY(reference_id, candidate_node_id),
    FOREIGN KEY(reference_id, workspace_id) REFERENCES code_references(reference_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(candidate_node_id, workspace_id) REFERENCES nodes(node_id, workspace_id)
) STRICT;

CREATE TABLE relations (
    relation_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    source_node_id INTEGER NOT NULL,
    target_node_id INTEGER NOT NULL,
    relation_type TEXT NOT NULL,
    build_context_id TEXT,
    resolution_method TEXT NOT NULL,
    confidence_level TEXT NOT NULL CHECK(confidence_level IN ('low','medium','high')),
    validated_generation_id INTEGER NOT NULL,
    FOREIGN KEY(source_node_id, workspace_id) REFERENCES nodes(node_id, workspace_id),
    FOREIGN KEY(target_node_id, workspace_id) REFERENCES nodes(node_id, workspace_id),
    FOREIGN KEY(build_context_id, workspace_id) REFERENCES build_contexts(build_context_id, workspace_id),
    FOREIGN KEY(validated_generation_id, workspace_id) REFERENCES graph_generations(graph_generation, workspace_id),
    CHECK(resolution_method IN ('lexical_scope_binding','import_binding','type_checker_binding','framework_adapter_binding','configuration_binding','selector_binding','external_manifest_binding')),
    UNIQUE(workspace_id, source_node_id, target_node_id, relation_type, build_context_id),
    UNIQUE(relation_id, workspace_id)
) STRICT;

CREATE TABLE relation_occurrences (
    relation_id INTEGER NOT NULL,
    span_id INTEGER NOT NULL,
    workspace_id TEXT NOT NULL,
    graph_generation INTEGER NOT NULL,
    PRIMARY KEY(relation_id, span_id),
    FOREIGN KEY(relation_id, workspace_id) REFERENCES relations(relation_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(span_id, workspace_id, graph_generation) REFERENCES source_spans(span_id, workspace_id, graph_generation)
) STRICT;

CREATE TABLE facts (
    fact_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    subject_node_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    claim_kind TEXT NOT NULL CHECK(claim_kind IN ('static_behavior','test_exercised_behavior','explicit_obligation','unsupported_inference','unknown')),
    observed_state TEXT NOT NULL,
    confidence_level TEXT NOT NULL CHECK(confidence_level IN ('low','medium','high')),
    criticality TEXT NOT NULL CHECK(criticality IN ('none','low','medium','high')),
    evidence_refs_json TEXT NOT NULL CHECK(json_valid(evidence_refs_json)),
    graph_generation INTEGER NOT NULL,
    FOREIGN KEY(subject_node_id, workspace_id) REFERENCES nodes(node_id, workspace_id),
    FOREIGN KEY(graph_generation, workspace_id) REFERENCES graph_generations(graph_generation, workspace_id)
) STRICT;

CREATE TABLE diagnostics (
    diagnostic_id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    graph_generation INTEGER,
    severity TEXT NOT NULL CHECK(severity IN ('info','warning','error','critical')),
    diagnostic_code TEXT NOT NULL,
    message_sanitized TEXT NOT NULL,
    subject_ref TEXT,
    span_id INTEGER,
    FOREIGN KEY(graph_generation, workspace_id) REFERENCES graph_generations(graph_generation, workspace_id),
    FOREIGN KEY(span_id, workspace_id) REFERENCES source_spans(span_id, workspace_id)
) STRICT;

CREATE INDEX idx_generations_workspace_state ON graph_generations(workspace_id, generation_state, graph_generation);
CREATE INDEX idx_nodes_workspace_kind ON nodes(workspace_id, kind, lifecycle_state);
CREATE INDEX idx_symbols_workspace_name ON symbols(workspace_id, qualified_name);
CREATE INDEX idx_symbols_file_span ON symbols(workspace_id, file_node_id, span_id);
CREATE INDEX idx_references_source_generation ON code_references(workspace_id, source_node_id, graph_generation);
CREATE INDEX idx_references_target_generation ON code_references(workspace_id, resolved_target_node_id, graph_generation);
CREATE INDEX idx_relations_source_context ON relations(workspace_id, source_node_id, build_context_id);
CREATE INDEX idx_relations_target_context ON relations(workspace_id, target_node_id, build_context_id);
CREATE INDEX idx_spans_file_generation ON source_spans(workspace_id, file_node_id, graph_generation, start_offset);
CREATE INDEX idx_facts_subject_generation ON facts(workspace_id, subject_node_id, graph_generation, claim_kind);

CREATE TRIGGER set_active_generation_after_publish
AFTER UPDATE OF generation_state ON graph_generations
WHEN NEW.generation_state IN ('committed','partial') AND OLD.generation_state = 'building'
BEGIN
    UPDATE workspaces SET active_generation_id = NEW.graph_generation
    WHERE workspace_id = NEW.workspace_id;
END;
