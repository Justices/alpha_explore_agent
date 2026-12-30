"""Project advisory knowledge to the current admissible field set."""
from copy import deepcopy


def project_research_hints(hints, allowed):
    if hints is None:
        return None
    result = deepcopy(hints)
    selected = []
    for item in result["items"]:
        if item["kind"] == "dataset_taxonomy":
            groups = [{**group, "member_ids": [field for field in group["member_ids"] if field in allowed]}
                      for group in item["groups"]]
            item["groups"] = [group for group in groups if group["member_ids"]]
            if not item["groups"]:
                continue
        elif item["kind"] == "research_direction":
            roles = [{**role, "candidate_fields": [field for field in role["candidate_fields"] if field in allowed]}
                     for role in item["field_roles"]]
            item["field_roles"] = [role for role in roles if role["candidate_fields"]]
            if not item["field_roles"]:
                continue
        elif item["kind"] == "research_feedback":
            if not item["field_ids"] or not set(item["field_ids"]) <= allowed:
                continue
        elif item["kind"] == "field_family_semantics":
            item["field_ids"] = [field for field in item["field_ids"] if field in allowed]
            if not item["field_ids"]:
                continue
        elif item["kind"] == "dataset_semantics":
            if not allowed:
                continue
        elif item["kind"] == "field_semantics":
            if item["field_id"] not in allowed:
                continue
        elif item["kind"] == "signal_pattern":
            if not set(item["field_ids"]) <= allowed:
                continue
        elif item["kind"] == "research_method":
            pass
        else:
            continue
        selected.append(item)
    result["items"] = selected
    if not selected:
        result.pop("reference_format", None)
    return result


def valid_knowledge_refs(refs, projected):
    """Only explicit, versioned references in this field packet can claim adoption."""
    if not isinstance(refs, list):
        return False
    identity = ("kind", "id", "sha256")
    available = {tuple(item[k] for k in identity) for item in (projected or {}).get("items", [])
                 if all(isinstance(item.get(k), str) and item[k] for k in identity)}
    seen = set()
    for ref in refs:
        if (not isinstance(ref, dict) or set(ref) != {"kind", "id", "sha256", "impact"}
                or not all(isinstance(value, str) and value.strip() for value in ref.values())):
            return False
        key = tuple(ref[k] for k in identity)
        if key not in available or key in seen:
            return False
        seen.add(key)
    return True
