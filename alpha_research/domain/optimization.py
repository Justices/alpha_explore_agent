"""Immutable source definitions and identity for Optimization."""

import hashlib
import json


def expression_code(value):
    """Extract expression text from a platform expression object or a string."""
    return value.get("code") if isinstance(value, dict) else value


def source_properties(details):
    """Return the immutable Alpha definition, excluding changing performance metrics."""
    family = str(details.get("type") or "").upper()
    settings = details.get("settings") if isinstance(details.get("settings"), dict) else {}

    if family == "REGULAR":
        definition = {"regular": expression_code(details.get("regular"))}
    else:
        block = details.get("super") if isinstance(details.get("super"), dict) else {}
        definition = {
            "selection": expression_code(details.get("selection") or block.get("selection")),
            "combo": expression_code(details.get("combo") or block.get("combo")),
        }
    return {"id": details.get("id"), "type": family, "settings": settings, **definition}


def source_properties_digest(details):
    """Stable digest used by Optimization source identity and repository checks."""
    raw = json.dumps(
        source_properties(details), ensure_ascii=False, sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
