"""Dependency-free validation for the supported CCG JSON Schema subset."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping, Sequence


CONTRACT_VERSION = "1.0"
SCHEMA_PATH = (
    Path(__file__).resolve().parent / "ccg.schema.json"
)

_SCHEMA_KEYWORDS = {
    "$defs",
    "$id",
    "$ref",
    "$schema",
    "additionalProperties",
    "const",
    "description",
    "enum",
    "items",
    "maxItems",
    "maxLength",
    "maximum",
    "minItems",
    "minLength",
    "minimum",
    "pattern",
    "properties",
    "required",
    "title",
    "type",
    "uniqueItems",
}
_TYPE_NAMES = {"array", "boolean", "integer", "null", "number", "object", "string"}
_RECOGNIZED_RESOLUTION_METHODS = {
    "lexical_scope_binding",
    "import_binding",
    "type_checker_binding",
    "framework_adapter_binding",
    "configuration_binding",
    "selector_binding",
    "external_manifest_binding",
}
_REFERENCE_METHODS = {
    "call": {"lexical_scope_binding", "type_checker_binding", "framework_adapter_binding"},
    "import": {"import_binding"},
    "import_alias": {"import_binding"},
    "reexport": {"import_binding"},
    "type_use": {"import_binding", "type_checker_binding"},
    "inheritance": {"type_checker_binding"},
    "implements": {"type_checker_binding"},
    "overrides": {"type_checker_binding"},
    "selector": {"selector_binding"},
    "configuration_reference": {"configuration_binding"},
    "route": {"framework_adapter_binding"},
    "external_import": set(),
    "external_package": set(),
}


class ContractError(ValueError):
    """Raised when a contract record violates its schema or semantic rules."""


def resolution_method_compatible(reference_kind: str, resolution_method: str | None) -> bool:
    """Return whether a method can confirm this reference kind in contract v1."""
    return resolution_method in _REFERENCE_METHODS.get(reference_kind, set())


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"Cannot load contract schema: {exc}") from exc
    if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ContractError("Unsupported JSON Schema dialect")
    if schema.get("$id") != "urn:code-context-graph:contract:1.0":
        raise ContractError("Unexpected contract schema identifier")
    definitions = schema.get("$defs")
    if not isinstance(definitions, dict) or not definitions:
        raise ContractError("Contract schema has no $defs")
    for name, definition in definitions.items():
        if not isinstance(definition, dict):
            raise ContractError(f"Schema definition {name!r} is not an object")
        _check_schema_keywords(definition, f"#/$defs/{name}")
    return schema


def _check_schema_keywords(schema: Any, path: str) -> None:
    if isinstance(schema, list):
        for index, item in enumerate(schema):
            _check_schema_keywords(item, f"{path}/{index}")
        return
    if not isinstance(schema, dict):
        raise ContractError(f"Schema at {path} must be an object")
    unknown = set(schema) - _SCHEMA_KEYWORDS
    if unknown:
        raise ContractError(f"Unsupported schema keywords at {path}: {sorted(unknown)}")
    type_name = schema.get("type")
    if type_name is not None:
        names = type_name if isinstance(type_name, list) else [type_name]
        if not names or any(name not in _TYPE_NAMES for name in names):
            raise ContractError(f"Unsupported schema type at {path}: {type_name!r}")
    for child_key in ("properties", "$defs"):
        child = schema.get(child_key, {})
        if isinstance(child, dict):
            for name, value in child.items():
                _check_schema_keywords(value, f"{path}/{child_key}/{name}")
    for child_key in ("items", "additionalProperties"):
        child = schema.get(child_key)
        if isinstance(child, dict):
            _check_schema_keywords(child, f"{path}/{child_key}")


def _matches_type(value: Any, type_name: str) -> bool:
    if type_name == "null":
        return value is None
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    return False


def _definition_for_ref(schema: Mapping[str, Any], ref: str) -> Mapping[str, Any]:
    prefix = "#/$defs/"
    if not ref.startswith(prefix) or "/" in ref[len(prefix) :]:
        raise ContractError(f"Only local $defs references are supported: {ref}")
    definition = schema["$defs"].get(ref[len(prefix) :])
    if not isinstance(definition, dict):
        raise ContractError(f"Unknown local schema reference: {ref}")
    return definition


def _validate(value: Any, rules: Mapping[str, Any], root: Mapping[str, Any], path: str) -> list[str]:
    if "$ref" in rules:
        return _validate(value, _definition_for_ref(root, rules["$ref"]), root, path)

    errors: list[str] = []
    expected = rules.get("type")
    if expected is not None:
        allowed = expected if isinstance(expected, list) else [expected]
        if not any(_matches_type(value, kind) for kind in allowed):
            return [f"{path}: expected {' or '.join(allowed)}"]

    if "const" in rules and value != rules["const"]:
        errors.append(f"{path}: expected constant {rules['const']!r}")
    if "enum" in rules and value not in rules["enum"]:
        errors.append(f"{path}: value {value!r} is not in the allowed set")

    if isinstance(value, str):
        if len(value) < rules.get("minLength", 0):
            errors.append(f"{path}: shorter than minLength")
        if len(value) > rules.get("maxLength", float("inf")):
            errors.append(f"{path}: longer than maxLength")
        pattern = rules.get("pattern")
        if pattern is not None and re.search(pattern, value) is None:
            errors.append(f"{path}: does not match required pattern")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < rules.get("minimum", float("-inf")):
            errors.append(f"{path}: below minimum")
        if value > rules.get("maximum", float("inf")):
            errors.append(f"{path}: above maximum")

    if isinstance(value, dict):
        properties = rules.get("properties", {})
        for key in rules.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required property {key!r}")
        for key, item in value.items():
            child_schema = properties.get(key)
            if child_schema is not None:
                errors.extend(_validate(item, child_schema, root, f"{path}.{key}"))
            elif rules.get("additionalProperties", True) is False:
                errors.append(f"{path}: unexpected property {key!r}")
            elif isinstance(rules.get("additionalProperties"), dict):
                errors.extend(
                    _validate(item, rules["additionalProperties"], root, f"{path}.{key}")
                )

    if isinstance(value, list):
        if len(value) < rules.get("minItems", 0):
            errors.append(f"{path}: fewer items than minItems")
        if len(value) > rules.get("maxItems", float("inf")):
            errors.append(f"{path}: more items than maxItems")
        if rules.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in value}) != len(value):
            errors.append(f"{path}: items are not unique")
        item_schema = rules.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                errors.extend(_validate(item, item_schema, root, f"{path}[{index}]"))

    return errors


def _semantic_errors(record_type: str, record: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if record_type in {"CodeRegion", "SourceSpan"}:
        if record.get("end_offset", -1) < record.get("start_offset", 0):
            errors.append("end_offset must be greater than or equal to start_offset")
    if record_type == "SourceSpan":
        if record.get("end_line", -1) < record.get("start_line", 1):
            errors.append("end_line must be greater than or equal to start_line")
    if record_type == "ReferenceRecord":
        state = record.get("resolution_state")
        target = record.get("resolved_target_ref")
        method = record.get("resolution_method")
        evidence = record.get("evidence_refs", [])
        candidates = record.get("candidates", [])
        if state == "resolved":
            if not target or not method or not evidence:
                errors.append("resolved references require target, method, and verifiable evidence")
            if method not in _RECOGNIZED_RESOLUTION_METHODS:
                errors.append("resolved references require a recognized resolution method")
            if not resolution_method_compatible(record.get("reference_kind"), method):
                errors.append("resolution method is not compatible with reference_kind")
            if method == "external_manifest_binding":
                errors.append("external manifest resolution must use the external state with explicit external proof")
            if candidates:
                errors.append("resolved references cannot retain unresolved candidate targets")
        elif target:
            errors.append("non-resolved references cannot set resolved_target_ref")
        if state == "external":
            if record.get("reference_kind") not in {"external_import", "external_package"}:
                errors.append("external state is only valid for external_import or external_package")
            if (not record.get("external_target_ref") or not record.get("build_context_id")
                    or method != "external_manifest_binding" or not evidence):
                errors.append("external references require an identified external target, build context, manifest method, and evidence")
            if candidates:
                errors.append("external references cannot also retain unresolved candidates")
        elif record.get("external_target_ref"):
            errors.append("external_target_ref is only valid for external state")
        if state == "multiple_candidates" and len(candidates) < 2:
            errors.append("multiple_candidates requires at least two candidates")
    if record_type == "RelationRecord":
        confirmed = record.get("relation_status") == "confirmed"
        resolved = record.get("resolution_state") == "resolved"
        if confirmed and not resolved:
            errors.append("confirmed relations require resolution_state=resolved")
        if resolved and not confirmed:
            errors.append("resolved relations must be classified as confirmed")
        if confirmed and (not record.get("resolution_method") or not record.get("evidence_refs")):
            errors.append("confirmed relations require a method and verifiable evidence")
        if confirmed and record.get("resolution_method") not in _RECOGNIZED_RESOLUTION_METHODS:
            errors.append("confirmed relations require a recognized resolution method")
    if record_type == "FactRecord":
        claim = record.get("claim_kind")
        evidence = record.get("evidence_refs", [])
        if claim in {"static_behavior", "test_exercised_behavior", "explicit_obligation"} and not evidence:
            errors.append(f"{claim} requires linked evidence")
    if record_type == "GraphResponse":
        if record.get("has_more") and (record.get("complete") or not record.get("next_cursor")):
            errors.append("has_more requires an incomplete response and next_cursor")
        if record.get("status") == "truncated" and record.get("complete"):
            errors.append("truncated responses cannot be complete")
        if record.get("graph_generation") is None and record.get("freshness") != "stale_or_unknown":
            errors.append("responses without a graph generation must be stale_or_unknown")
        if record.get("status") == "stale" and record.get("freshness") == "verified_current":
            errors.append("stale responses cannot be verified_current")
    return errors


def validate_record(record_type: str, record: Mapping[str, Any]) -> None:
    """Validate one record against the v1 schema and its cross-field invariants."""
    schema = load_schema()
    definition = schema["$defs"].get(record_type)
    if definition is None:
        raise ContractError(f"Unknown contract record type: {record_type}")
    if not isinstance(record, dict):
        raise ContractError(f"{record_type}: record must be a JSON object")
    errors = _validate(record, definition, schema, record_type)
    errors.extend(_semantic_errors(record_type, record))
    if errors:
        raise ContractError("; ".join(errors))


def validate_bundle(records: Mapping[str, Sequence[Mapping[str, Any]]]) -> None:
    """Validate records and their identity, workspace, generation, and evidence links."""
    schema = load_schema()
    identifiers = {
        "ProjectRecord": "project_id",
        "WorkspaceRecord": "workspace_id",
        "BuildContextRecord": "build_context_id",
        "GraphGenerationRecord": "graph_generation",
        "NodeRecord": "node_ref",
        "FileRecord": "file_ref",
        "CodeRegion": "region_ref",
        "SourceSpan": "span_ref",
        "SymbolRecord": "symbol_ref",
        "ReferenceRecord": "reference_ref",
        "RelationRecord": "relation_id",
        "EvidenceRecord": "evidence_ref",
        "FactRecord": "fact_ref",
        "DiagnosticRecord": "diagnostic_ref",
    }
    indexed: dict[str, dict[Any, Mapping[str, Any]]] = {}
    by_identity: dict[tuple[str, str, Any], Mapping[str, Any]] = {}
    errors: list[str] = []
    for record_type, items in records.items():
        if record_type not in schema["$defs"]:
            errors.append(f"Unknown bundle record type: {record_type}")
            continue
        id_field = identifiers.get(record_type)
        indexed[record_type] = {}
        for index, item in enumerate(items):
            try:
                validate_record(record_type, item)
            except ContractError as exc:
                errors.append(f"{record_type}[{index}]: {exc}")
                continue
            if id_field:
                identifier = item[id_field]
                if identifier in indexed[record_type]:
                    errors.append(f"{record_type}: duplicate {id_field} {identifier!r}")
                indexed[record_type][identifier] = item
            if record_type == "NodeRecord":
                identity = (record_type, item["workspace_id"], item["stable_key"])
                if identity in by_identity:
                    errors.append(
                        f"NodeRecord: duplicate stable_key {item['stable_key']!r} in workspace {item['workspace_id']!r}"
                    )
                by_identity[identity] = item

            if record_type == "FileRecord":
                path = item["relative_path"]
                posix = PurePosixPath(path)
                windows = PureWindowsPath(path)
                if posix.is_absolute() or windows.is_absolute() or windows.drive or "\\" in path or ".." in posix.parts or ".." in windows.parts:
                    errors.append(f"FileRecord: relative_path escapes or is absolute: {path!r}")

    projects = indexed.get("ProjectRecord", {})
    workspaces = indexed.get("WorkspaceRecord", {})
    generations = indexed.get("GraphGenerationRecord", {})
    spans = indexed.get("SourceSpan", {})
    evidence = indexed.get("EvidenceRecord", {})
    files = indexed.get("FileRecord", {})
    symbols = indexed.get("SymbolRecord", {})
    nodes = indexed.get("NodeRecord", {})
    claims = {
        **indexed.get("ReferenceRecord", {}),
        **indexed.get("RelationRecord", {}),
        **indexed.get("FactRecord", {}),
    }
    claim_ids = [
        identifier
        for record_type in ("ReferenceRecord", "RelationRecord", "FactRecord")
        for identifier in indexed.get(record_type, {})
    ]
    if len(claim_ids) != len(set(claim_ids)):
        errors.append("ReferenceRecord, RelationRecord, and FactRecord claim identifiers must be globally unambiguous")

    def entity_workspace(entity_ref: str) -> str | None:
        node = nodes.get(entity_ref)
        if node is not None:
            return node["workspace_id"]
        symbol = symbols.get(entity_ref)
        if symbol is not None:
            source_file = files.get(symbol["file_ref"])
            return source_file.get("workspace_id") if source_file is not None else None
        return None

    for workspace_id, workspace in workspaces.items():
        if workspace["project_id"] not in projects:
            errors.append(f"WorkspaceRecord {workspace_id!r}: project_id is not present in bundle")
        active_generation = workspace.get("active_generation_id")
        if active_generation is not None and active_generation not in generations:
            errors.append(f"WorkspaceRecord {workspace_id!r}: active generation is not present in bundle")
        elif active_generation is not None:
            generation = generations[active_generation]
            if generation["workspace_id"] != workspace_id:
                errors.append(f"WorkspaceRecord {workspace_id!r}: active generation belongs to another workspace")
            if generation["generation_state"] not in {"committed", "partial"}:
                errors.append(f"WorkspaceRecord {workspace_id!r}: active generation is not publishable")

    for record_type, items in indexed.items():
        for identifier, record in items.items():
            workspace_id = record.get("workspace_id")
            if workspace_id is not None and workspace_id not in workspaces:
                errors.append(f"{record_type} {identifier!r}: workspace_id is not present in bundle")
            generation_id = record.get("graph_generation", record.get("validated_generation_id"))
            if generation_id is not None and generation_id not in generations:
                errors.append(f"{record_type} {identifier!r}: graph generation is not present in bundle")
            elif generation_id is not None and workspace_id is not None:
                if generations[generation_id]["workspace_id"] != workspace_id:
                    errors.append(f"{record_type} {identifier!r}: graph generation belongs to another workspace")
            if record_type == "GraphGenerationRecord" and record["workspace_id"] not in workspaces:
                errors.append(f"GraphGenerationRecord {identifier!r}: workspace_id is not present in bundle")
            if record_type == "GraphGenerationRecord":
                state = record["generation_state"]
                if state in {"committed", "partial"} and not record.get("published_at"):
                    errors.append(f"GraphGenerationRecord {identifier!r}: published state requires published_at")
                if state in {"building", "invalid"} and record.get("published_at") is not None:
                    errors.append(f"GraphGenerationRecord {identifier!r}: unpublished state cannot have published_at")
            if record_type == "BuildContextRecord":
                for file_ref in record.get("config_file_refs", []):
                    config_file = indexed.get("FileRecord", {}).get(file_ref)
                    if config_file is None:
                        errors.append(f"BuildContextRecord {identifier!r}: config file is not present in bundle")
                    elif config_file["workspace_id"] != record["workspace_id"]:
                        errors.append(f"BuildContextRecord {identifier!r}: config file belongs to another workspace")
                for binding in record.get("external_bindings", []):
                    target = indexed.get("NodeRecord", {}).get(binding["target_ref"])
                    span = spans.get(binding["span_ref"])
                    if target is None or target.get("node_kind") != "external" or target.get("workspace_id") != record["workspace_id"]:
                        errors.append(f"BuildContextRecord {identifier!r}: external binding target is missing, non-external, or outside workspace")
                    if span is None:
                        errors.append(f"BuildContextRecord {identifier!r}: external binding span is missing")
                    elif span.get("file_ref") not in record.get("config_file_refs", []):
                        errors.append(f"BuildContextRecord {identifier!r}: external binding span is not in a configured manifest file")
            if record_type == "FileRecord" and record.get("build_context_id") is not None:
                build = indexed.get("BuildContextRecord", {}).get(record["build_context_id"])
                if build is None:
                    errors.append(f"FileRecord {identifier!r}: build_context_id is not present in bundle")
                elif build["workspace_id"] != record["workspace_id"]:
                    errors.append(f"FileRecord {identifier!r}: build context belongs to another workspace")
            if record_type == "EvidenceRecord" and record.get("span_ref") is not None:
                span = spans.get(record["span_ref"])
                if span is None:
                    errors.append(f"EvidenceRecord {identifier!r}: span_ref is not present in bundle")
                elif span["graph_generation"] != record["graph_generation"]:
                    errors.append(f"EvidenceRecord {identifier!r}: span and evidence generations differ")
            if record_type == "EvidenceRecord":
                source_ref = record["source_ref"]
                source_type = record["evidence_kind"]
                source_record = None
                source_file_ref = None
                if source_type in {"code", "test", "documentation"}:
                    source_record = indexed.get("FileRecord", {}).get(source_ref)
                    if source_record is None:
                        source_record = indexed.get("SymbolRecord", {}).get(source_ref)
                        if source_record is not None:
                            source_file_ref = source_record["file_ref"]
                    elif source_record is not None:
                        source_file_ref = source_ref
                elif source_type == "diagnostic":
                    source_record = indexed.get("DiagnosticRecord", {}).get(source_ref)
                if source_record is None:
                    errors.append(f"EvidenceRecord {identifier!r}: source_ref does not identify an existing {source_type} source")
                elif record.get("span_ref") is not None:
                    span = spans.get(record["span_ref"])
                    if span is not None and source_file_ref is not None and span["file_ref"] != source_file_ref:
                        errors.append(f"EvidenceRecord {identifier!r}: span does not belong to source_ref")
                    if span is not None and source_type == "diagnostic" and source_record.get("span_ref") != record["span_ref"]:
                        errors.append(f"EvidenceRecord {identifier!r}: diagnostic span differs from source")
                if source_type != "diagnostic" and record.get("span_ref") is None:
                    errors.append(f"EvidenceRecord {identifier!r}: non-diagnostic evidence requires a verifiable span")
                evidence_generation = generations.get(record["graph_generation"])
                source_workspace = source_record.get("workspace_id") if source_record else None
                if source_file_ref is not None:
                    source_workspace = files.get(source_file_ref, {}).get("workspace_id")
                if source_type == "diagnostic" and source_record:
                    source_workspace = generations.get(source_record.get("graph_generation"), {}).get("workspace_id")
                if evidence_generation is None or source_workspace != evidence_generation.get("workspace_id"):
                    errors.append(f"EvidenceRecord {identifier!r}: source and evidence generation workspaces differ")
                source_generation = (source_record or {}).get("graph_generation")
                if source_generation is not None and source_generation != record["graph_generation"]:
                    errors.append(f"EvidenceRecord {identifier!r}: source and evidence generations differ")
                claim_ref = record.get("claim_ref")
                claim = claims.get(claim_ref)
                if claim is None:
                    errors.append(f"EvidenceRecord {identifier!r}: claim_ref is required in bundles and must identify a reference, relation, or fact")
                else:
                    claim_evidence = list(claim.get("evidence_refs", []))
                    claim_evidence.extend(
                        evidence_ref
                        for candidate in claim.get("candidates", [])
                        for evidence_ref in candidate.get("evidence_refs", [])
                    )
                    if identifier not in claim_evidence:
                        errors.append(f"EvidenceRecord {identifier!r}: claim does not reference this evidence")
                    claim_generation = claim.get("graph_generation", claim.get("validated_generation_id"))
                    if claim_generation != record["graph_generation"]:
                        errors.append(f"EvidenceRecord {identifier!r}: claim and evidence generations differ")
                    evidence_generation = generations.get(record["graph_generation"])
                    claim_workspace = claim.get("workspace_id")
                    if claim_workspace is None and claim.get("subject_ref"):
                        subject_ref = claim["subject_ref"]
                        subject = nodes.get(subject_ref) or symbols.get(subject_ref) or files.get(subject_ref)
                        if subject is not None:
                            claim_workspace = subject.get("workspace_id")
                            if claim_workspace is None and subject.get("file_ref"):
                                claim_workspace = files.get(subject["file_ref"], {}).get("workspace_id")
                    if evidence_generation is None or claim_workspace != evidence_generation.get("workspace_id"):
                        errors.append(f"EvidenceRecord {identifier!r}: claim and evidence workspaces differ")
            if record_type == "WorkspaceRecord" and record.get("active_generation_id") is not None:
                generation = generations.get(record["active_generation_id"])
                if generation and generation["workspace_id"] != record["workspace_id"]:
                    errors.append(f"WorkspaceRecord {identifier!r}: active generation belongs to another workspace")
            if record_type == "CodeRegion":
                source_file = indexed.get("FileRecord", {}).get(record["file_ref"])
                if source_file is None:
                    errors.append(f"CodeRegion {identifier!r}: file_ref is not present in bundle")
                elif record["end_offset"] > source_file["size_bytes"]:
                    errors.append(f"CodeRegion {identifier!r}: end_offset exceeds file size")
                if record.get("graph_generation") is not None:
                    generation = generations.get(record["graph_generation"])
                    if generation is None:
                        errors.append(f"CodeRegion {identifier!r}: graph_generation is not present in bundle")
                    elif source_file is not None and generation["workspace_id"] != source_file["workspace_id"]:
                        errors.append(f"CodeRegion {identifier!r}: generation belongs to another workspace")
            if record_type == "SourceSpan":
                source_file = indexed.get("FileRecord", {}).get(record["file_ref"])
                if source_file is None:
                    errors.append(f"SourceSpan {identifier!r}: file_ref is not present in bundle")
                else:
                    if record["end_offset"] > source_file["size_bytes"]:
                        errors.append(f"SourceSpan {identifier!r}: end_offset exceeds file size")
                    if record["content_sha256"] != source_file["content_sha256"]:
                        errors.append(f"SourceSpan {identifier!r}: content hash differs from file")
                    region_ref = record.get("region_ref")
                    if region_ref is not None:
                        region = indexed.get("CodeRegion", {}).get(region_ref)
                        if region is None:
                            errors.append(f"SourceSpan {identifier!r}: region_ref is not present in bundle")
                        else:
                            region_file = indexed.get("FileRecord", {}).get(region["file_ref"])
                            if region["file_ref"] != record["file_ref"]:
                                errors.append(f"SourceSpan {identifier!r}: region belongs to another file")
                            if region_file is None or region_file["workspace_id"] != source_file["workspace_id"]:
                                errors.append(f"SourceSpan {identifier!r}: region belongs to another workspace")
                            if region.get("graph_generation") is None:
                                errors.append(f"SourceSpan {identifier!r}: referenced region must declare graph_generation")
                            elif region["graph_generation"] != record["graph_generation"]:
                                errors.append(f"SourceSpan {identifier!r}: region belongs to another generation")
                            if record["start_offset"] < region["start_offset"] or record["end_offset"] > region["end_offset"]:
                                errors.append(f"SourceSpan {identifier!r}: span is outside its code region")

    for record_type, items in indexed.items():
        for identifier, record in items.items():
            if record_type == "SymbolRecord":
                file_record = indexed.get("FileRecord", {}).get(record["file_ref"])
                if file_record is None:
                    errors.append(f"SymbolRecord {identifier!r}: file_ref is not present in bundle")
                else:
                    span = spans.get(record["span_ref"])
                    if span is None:
                        errors.append(f"SymbolRecord {identifier!r}: span_ref is not present in bundle")
                    elif span["file_ref"] != file_record["file_ref"]:
                        errors.append(f"SymbolRecord {identifier!r}: span belongs to another file")
                    if span is not None and span["graph_generation"] != record["graph_generation"]:
                        errors.append(f"SymbolRecord {identifier!r}: span generation differs")
                    if file_record["workspace_id"] != generations.get(record["graph_generation"], {}).get("workspace_id"):
                        errors.append(f"SymbolRecord {identifier!r}: file and symbol generation workspaces differ")
                parent_ref = record.get("parent_ref")
                if parent_ref is not None:
                    parent = symbols.get(parent_ref)
                    if parent is None:
                        errors.append(f"SymbolRecord {identifier!r}: parent_ref is not present in bundle")
                    elif parent["graph_generation"] != record["graph_generation"] or files.get(parent["file_ref"], {}).get("workspace_id") != files.get(record["file_ref"], {}).get("workspace_id"):
                        errors.append(f"SymbolRecord {identifier!r}: parent identity belongs to another generation or workspace")
            elif record_type == "ReferenceRecord":
                source_symbol = symbols.get(record["source_symbol_ref"])
                if source_symbol is None:
                    errors.append(f"ReferenceRecord {identifier!r}: source symbol is not present in bundle")
                elif files.get(source_symbol["file_ref"], {}).get("workspace_id") != record["workspace_id"]:
                    errors.append(f"ReferenceRecord {identifier!r}: source symbol belongs to another workspace")
                elif source_symbol.get("graph_generation") != record["graph_generation"]:
                    errors.append(f"ReferenceRecord {identifier!r}: source symbol belongs to another generation")
                span = spans.get(record["span_ref"])
                if span is None:
                    errors.append(f"ReferenceRecord {identifier!r}: span_ref is not present in bundle")
                else:
                    if span["graph_generation"] != record["graph_generation"]:
                        errors.append(f"ReferenceRecord {identifier!r}: span generation differs")
                    if source_symbol is not None and span["file_ref"] != source_symbol["file_ref"]:
                        errors.append(f"ReferenceRecord {identifier!r}: span is outside source symbol file")
                    span_file = files.get(span["file_ref"])
                    if span_file is None or span_file["workspace_id"] != record["workspace_id"]:
                        errors.append(f"ReferenceRecord {identifier!r}: span belongs to another workspace")
                target_ref = record.get("resolved_target_ref")
                if record["resolution_state"] == "resolved":
                    if entity_workspace(target_ref) != record["workspace_id"]:
                        errors.append(f"ReferenceRecord {identifier!r}: resolved destination is missing or outside workspace")
                    target_symbol = symbols.get(target_ref)
                    target_node = nodes.get(target_ref)
                    if target_node is not None and target_node.get("node_kind") == "symbol" and target_symbol is None:
                        errors.append(f"ReferenceRecord {identifier!r}: symbolic destination instance is missing")
                    if target_symbol is not None and target_symbol.get("graph_generation") != record["graph_generation"]:
                        errors.append(f"ReferenceRecord {identifier!r}: resolved destination belongs to another generation")
                    if record.get("reference_kind") in {"external_import", "external_package"}:
                        external_target = nodes.get(target_ref)
                        if external_target is None or external_target.get("node_kind") != "external":
                            errors.append(f"ReferenceRecord {identifier!r}: external import must resolve to an external node")
                if record["resolution_state"] == "external":
                    external = nodes.get(record.get("external_target_ref"))
                    if external is None or external.get("node_kind") != "external" or external.get("workspace_id") != record["workspace_id"]:
                        errors.append(f"ReferenceRecord {identifier!r}: external_target_ref must identify an external node in this workspace")
                    build = indexed.get("BuildContextRecord", {}).get(record.get("build_context_id"))
                    manifests = []
                    for evidence_ref in record.get("evidence_refs", []):
                        item = evidence.get(evidence_ref)
                        if item is None:
                            continue
                        if (build is not None and item.get("evidence_kind") == "code"
                                and item.get("source_ref") in build.get("config_file_refs", [])
                                and item.get("claim_ref") == identifier
                                and item.get("supports_ref") == record.get("external_target_ref")
                                and any(binding.get("target_ref") == record.get("external_target_ref")
                                    and binding.get("span_ref") == item.get("span_ref")
                                    for binding in build.get("external_bindings", []))):
                            manifests.append(item)
                    if (build is None or not build.get("effective")
                            or record.get("build_context_id") is None or not manifests):
                        errors.append(f"ReferenceRecord {identifier!r}: external resolution requires a target-linked evidence span declared by the effective build context")
                if record.get("build_context_id") is not None:
                    build = indexed.get("BuildContextRecord", {}).get(record["build_context_id"])
                    if build is None or build["workspace_id"] != record["workspace_id"]:
                        errors.append(f"ReferenceRecord {identifier!r}: build context is missing or outside workspace")
                for candidate in record.get("candidates", []):
                    if entity_workspace(candidate["target_ref"]) != record["workspace_id"]:
                        errors.append(f"ReferenceRecord {identifier!r}: candidate destination is missing or outside workspace")
                    candidate_symbol = symbols.get(candidate["target_ref"])
                    candidate_node = nodes.get(candidate["target_ref"])
                    if candidate_node is not None and candidate_node.get("node_kind") == "symbol" and candidate_symbol is None:
                        errors.append(f"ReferenceRecord {identifier!r}: symbolic candidate instance is missing")
                    if candidate_symbol is not None and candidate_symbol.get("graph_generation") != record["graph_generation"]:
                        errors.append(f"ReferenceRecord {identifier!r}: candidate destination belongs to another generation")
            elif record_type == "RelationRecord":
                if entity_workspace(record["source_ref"]) != record["workspace_id"]:
                    errors.append(f"RelationRecord {identifier!r}: source_ref is missing or outside workspace")
                if entity_workspace(record["target_ref"]) != record["workspace_id"]:
                    errors.append(f"RelationRecord {identifier!r}: target_ref is missing or outside workspace")
                for endpoint in (record["source_ref"], record["target_ref"]):
                    endpoint_symbol = symbols.get(endpoint)
                    endpoint_node = nodes.get(endpoint)
                    if endpoint_node is not None and endpoint_node.get("node_kind") == "symbol" and endpoint_symbol is None:
                        errors.append(f"RelationRecord {identifier!r}: symbolic endpoint instance is missing")
                    if endpoint_symbol is not None and endpoint_symbol.get("graph_generation") != record["validated_generation_id"]:
                        errors.append(f"RelationRecord {identifier!r}: symbol endpoint belongs to another generation")
                if record.get("build_context_id") is not None:
                    build = indexed.get("BuildContextRecord", {}).get(record["build_context_id"])
                    if build is None or build["workspace_id"] != record["workspace_id"]:
                        errors.append(f"RelationRecord {identifier!r}: build context is missing or outside workspace")
            elif record_type == "FactRecord":
                subjects = {
                    **indexed.get("NodeRecord", {}),
                    **indexed.get("SymbolRecord", {}),
                    **indexed.get("FileRecord", {}),
                }
                if record["subject_ref"] not in subjects:
                    errors.append(f"FactRecord {identifier!r}: subject_ref is not present in bundle")
                else:
                    subject = subjects[record["subject_ref"]]
                    subject_workspace = subject.get("workspace_id")
                    if subject_workspace is None and subject.get("file_ref") is not None:
                        subject_workspace = files.get(subject["file_ref"], {}).get("workspace_id")
                    generation = generations.get(record["graph_generation"])
                    if generation is not None and subject_workspace != generation["workspace_id"]:
                        errors.append(f"FactRecord {identifier!r}: subject belongs to another workspace")
                    subject_symbol = symbols.get(record["subject_ref"])
                    subject_node = nodes.get(record["subject_ref"])
                    if subject_node is not None and subject_node.get("node_kind") == "symbol" and subject_symbol is None:
                        errors.append(f"FactRecord {identifier!r}: symbolic subject instance is missing")
                    if subject_symbol is not None and subject_symbol.get("graph_generation") != record["graph_generation"]:
                        errors.append(f"FactRecord {identifier!r}: subject belongs to another generation")
            elif record_type == "DiagnosticRecord":
                if record.get("file_ref") is not None and record["file_ref"] not in indexed.get("FileRecord", {}):
                    errors.append(f"DiagnosticRecord {identifier!r}: file_ref is not present in bundle")
                if record.get("span_ref") is not None and record["span_ref"] not in spans:
                    errors.append(f"DiagnosticRecord {identifier!r}: span_ref is not present in bundle")

            evidence_refs = list(record.get("evidence_refs", []))
            if record_type == "ReferenceRecord":
                evidence_refs.extend(
                    evidence_ref
                    for candidate in record.get("candidates", [])
                    for evidence_ref in candidate.get("evidence_refs", [])
                )
            for evidence_ref in evidence_refs:
                linked = evidence.get(evidence_ref)
                if linked is None:
                    errors.append(f"{record_type} {identifier!r}: evidence_ref {evidence_ref!r} is missing")
                    continue
                expected_generation = record.get("graph_generation", record.get("validated_generation_id"))
                if expected_generation is not None and linked["graph_generation"] != expected_generation:
                    errors.append(f"{record_type} {identifier!r}: evidence generation differs")
                if record_type == "FactRecord":
                    expected_kind = {
                        "static_behavior": "code",
                        "test_exercised_behavior": "test",
                        "explicit_obligation": "documentation",
                        "unknown": "diagnostic",
                    }.get(record["claim_kind"])
                    if expected_kind is not None and linked["evidence_kind"] != expected_kind:
                        errors.append(
                            f"FactRecord {identifier!r}: {record['claim_kind']} requires {expected_kind} evidence"
                        )
                if linked.get("claim_ref") != identifier:
                    errors.append(f"{record_type} {identifier!r}: evidence claim_ref does not identify this assertion")
                if record_type == "ReferenceRecord" and record.get("resolution_state") != "external" and linked.get("span_ref") != record.get("span_ref"):
                    errors.append(f"ReferenceRecord {identifier!r}: evidence must identify the reference occurrence span")
                if record_type == "RelationRecord":
                    endpoint_file_refs = {
                        symbols[endpoint]["file_ref"]
                        for endpoint in (record.get("source_ref"), record.get("target_ref"))
                        if endpoint in symbols
                    }
                    evidence_source = linked.get("source_ref")
                    evidence_file = evidence_source if evidence_source in files else None
                    if evidence_source not in {record.get("source_ref"), record.get("target_ref")} and evidence_file not in endpoint_file_refs:
                        errors.append(f"RelationRecord {identifier!r}: evidence source is disconnected from relation endpoints")

    if errors:
        raise ContractError("; ".join(errors))
