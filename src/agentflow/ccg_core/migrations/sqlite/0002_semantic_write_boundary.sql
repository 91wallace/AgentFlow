-- Semantic guards that are local to a row plus publication authorization.
DROP TRIGGER set_active_generation_after_publish;

ALTER TABLE code_references ADD COLUMN external_target_node_id INTEGER REFERENCES nodes(node_id);
ALTER TABLE code_references ADD COLUMN manifest_evidence_span_id INTEGER REFERENCES source_spans(span_id);

CREATE TRIGGER facts_semantic_guard_insert
BEFORE INSERT ON facts
WHEN NEW.observed_state NOT IN ('identified','not_identified','unknown')
  OR json_type(NEW.evidence_refs_json)<>'array'
  OR (NEW.claim_kind IN ('static_behavior','test_exercised_behavior','explicit_obligation')
      AND json_array_length(NEW.evidence_refs_json)=0)
BEGIN SELECT RAISE(ABORT,'fact state or evidence list violates the universal contract'); END;

CREATE TRIGGER facts_semantic_guard_update
BEFORE UPDATE OF observed_state,evidence_refs_json,claim_kind ON facts
WHEN NEW.observed_state NOT IN ('identified','not_identified','unknown')
  OR json_type(NEW.evidence_refs_json)<>'array'
  OR (NEW.claim_kind IN ('static_behavior','test_exercised_behavior','explicit_obligation')
      AND json_array_length(NEW.evidence_refs_json)=0)
BEGIN SELECT RAISE(ABORT,'fact state or evidence list violates the universal contract'); END;

CREATE TRIGGER files_relative_path_insert
BEFORE INSERT ON files
WHEN NEW.relative_path LIKE '/%' OR NEW.relative_path GLOB '[A-Za-z]:*'
  OR NEW.relative_path GLOB '[A-Za-z]:\\*' OR NEW.relative_path='..'
  OR NEW.relative_path LIKE '../%' OR NEW.relative_path LIKE '%/../%'
  OR NEW.relative_path LIKE '%/..' OR instr(NEW.relative_path,char(92))>0
BEGIN SELECT RAISE(ABORT,'file path must be workspace-relative'); END;

CREATE TRIGGER files_relative_path_update
BEFORE UPDATE OF relative_path ON files
WHEN NEW.relative_path LIKE '/%' OR NEW.relative_path GLOB '[A-Za-z]:*'
  OR NEW.relative_path GLOB '[A-Za-z]:\\*' OR NEW.relative_path='..'
  OR NEW.relative_path LIKE '../%' OR NEW.relative_path LIKE '%/../%'
  OR NEW.relative_path LIKE '%/..' OR instr(NEW.relative_path,char(92))>0
BEGIN SELECT RAISE(ABORT,'file path must be workspace-relative'); END;

CREATE TRIGGER source_span_bounds_insert
BEFORE INSERT ON source_spans
WHEN NEW.end_offset > (SELECT size_bytes FROM files WHERE node_id=NEW.file_node_id)
  OR NEW.content_hash <> (SELECT content_hash FROM files WHERE node_id=NEW.file_node_id)
BEGIN SELECT RAISE(ABORT,'source span exceeds or mismatches its file'); END;

CREATE TRIGGER source_span_bounds_update
BEFORE UPDATE OF file_node_id,start_offset,end_offset,content_hash ON source_spans
WHEN NEW.end_offset > (SELECT size_bytes FROM files WHERE node_id=NEW.file_node_id)
  OR NEW.content_hash <> (SELECT content_hash FROM files WHERE node_id=NEW.file_node_id)
BEGIN SELECT RAISE(ABORT,'source span exceeds or mismatches its file'); END;

CREATE TRIGGER generation_publish_guard
BEFORE UPDATE OF generation_state ON graph_generations
WHEN NEW.generation_state IN ('committed','partial')
 AND ccg_publish_authorized()<>1
BEGIN SELECT RAISE(ABORT,'generation publication requires generation_write'); END;

CREATE TRIGGER generation_insert_publish_guard
BEFORE INSERT ON graph_generations
WHEN NEW.generation_state IN ('committed','partial') AND ccg_publish_authorized()<>1
BEGIN SELECT RAISE(ABORT,'generation publication requires generation_write'); END;

CREATE TRIGGER generation_timestamp_insert_guard
BEFORE INSERT ON graph_generations
WHEN (NEW.generation_state IN ('committed','partial') AND NEW.published_at IS NULL)
  OR (NEW.generation_state IN ('building','invalid') AND NEW.published_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'generation state and published_at are inconsistent'); END;

CREATE TRIGGER generation_timestamp_update_guard
BEFORE UPDATE OF generation_state,published_at ON graph_generations
WHEN (NEW.generation_state IN ('committed','partial') AND NEW.published_at IS NULL)
  OR (NEW.generation_state IN ('building','invalid') AND NEW.published_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'generation state and published_at are inconsistent'); END;

