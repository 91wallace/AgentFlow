"""ACP v1 internal envelopes; public MCP JSON-RPC remains unchanged."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any


KNOWN_KINDS = frozenset({"task", "result", "progress", "evidence", "capability", "specialization"})


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ContextReference:
    project_id: str
    run_id: str
    version: int
    digest: str

    def __post_init__(self) -> None:
        if not self.project_id or not self.run_id or self.version < 1 or not self.digest.startswith("sha256:"):
            raise ValueError("invalid_context_reference")


@dataclass(frozen=True)
class ACPMessage:
    version: int
    kind: str
    run_id: str
    task_id: str
    operation_id: str
    authorization_ref: str
    evidence_refs: tuple[str, ...]
    context_refs: tuple[ContextReference, ...]
    payload: dict[str, Any]

    def __post_init__(self) -> None:
        if (self.version != 1 or not self.kind or not self.run_id or not self.operation_id
                or not isinstance(self.payload, dict)):
            raise ValueError("invalid_acp_message")


_SHORT = {"version": "v", "kind": "k", "run_id": "r", "task_id": "t",
          "operation_id": "o", "authorization_ref": "a", "evidence_refs": "e",
          "context_refs": "c", "payload": "p"}


def encode_message(message: ACPMessage, *, peer_versions: tuple[int, ...] = (1,)) -> bytes:
    full = asdict(message)
    full["evidence_refs"] = list(message.evidence_refs)
    full["context_refs"] = [asdict(ref) for ref in message.context_refs]
    full_envelope = {"mode": "full", "message": full, "digest": _digest(full)}
    compact = {short: full[key] for key, short in _SHORT.items()}
    compact_envelope = {"m": "c", **compact, "h": _digest(full)}
    chosen = (compact_envelope if message.version in peer_versions and message.kind in KNOWN_KINDS
              and len(_canonical(compact_envelope)) < len(_canonical(full_envelope)) else full_envelope)
    return _canonical(chosen).encode("utf-8")


def decode_message(data: bytes) -> ACPMessage:
    try:
        envelope = json.loads(data.decode("utf-8"))
        if envelope.get("m") == "c":
            if set(envelope) != {"m", "h", *_SHORT.values()}:
                raise ValueError("invalid_acp_fields")
            full = {key: envelope[short] for key, short in _SHORT.items()}
            digest = envelope["h"]
            if full["kind"] not in KNOWN_KINDS:
                raise ValueError("unknown_compact_kind_requires_full")
        elif envelope.get("mode") == "full" and set(envelope) == {"mode", "message", "digest"}:
            full = envelope["message"]
            digest = envelope["digest"]
        else:
            raise ValueError("invalid_acp_envelope")
        if _digest(full) != digest:
            raise ValueError("acp_integrity_failure")
        if set(full) != set(_SHORT):
            raise ValueError("invalid_acp_message_fields")
        refs = tuple(ContextReference(**ref) for ref in full["context_refs"])
        return ACPMessage(full["version"], full["kind"], full["run_id"], full["task_id"],
                          full["operation_id"], full["authorization_ref"],
                          tuple(full["evidence_refs"]), refs, full["payload"])
    except (UnicodeError, json.JSONDecodeError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError("invalid_acp_message") from exc


def resolve_context_reference(registry: object, reference: ContextReference) -> Any:
    if registry.project_id != reference.project_id or registry.run_id != reference.run_id:
        raise PermissionError("context_scope_mismatch")
    rows = registry.get_deltas(since_version=reference.version - 1)
    row = next((item for item in rows if item["version"] == reference.version), None)
    if row is None or _digest(row["value"]) != reference.digest:
        raise ValueError("context_reference_stale")
    return row["value"]


@dataclass(frozen=True)
class ASDMessageEncoding:
    primary: bytes
    full_fallback: bytes
    semantic_digest: str
    compacted: bool


def encode_with_asd(message: ACPMessage, *, dictionaries: object, context_registry: object,
                    scope: str, scope_id: str, semantic_fields: tuple[tuple[str, ...], ...],
                    peer_versions: tuple[int, ...] = (1,)) -> ASDMessageEncoding:
    """Compact explicitly selected payload strings; retain a full ACP fallback."""
    from copy import deepcopy

    fallback = encode_message(message, peer_versions=())
    dictionary = dictionaries.active(scope, scope_id)
    if dictionary is None or not semantic_fields:
        return ASDMessageEncoding(fallback, fallback, "", False)
    inverse: dict[str, str] = {}
    for token, phrase in dictionary.terms.items():
        if phrase in inverse:
            return ASDMessageEncoding(fallback, fallback, dictionary.digest, False)
        inverse[phrase] = token
    payload = deepcopy(message.payload)
    for field_path in semantic_fields:
        if not field_path or any(not isinstance(part, str) for part in field_path):
            return ASDMessageEncoding(fallback, fallback, dictionary.digest, False)
        target = payload
        for part in field_path[:-1]:
            if not isinstance(target, dict) or part not in target:
                return ASDMessageEncoding(fallback, fallback, dictionary.digest, False)
            target = target[part]
        key = field_path[-1]
        value = target.get(key) if isinstance(target, dict) else None
        if not isinstance(value, str) or value not in inverse:
            return ASDMessageEncoding(fallback, fallback, dictionary.digest, False)
        target[key] = {"$asd_term": inverse[value]}
    snapshot = {"scope": dictionary.scope, "scope_id": dictionary.scope_id,
                "version": dictionary.version, "digest": dictionary.digest,
                "parent_digest": dictionary.parent_digest}
    context_version = context_registry.put_delta(
        f"asd:{dictionary.scope}:{dictionary.scope_id}:{dictionary.digest}", snapshot)
    reference = ContextReference(context_registry.project_id, context_registry.run_id,
                                 context_version, _digest(snapshot))
    wrapped_payload = {"_asd_v1": snapshot, "data": payload}
    compacted = ACPMessage(message.version, message.kind, message.run_id, message.task_id,
                           message.operation_id, message.authorization_ref, message.evidence_refs,
                           tuple(dict.fromkeys((*message.context_refs, reference))), wrapped_payload)
    return ASDMessageEncoding(encode_message(compacted, peer_versions=peer_versions),
                              fallback, dictionary.digest, True)


def decode_with_asd(encoded: ASDMessageEncoding, *, dictionaries: object,
                    context_registry: object) -> tuple[ACPMessage, bool]:
    """Resolve ASD exactly; use the complete ACP envelope if resolution fails."""
    try:
        compacted = decode_message(encoded.primary)
        wrapper = compacted.payload
        snapshot = wrapper["_asd_v1"]
        data = wrapper["data"]
        if set(wrapper) != {"_asd_v1", "data"} or type(snapshot) is not dict:
            raise ValueError("asd_payload_invalid")
        dictionary = dictionaries.get(snapshot["scope"], snapshot["digest"], snapshot["scope_id"])
        dictionary_reference = next((ref for ref in compacted.context_refs
                                     if ref.digest == _digest(snapshot)
                                     and ref.project_id == context_registry.project_id
                                     and ref.run_id == context_registry.run_id), None)
        if dictionary_reference is None or resolve_context_reference(context_registry, dictionary_reference) != snapshot:
            raise ValueError("asd_reference_unavailable")
        if (dictionary is None or dictionary.version != snapshot["version"]
                or dictionary.parent_digest != snapshot["parent_digest"]
                or dictionary.digest != encoded.semantic_digest):
            raise ValueError("asd_version_unavailable")
        restored = json.loads(_canonical(data))
        inverse: dict[str, str] = {}
        for token, phrase in dictionary.terms.items():
            if phrase in inverse:
                raise ValueError("asd_dictionary_ambiguous")
            inverse[phrase] = token
        def visit(value: Any) -> Any:
            if type(value) is dict and set(value) == {"$asd_term"}:
                phrase = dictionaries.resolve(dictionary.scope, value["$asd_term"],
                                               scope_id=dictionary.scope_id,
                                               expected_digest=dictionary.digest)
                if phrase is None:
                    raise ValueError("asd_term_unavailable")
                return phrase
            if type(value) is dict:
                return {key: visit(item) for key, item in value.items()}
            if type(value) is list:
                return [visit(item) for item in value]
            return value
        message = ACPMessage(compacted.version, compacted.kind, compacted.run_id,
                             compacted.task_id, compacted.operation_id,
                             compacted.authorization_ref, compacted.evidence_refs,
                             tuple(ref for ref in compacted.context_refs
                                   if ref.digest != _digest(snapshot)), visit(restored))
        return message, False
    except (KeyError, TypeError, ValueError, PermissionError):
        return decode_message(encoded.full_fallback), True
