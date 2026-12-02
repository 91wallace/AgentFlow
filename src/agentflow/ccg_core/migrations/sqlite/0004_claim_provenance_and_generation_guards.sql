-- M0 remediation R7: preserve typed evidence and close generation identity gaps.
ALTER TABLE code_references ADD COLUMN contract_ref TEXT NOT NULL DEFAULT '';
ALTER TABLE code_references ADD COLUMN evidence_refs_json TEXT NOT NULL DEFAULT '[]'
  CHECK(json_valid(evidence_refs_json) AND json_type(evidence_refs_json)='array');
ALTER TABLE relations ADD COLUMN contract_ref TEXT NOT NULL DEFAULT '';
ALTER TABLE relations ADD COLUMN evidence_refs_json TEXT NOT NULL DEFAULT '[]'
  CHECK(json_valid(evidence_refs_json) AND json_type(evidence_refs_json)='array');
ALTER TABLE relation_candidates ADD COLUMN evidence_refs_json TEXT NOT NULL DEFAULT '[]'
  CHECK(json_valid(evidence_refs_json) AND json_type(evidence_refs_json)='array');
ALTER TABLE facts ADD COLUMN contract_ref TEXT NOT NULL DEFAULT '';

CREATE TABLE evidence_records (
    evidence_ref TEXT PRIMARY KEY CHECK(length(evidence_ref) BETWEEN 1 AND 500),
    workspace_id TEXT NOT NULL,
    graph_generation INTEGER NOT NULL,
    evidence_kind TEXT NOT NULL CHECK(evidence_kind IN ('code','test','documentation','diagnostic')),
    source_ref TEXT NOT NULL CHECK(length(source_ref) BETWEEN 1 AND 500),
    source_node_id INTEGER,
    source_diagnostic_id INTEGER,
    claim_ref TEXT NOT NULL CHECK(length(claim_ref) BETWEEN 1 AND 500),
    claim_type TEXT NOT NULL CHECK(claim_type IN ('reference','relation','fact')),
    claim_id INTEGER NOT NULL,
    supports_node_id INTEGER,
    supports_ref TEXT CHECK(supports_ref IS NULL OR length(supports_ref) BETWEEN 1 AND 500),
    span_id INTEGER,
    freshness TEXT NOT NULL CHECK(freshness IN ('verified_current','likely_current','stale_or_unknown')),
    limitations_json TEXT NOT NULL DEFAULT '[]'
      CHECK(json_valid(limitations_json) AND json_type(limitations_json)='array'),
    CHECK((source_node_id IS NOT NULL AND source_diagnostic_id IS NULL)
       OR (source_node_id IS NULL AND source_diagnostic_id IS NOT NULL)),
    CHECK((supports_node_id IS NULL AND supports_ref IS NULL)
       OR (supports_node_id IS NOT NULL AND supports_ref IS NOT NULL)),
    CHECK((evidence_kind='diagnostic' AND source_node_id IS NULL
             AND source_diagnostic_id IS NOT NULL AND span_id IS NULL)
       OR (evidence_kind<>'diagnostic' AND source_node_id IS NOT NULL
             AND source_diagnostic_id IS NULL AND span_id IS NOT NULL)),
    FOREIGN KEY(graph_generation,workspace_id)
      REFERENCES graph_generations(graph_generation,workspace_id) ON DELETE CASCADE,
    FOREIGN KEY(source_node_id,workspace_id)
      REFERENCES nodes(node_id,workspace_id),
    FOREIGN KEY(supports_node_id,workspace_id)
      REFERENCES nodes(node_id,workspace_id),
    FOREIGN KEY(span_id,workspace_id,graph_generation)
      REFERENCES source_spans(span_id,workspace_id,graph_generation),
    FOREIGN KEY(source_diagnostic_id)
      REFERENCES diagnostics(diagnostic_id),
    UNIQUE(evidence_ref,workspace_id,graph_generation)
) STRICT;

CREATE INDEX idx_evidence_claim ON evidence_records(workspace_id,claim_type,claim_id,graph_generation);
CREATE INDEX idx_evidence_source ON evidence_records(workspace_id,source_node_id,graph_generation);

DROP TRIGGER fact_evidence_span_insert;
DROP TRIGGER fact_evidence_span_update;
CREATE TRIGGER fact_evidence_refs_shape_insert
BEFORE INSERT ON facts
WHEN json_type(NEW.evidence_refs_json)<>'array'
  OR EXISTS (SELECT 1 FROM json_each(NEW.evidence_refs_json) e
    WHERE e.type<>'text' OR length(e.value)=0)
BEGIN SELECT RAISE(ABORT,'fact evidence must be an array of evidence_ref strings'); END;

CREATE TRIGGER fact_evidence_refs_shape_update
BEFORE UPDATE OF evidence_refs_json ON facts
WHEN json_type(NEW.evidence_refs_json)<>'array'
  OR EXISTS (SELECT 1 FROM json_each(NEW.evidence_refs_json) e
    WHERE e.type<>'text' OR length(e.value)=0)
BEGIN SELECT RAISE(ABORT,'fact evidence must be an array of evidence_ref strings'); END;

CREATE TRIGGER source_span_region_insert
BEFORE INSERT ON source_spans
WHEN NEW.region_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM code_regions r
  WHERE r.region_id=NEW.region_id AND r.workspace_id=NEW.workspace_id
    AND r.file_node_id=NEW.file_node_id AND r.graph_generation=NEW.graph_generation
    AND NEW.start_offset>=r.start_offset AND NEW.end_offset<=r.end_offset
)
BEGIN SELECT RAISE(ABORT,'source span region must match file, workspace, generation, and contain the span'); END;

