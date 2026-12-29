"""Verify canonical inputs independently of equality between the two database copies."""

from hashlib import sha256
import json

from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from .sql import migration_evidence as sql


def _canonical(raw):
    value = json.loads(raw)
    if canonical_json_bytes(value) != raw:
        raise ValueError("Unverifiable original encoding")
    return value


def _catalog_failure(queries, kind, mode, count, digest, payload, original, members):
    source = payload if mode == "FULL" else original
    if not source or sha256(source).hexdigest() != digest:
        return "catalog_source"
    document = _canonical(source)
    if kind == "settings":
        if mode != "FULL" or count != 1 or members != [["settings", 1, 1, digest]]:
            return "catalog_member"
        return None
    key = "rows" if kind == "datasets" else kind
    items = document[key] if isinstance(document, dict) else document
    if not isinstance(items, list) or len(items) != count:
        return "catalog_source"
    chosen = []
    for expected, (name, position, ordinal, definition) in enumerate(members, 1):
        if position != expected or not 1 <= ordinal <= count or (mode == "FULL" and position != ordinal):
            return "catalog_member"
        row = items[ordinal - 1]
        identity = row["name"] + "#" + definition if kind == "operators" else row["id"]
        raw = canonical_json_bytes(row)
        if identity != name or sha256(raw).hexdigest() != definition:
            return "catalog_member"
        if mode == "SELECTED":
            chosen.append(raw.decode("utf-8"))
    if mode == "SELECTED" and (not chosen or queries.one(sql.AGGREGATE_MEMBERS, (chosen,))[0] != payload):
        return "catalog_subset"
    return None


def _model_failure(identity, digest, expected, context, pack, bound):
    if not isinstance(identity, dict) or fingerprint_json(identity) != digest:
        return "model_invocation"
    if not bound or any(key not in identity or identity[key] != value for key, value in expected.items()):
        return "model_binding"
    if not context or sha256(context).hexdigest() != identity["context_sha"]:
        return "model_context"
    document = _canonical(context)
    if not isinstance(document, dict):
        return "model_context"
    knowledge = document.get("knowledge_pack")
    if knowledge is None:
        if pack is not None or identity["knowledge_pack_ref"] is not None:
            return "model_pack"
    elif canonical_json_bytes(knowledge) != pack or fingerprint_json(knowledge) != identity["knowledge_pack_ref"]:
        return "model_pack"
    return None


def original_inputs(queries, *, size):
    """Do not include private bodies or model inputs in reports or error messages."""
    failures = dict.fromkeys(("catalog_source", "catalog_member", "catalog_subset",
                              "model_invocation", "model_binding", "model_context", "model_pack",
                              "legacy_input_invalid", "legacy_regular_inputs"), 0)
    for batch in queries.batches(sql.LEGACY_INPUTS, size=min(size, 4)):
        for (raw,) in batch:
            try:
                packet = _canonical(raw)
                valid = (isinstance(packet, dict)
                         and set(packet) == {"policy", "pool_id", "budget", "operators_id", "settings_id", "evidence"}
                         and isinstance(packet["evidence"], dict)
                         and (packet["budget"] is None or type(packet["budget"]) is int and packet["budget"] >= 0))
            except (ValueError, TypeError, OverflowError, RecursionError):
                valid = False
            failures["legacy_regular_inputs" if valid else "legacy_input_invalid"] += 1
    for statement, invalid in ((sql.CATALOGS, "catalog_source"), (sql.MODEL_INPUTS, "model_context")):
        # Raw catalog responses and knowledge packs can be much larger than a normal row.
        for batch in queries.batches(statement, size=min(size, 4)):
            for row in batch:
                try:
                    problem = (_catalog_failure(queries, *row) if statement is sql.CATALOGS
                               else _model_failure(*row))
                except (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
                    problem = invalid
                if problem:
                    failures[problem] += 1
    return failures
