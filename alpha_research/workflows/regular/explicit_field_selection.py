"""Validate exact Field IDs against the admitted catalog without offset fallback."""
from alpha_research.domain.field_selection import field_refs
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.errors import ResearchError


def select_explicit_fields(rows, references):
    refs = field_refs(references)
    indexed = {row["id"]: row for row in rows}
    if len(indexed) != len(rows):
        raise ResearchError("duplicate field identity in admitted catalog")
    selected = []
    for field_id, digest in refs:
        row = indexed.get(field_id)
        if row is None or fingerprint_json(row) != digest:
            raise ResearchError("selected field unavailable or definition changed; reselect from current catalog")
        selected.append(row)
    return selected, {"mode": "explicit", "fields": [list(ref) for ref in refs],
                      "selected_count": len(selected), "available_count": len(rows)}
