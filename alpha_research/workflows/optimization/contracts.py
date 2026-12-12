"""Shared contracts and deterministic helpers for Alpha optimization."""

import hashlib
import json
from datetime import datetime, timezone

from alpha_research.expressions.validator import (
    Parser,
    ParseError,
    NON_FIELD_IDENTS,
    walk,
)
from alpha_research.simulation.matching import SETTING_KEYS


class OptimizationError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _code(value):
    return value.get("code") if isinstance(value, dict) else value


def _source_properties(details):
    """Only immutable Alpha definition fields, excluding changing performance metrics."""
    family = str(details.get("type") or "").upper()
    settings = (
        details.get("settings") if isinstance(details.get("settings"), dict) else {}
    )
    if family == "REGULAR":
        definition = {"regular": _code(details.get("regular"))}
    else:
        block = details.get("super") if isinstance(details.get("super"), dict) else {}
        definition = {
            "selection": _code(details.get("selection") or block.get("selection")),
            "combo": _code(details.get("combo") or block.get("combo")),
        }
    return {"id": details.get("id"), "type": family, "settings": settings, **definition}


def _source_properties_digest(details):
    return _digest(_source_properties(details))




def _fields(expression):
    try:
        return sorted(
            {
                node.value
                for node, _ in walk(Parser(expression).parse())
                if node.kind == "ident" and node.value not in NON_FIELD_IDENTS
            }
        )
    except ParseError as exc:
        raise OptimizationError(
            "source or candidate expression cannot be parsed"
        ) from exc


def _effective_settings(details):
    inverse = {value: key for key, value in SETTING_KEYS.items()}
    return {inverse.get(key, key): value for key, value in details["settings"].items()}


def _source_dataset(gateway, settings, source_fields, expected_dataset=None, *, include_description=False):
    scope = {
        key: settings[key] for key in ("instrument_type", "region", "delay", "universe")
    }
    datasets = gateway.call("get_datasets", **scope)
    if not isinstance(datasets, list):
        raise OptimizationError("exact-scope Dataset catalog is unavailable")
    matches = []
    for row in datasets:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        dataset_id = row["id"]
        if expected_dataset is not None and dataset_id != expected_dataset:
            continue
        fields = gateway.call("get_datafields", dataset_id=dataset_id, **scope)
        if not isinstance(fields, list):
            raise OptimizationError("exact-scope field catalog is unavailable")
        ids = {field.get("id") for field in fields if isinstance(field, dict)}
        if set(source_fields) <= ids:
            description = row.get("description")
            matches.append((dataset_id, fields, description if isinstance(description, str) else None)
                           if include_description else (dataset_id, fields))
    if len(matches) != 1:
        raise OptimizationError("source Dataset cannot be uniquely verified")
    return matches[0]
