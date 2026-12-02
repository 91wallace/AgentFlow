-- M0 semantic provenance closure and cross-generation guards.
ALTER TABLE build_contexts ADD COLUMN external_bindings_json TEXT NOT NULL DEFAULT '[]'
  CHECK(json_valid(external_bindings_json) AND json_type(external_bindings_json)='array');
ALTER TABLE code_references ADD COLUMN manifest_binding_target_node_id INTEGER REFERENCES nodes(node_id);

CREATE TRIGGER build_context_bindings_guard
BEFORE UPDATE OF external_bindings_json ON build_contexts
WHEN EXISTS (SELECT 1 FROM code_references r
  WHERE r.build_context_id=OLD.build_context_id AND r.workspace_id=OLD.workspace_id
    AND r.resolution_state='external')
 AND EXISTS (SELECT 1 FROM code_references r
  WHERE r.build_context_id=OLD.build_context_id AND r.workspace_id=OLD.workspace_id
    AND r.resolution_state='external'
    AND NOT EXISTS (SELECT 1 FROM json_each(NEW.external_bindings_json) x
      WHERE json_type(x.value,'$.target_node_id')='integer'
        AND json_extract(x.value,'$.target_node_id')=r.manifest_binding_target_node_id
        AND json_type(x.value,'$.span_id')='integer'
        AND json_extract(x.value,'$.span_id')=r.manifest_evidence_span_id))
BEGIN SELECT RAISE(ABORT,'cannot remove an external target/span binding used by a reference'); END;

CREATE TRIGGER relation_occurrence_generation_insert
BEFORE INSERT ON relation_occurrences
WHEN NOT EXISTS (
  SELECT 1 FROM relations r
  WHERE r.relation_id=NEW.relation_id AND r.workspace_id=NEW.workspace_id
    AND r.validated_generation_id=NEW.graph_generation
    AND EXISTS (SELECT 1 FROM source_spans s WHERE s.span_id=NEW.span_id
      AND s.workspace_id=NEW.workspace_id AND s.graph_generation=NEW.graph_generation
      AND (EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.source_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
        OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.source_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)
        OR EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.target_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
        OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.target_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)))
)
BEGIN SELECT RAISE(ABORT,'relation occurrence must match relation workspace and validated generation'); END;

CREATE TRIGGER relation_occurrence_generation_update
BEFORE UPDATE OF relation_id,workspace_id,graph_generation ON relation_occurrences
WHEN NOT EXISTS (
  SELECT 1 FROM relations r
  WHERE r.relation_id=NEW.relation_id AND r.workspace_id=NEW.workspace_id
    AND r.validated_generation_id=NEW.graph_generation
    AND EXISTS (SELECT 1 FROM source_spans s WHERE s.span_id=NEW.span_id
      AND s.workspace_id=NEW.workspace_id AND s.graph_generation=NEW.graph_generation
      AND (EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.source_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
        OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.source_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)
        OR EXISTS (SELECT 1 FROM files f WHERE f.node_id=r.target_node_id AND f.workspace_id=r.workspace_id AND f.node_id=s.file_node_id)
        OR EXISTS (SELECT 1 FROM symbols sy WHERE sy.node_id=r.target_node_id AND sy.workspace_id=r.workspace_id AND sy.file_node_id=s.file_node_id)))
)
BEGIN SELECT RAISE(ABORT,'relation occurrence must match relation workspace and validated generation'); END;

CREATE TRIGGER fact_evidence_span_insert
BEFORE INSERT ON facts
WHEN json_type(NEW.evidence_refs_json)<>'array'
  OR EXISTS (
    SELECT 1 FROM json_each(NEW.evidence_refs_json) e
    LEFT JOIN source_spans s ON e.type='integer' AND s.span_id=e.value
      AND s.workspace_id=NEW.workspace_id AND s.graph_generation=NEW.graph_generation
    LEFT JOIN symbols sym ON sym.node_id=NEW.subject_node_id AND sym.workspace_id=NEW.workspace_id
    LEFT JOIN files fil ON fil.node_id=NEW.subject_node_id AND fil.workspace_id=NEW.workspace_id
    WHERE e.type<>'integer' OR s.span_id IS NULL
      OR COALESCE(sym.file_node_id,fil.node_id,s.file_node_id)<>s.file_node_id
  )
BEGIN SELECT RAISE(ABORT,'fact evidence must reference same-workspace, same-generation subject spans'); END;