CREATE TRIGGER external_reference_evidence_insert
BEFORE INSERT ON code_references
WHEN NEW.resolution_state='external'
BEGIN
  SELECT CASE WHEN NEW.reference_kind NOT IN ('external_import','external_package')
    OR NEW.resolution_method<>'external_manifest_binding'
    OR NEW.external_target_node_id IS NULL OR NEW.manifest_evidence_span_id IS NULL
    OR NEW.build_context_id IS NULL
    THEN RAISE(ABORT,'external reference requires external kind, target, effective manifest evidence, and build context') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM nodes n WHERE n.node_id=NEW.external_target_node_id
      AND n.workspace_id=NEW.workspace_id AND n.kind='external'
  ) THEN RAISE(ABORT,'external target must be an external node in the same workspace') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM source_spans s JOIN build_contexts b
      ON b.build_context_id=NEW.build_context_id AND b.workspace_id=NEW.workspace_id AND b.effective=1
    JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
    JOIN nodes n ON n.node_id=f.node_id AND n.workspace_id=f.workspace_id
    WHERE s.span_id=NEW.manifest_evidence_span_id AND s.workspace_id=NEW.workspace_id
      AND s.graph_generation=NEW.graph_generation
      AND EXISTS (SELECT 1 FROM json_each(b.config_files_json) c
        WHERE c.value IN (n.stable_key, f.relative_path, CAST(f.node_id AS TEXT)))
  ) THEN RAISE(ABORT,'external manifest evidence must be in the effective build context and generation') END;
END;

CREATE TRIGGER external_reference_evidence_update
BEFORE UPDATE OF reference_kind,resolution_state,resolution_method,external_target_node_id,manifest_evidence_span_id,build_context_id,graph_generation ON code_references
WHEN NEW.resolution_state='external'
BEGIN
  SELECT CASE WHEN NEW.reference_kind NOT IN ('external_import','external_package')
    OR NEW.resolution_method<>'external_manifest_binding'
    OR NEW.external_target_node_id IS NULL OR NEW.manifest_evidence_span_id IS NULL
    OR NEW.build_context_id IS NULL
    THEN RAISE(ABORT,'external reference requires external kind, target, effective manifest evidence, and build context') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM nodes n WHERE n.node_id=NEW.external_target_node_id
      AND n.workspace_id=NEW.workspace_id AND n.kind='external'
  ) THEN RAISE(ABORT,'external target must be an external node in the same workspace') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM source_spans s JOIN build_contexts b
      ON b.build_context_id=NEW.build_context_id AND b.workspace_id=NEW.workspace_id AND b.effective=1
    JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
    JOIN nodes n ON n.node_id=f.node_id AND n.workspace_id=f.workspace_id
    WHERE s.span_id=NEW.manifest_evidence_span_id AND s.workspace_id=NEW.workspace_id
      AND s.graph_generation=NEW.graph_generation
      AND EXISTS (SELECT 1 FROM json_each(b.config_files_json) c
        WHERE c.value IN (n.stable_key, f.relative_path, CAST(f.node_id AS TEXT)))
  ) THEN RAISE(ABORT,'external manifest evidence must be in the effective build context and generation') END;
END;

CREATE TRIGGER external_reference_no_orphan_fields_insert
BEFORE INSERT ON code_references
WHEN NEW.resolution_state<>'external'
 AND (NEW.external_target_node_id IS NOT NULL OR NEW.manifest_evidence_span_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'external proof fields require external manifest resolution'); END;

CREATE TRIGGER external_reference_no_orphan_fields_update
BEFORE UPDATE OF external_target_node_id,manifest_evidence_span_id,resolution_state,resolution_method ON code_references
WHEN NEW.resolution_state<>'external'
 AND (NEW.external_target_node_id IS NOT NULL OR NEW.manifest_evidence_span_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'external proof fields require external manifest resolution'); END;

CREATE TRIGGER build_context_external_evidence_guard
BEFORE UPDATE OF effective,config_files_json ON build_contexts
WHEN EXISTS (SELECT 1 FROM code_references r
  WHERE r.build_context_id=OLD.build_context_id AND r.workspace_id=OLD.workspace_id
    AND r.resolution_state='external')
 AND (NEW.effective<>1 OR NOT EXISTS (
   SELECT 1 FROM code_references r
   JOIN source_spans s ON s.span_id=r.manifest_evidence_span_id AND s.workspace_id=r.workspace_id
   JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
   JOIN nodes n ON n.node_id=f.node_id AND n.workspace_id=f.workspace_id
   WHERE r.build_context_id=OLD.build_context_id AND r.workspace_id=OLD.workspace_id
     AND r.resolution_state='external'
     AND EXISTS (SELECT 1 FROM json_each(NEW.config_files_json) c
       WHERE c.value IN (n.stable_key,f.relative_path,CAST(f.node_id AS TEXT)))
 ))
BEGIN SELECT RAISE(ABORT,'cannot invalidate manifest context used by external references'); END;

CREATE TRIGGER active_generation_guard
BEFORE UPDATE OF active_generation_id ON workspaces
WHEN NEW.active_generation_id IS NOT NULL AND ccg_publish_authorized()<>1
BEGIN SELECT RAISE(ABORT,'active generation changes require generation_write'); END;

CREATE TRIGGER set_active_generation_after_publish
AFTER UPDATE OF generation_state ON graph_generations
WHEN NEW.generation_state IN ('committed','partial') AND OLD.generation_state='building'
BEGIN
  UPDATE workspaces SET active_generation_id=NEW.graph_generation
  WHERE workspace_id=NEW.workspace_id;
END;
