"""Trace model-inferred economic semantics to captured BRAIN descriptions.

Exact source binding proves provenance, not the correctness of an inference.
The profile is a separate logical artifact of planning, not a platform fact
or an additional model invocation.
"""
import copy

from alpha_research.domain.text import nonempty_text as semantic_text
from alpha_research.workflows.regular.errors import ResearchError


SEMANTIC_CONTRACT = "dataset_semantics_v1"
SEMANTIC_ROLES = frozenset((
    "level", "change", "expectation", "realized", "surprise",
    "dispersion", "frequency", "breadth", "risk", "metadata",
    "other", "unknown",
))


def require_source_descriptions(dataset_description, fields, *, allow_missing=False):
    """Require field identities; new enrichment policy permits unknown descriptions."""
    if not allow_missing and not semantic_text(dataset_description):
        raise ResearchError("Dataset description is missing; economic hypotheses are unresolved")
    if (not isinstance(fields, list) or not fields
            or any(not isinstance(row, dict) or not semantic_text(row.get("id"))
                   or (not allow_missing and not semantic_text(row.get("description"))) for row in fields)):
        raise ResearchError("captured field description evidence is incomplete")
    if len({row["id"] for row in fields}) != len(fields):
        raise ResearchError("captured field description identities are not unique")
    return {row["id"]: row.get("description") for row in fields}


def check_semantic_row(row, description):
    if not isinstance(row, dict):
        raise ResearchError("semantic evidence row is missing")
    excerpt = row.get("description_excerpt")
    uncertainties = row.get("uncertainties")
    source_present = semantic_text(description)
    if ((source_present and (not semantic_text(excerpt) or excerpt not in description))
            or (not source_present and (excerpt is not None or not uncertainties))
            or not semantic_text(row.get("interpretation"))
            or not isinstance(uncertainties, list)
            or any(not semantic_text(value) for value in uncertainties)):
        raise ResearchError("semantic interpretation lacks a verbatim source excerpt or uncertainty declaration")


def validate_semantic_profile(plan, dataset_description, fields, *, full_pool=False, allow_missing=False):
    """Validate every selected hypothesis against the exact captured source text."""
    descriptions = require_source_descriptions(dataset_description, fields, allow_missing=allow_missing)
    profile = plan.get("semantic_profile")
    if not isinstance(profile, dict) or not isinstance(profile.get("fields"), list):
        raise ResearchError("Dataset semantic profile is required")
    check_semantic_row(profile.get("dataset"), dataset_description)
    used = {field for hypothesis in plan["relationships"] for field in hypothesis["field_ids"]}
    required = set(descriptions) if full_pool else used
    seen = set()
    for row in profile["fields"]:
        if not isinstance(row, dict) or not isinstance(row.get("field_id"), str):
            raise ResearchError("semantic field identity is missing")
        field = row["field_id"]
        role = row.get("semantic_role")
        if (field in seen or field not in descriptions or field not in required
                or not isinstance(role, str) or role not in SEMANTIC_ROLES):
            raise ResearchError("semantic profile contains a duplicate, unknown or unselected field")
        check_semantic_row(row, descriptions[field])
        seen.add(field)
    if seen != required:
        raise ResearchError("semantic profile does not cover the required field pool")
    for hypothesis in plan["relationships"]:
        usage = hypothesis.get("field_usage")
        if (not isinstance(usage, dict) or set(usage) != set(hypothesis["field_ids"])
                or any(not semantic_text(value) for value in usage.values())):
            raise ResearchError("hypothesis must explain the economic role of every declared field")
    return profile


def select_semantic_evidence(plan, fields):
    """Select only relevant source bindings for construction and preregistration."""
    profile = plan.get("semantic_profile")
    if profile is None:
        return None  # Previously frozen V3 plans remain readable as recorded.
    selected = set(fields)
    rows = [row for row in profile["fields"] if row["field_id"] in selected]
    if {row["field_id"] for row in rows} != selected:
        raise ResearchError("expression has no matching field semantic evidence")
    contract = ("dataset_semantics_v2" if "attributes" in profile["dataset"]
                else SEMANTIC_CONTRACT)
    return copy.deepcopy({"contract": contract, "dataset": profile["dataset"], "fields": rows})