CREATE TRIGGER fact_evidence_span_update
BEFORE UPDATE OF evidence_refs_json,workspace_id,graph_generation,subject_node_id ON facts
WHEN json_type(NEW.evidence_refs_json)<>'array'
  OR EXISTS (
    SELECT 1 FROM json_each(NEW.evidence_refs_json) e
    LEFT JOIN source_spans s ON e.type='integer' AND s.span_id=e.value
      AND s.workspace_id=NEW.workspace_id AND s.graph_generation=NEW.graph_generation
    LEFT JOIN symbols sym ON sym.node_id=NEW.subject_node_id AND sym.workspace_id=NEW.workspace_id
    LEFT JOIN files fil ON fil.node_id=NEW.subject_node_id AND fil.workspace_id=NEW.workspace_id
    WHERE e.type<>'integer' OR s.span_id IS NULL
      OR COALESCE(sym.file_node_id,fil.node_id,s.file_node_id)<>s.file_node_id
  )
BEGIN SELECT RAISE(ABORT,'fact evidence must reference same-workspace, same-generation subject spans'); END;

CREATE TRIGGER external_binding_target_insert
BEFORE INSERT ON code_references
WHEN NEW.resolution_state='external'
BEGIN
  SELECT CASE WHEN NEW.manifest_binding_target_node_id IS NULL
    OR NEW.manifest_binding_target_node_id<>NEW.external_target_node_id
    THEN RAISE(ABORT,'external manifest must explicitly bind evidence to its target') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM build_contexts b
    JOIN source_spans s ON s.span_id=NEW.manifest_evidence_span_id
      AND s.workspace_id=NEW.workspace_id AND s.graph_generation=NEW.graph_generation
    JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
    JOIN nodes fn ON fn.node_id=f.node_id AND fn.workspace_id=f.workspace_id
    WHERE b.build_context_id=NEW.build_context_id AND b.workspace_id=NEW.workspace_id
      AND b.effective=1
      AND EXISTS (SELECT 1 FROM json_each(b.config_files_json) c
        WHERE c.value IN (fn.stable_key,f.relative_path,CAST(f.node_id AS TEXT)))
      AND EXISTS (SELECT 1 FROM json_each(b.external_bindings_json) x
        WHERE json_type(x.value,'$.target_node_id')='integer'
          AND json_extract(x.value,'$.target_node_id')=NEW.manifest_binding_target_node_id
          AND json_type(x.value,'$.span_id')='integer'
          AND json_extract(x.value,'$.span_id')=NEW.manifest_evidence_span_id)
  ) THEN RAISE(ABORT,'external target/span binding is not declared by the effective build context') END;
END;

CREATE TRIGGER external_binding_target_update
BEFORE UPDATE OF resolution_state,build_context_id,external_target_node_id,manifest_evidence_span_id,manifest_binding_target_node_id,graph_generation ON code_references
WHEN NEW.resolution_state='external'
BEGIN
  SELECT CASE WHEN NEW.manifest_binding_target_node_id IS NULL
    OR NEW.manifest_binding_target_node_id<>NEW.external_target_node_id
    THEN RAISE(ABORT,'external manifest must explicitly bind evidence to its target') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM build_contexts b
    JOIN source_spans s ON s.span_id=NEW.manifest_evidence_span_id
      AND s.workspace_id=NEW.workspace_id AND s.graph_generation=NEW.graph_generation
    JOIN files f ON f.node_id=s.file_node_id AND f.workspace_id=s.workspace_id
    JOIN nodes fn ON fn.node_id=f.node_id AND fn.workspace_id=f.workspace_id
    WHERE b.build_context_id=NEW.build_context_id AND b.workspace_id=NEW.workspace_id
      AND b.effective=1
      AND EXISTS (SELECT 1 FROM json_each(b.config_files_json) c
        WHERE c.value IN (fn.stable_key,f.relative_path,CAST(f.node_id AS TEXT)))
      AND EXISTS (SELECT 1 FROM json_each(b.external_bindings_json) x
        WHERE json_type(x.value,'$.target_node_id')='integer'
          AND json_extract(x.value,'$.target_node_id')=NEW.manifest_binding_target_node_id
          AND json_type(x.value,'$.span_id')='integer'
          AND json_extract(x.value,'$.span_id')=NEW.manifest_evidence_span_id)
  ) THEN RAISE(ABORT,'external target/span binding is not declared by the effective build context') END;
END;