CREATE TRIGGER source_span_region_update
BEFORE UPDATE OF file_node_id,region_id,start_offset,end_offset,workspace_id,graph_generation ON source_spans
WHEN NEW.region_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM code_regions r
  WHERE r.region_id=NEW.region_id AND r.workspace_id=NEW.workspace_id
    AND r.file_node_id=NEW.file_node_id AND r.graph_generation=NEW.graph_generation
    AND NEW.start_offset>=r.start_offset AND NEW.end_offset<=r.end_offset
)
BEGIN SELECT RAISE(ABORT,'source span region must match file, workspace, generation, and contain the span'); END;

CREATE TRIGGER evidence_record_guard_insert
BEFORE INSERT ON evidence_records
BEGIN
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM graph_generations g WHERE g.graph_generation=NEW.graph_generation
      AND g.workspace_id=NEW.workspace_id
  ) THEN RAISE(ABORT,'evidence generation/workspace is missing') END;
  SELECT CASE WHEN NEW.source_node_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM nodes n
      LEFT JOIN symbols sy ON sy.node_id=n.node_id AND sy.workspace_id=n.workspace_id
      LEFT JOIN files fi ON fi.node_id=n.node_id AND fi.workspace_id=n.workspace_id
      LEFT JOIN source_spans sp ON sp.span_id=NEW.span_id AND sp.workspace_id=NEW.workspace_id
        AND sp.graph_generation=NEW.graph_generation
    WHERE n.node_id=NEW.source_node_id AND n.workspace_id=NEW.workspace_id
      AND n.kind IN ('file','symbol')
      AND NEW.source_ref IN (n.stable_key,COALESCE(fi.relative_path,''),CAST(n.node_id AS TEXT))
      AND (sy.node_id IS NULL OR sy.graph_generation=NEW.graph_generation)
      AND (NEW.span_id IS NULL OR COALESCE(sy.file_node_id,fi.node_id)=sp.file_node_id)
  ) THEN RAISE(ABORT,'evidence source identity, generation, and span do not correspond') END;
  SELECT CASE WHEN NEW.source_diagnostic_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM diagnostics d WHERE d.diagnostic_id=NEW.source_diagnostic_id
      AND d.workspace_id=NEW.workspace_id AND d.graph_generation=NEW.graph_generation
      AND NEW.source_ref IN (d.diagnostic_code,CAST(d.diagnostic_id AS TEXT))
      AND (NEW.span_id IS NULL OR d.span_id=NEW.span_id)
  ) THEN RAISE(ABORT,'diagnostic evidence source does not correspond') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM code_references r WHERE NEW.claim_type='reference'
      AND r.reference_id=NEW.claim_id AND r.workspace_id=NEW.workspace_id
      AND r.graph_generation=NEW.graph_generation AND r.contract_ref=NEW.claim_ref
    UNION ALL
    SELECT 1 FROM relations r WHERE NEW.claim_type='relation'
      AND r.relation_id=NEW.claim_id AND r.workspace_id=NEW.workspace_id
      AND r.validated_generation_id=NEW.graph_generation AND r.contract_ref=NEW.claim_ref
    UNION ALL
    SELECT 1 FROM facts f WHERE NEW.claim_type='fact'
      AND f.fact_id=NEW.claim_id AND f.workspace_id=NEW.workspace_id
      AND f.graph_generation=NEW.graph_generation AND f.contract_ref=NEW.claim_ref
  ) THEN RAISE(ABORT,'evidence claim identity, workspace, or generation does not correspond') END;
  SELECT CASE WHEN NEW.claim_type='fact' AND NOT EXISTS (
    SELECT 1 FROM facts f WHERE f.fact_id=NEW.claim_id AND (
      (f.claim_kind='static_behavior' AND NEW.evidence_kind='code') OR
      (f.claim_kind='test_exercised_behavior' AND NEW.evidence_kind='test') OR
      (f.claim_kind='explicit_obligation' AND NEW.evidence_kind='documentation') OR
      (f.claim_kind='unknown' AND NEW.evidence_kind='diagnostic') OR
      f.claim_kind='unsupported_inference'
    )
  ) THEN RAISE(ABORT,'evidence kind is incompatible with fact claim_kind') END;
  SELECT CASE WHEN NEW.claim_type='fact' AND EXISTS (
    SELECT 1 FROM facts f
      LEFT JOIN symbols subject_symbol ON subject_symbol.node_id=f.subject_node_id AND subject_symbol.workspace_id=f.workspace_id
      LEFT JOIN files subject_file ON subject_file.node_id=f.subject_node_id AND subject_file.workspace_id=f.workspace_id
      JOIN source_spans sp ON sp.span_id=NEW.span_id AND sp.workspace_id=NEW.workspace_id
        AND sp.graph_generation=NEW.graph_generation
    WHERE f.fact_id=NEW.claim_id
      AND COALESCE(subject_symbol.file_node_id,subject_file.node_id,sp.file_node_id)<>sp.file_node_id
  ) THEN RAISE(ABORT,'fact evidence span is disconnected from the fact subject') END;
END;

CREATE TRIGGER evidence_record_guard_update
BEFORE UPDATE ON evidence_records
BEGIN
  SELECT RAISE(ABORT,'evidence records are immutable; replace them within a new graph generation');
END;
