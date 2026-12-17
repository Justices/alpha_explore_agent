"""Versioned derived data profiles; taxonomy remains the classification owner.

A family is a logical economic grouping, not a BRAIN data type. Claims drawn
from representative members are not observations of every member.
"""
from collections import Counter
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.taxonomy_vocabulary import family_details, quality_review

CONTRACT = "classified_profiles_v1"
FAMILY_AXIS = "field_family"


def _version(body):
    return {**body, "version": fingerprint_json(body)}


def _scope(key):
    return {name: value for name, value in key.payload().items()
            if name not in {"kind", "entity_id"}}


def _dataset_identity(key, dataset_id):
    # Category is an association, not part of a Dataset's identity.
    return {name: value for name, value in _scope(key).items()
            if name not in {"dataset_id", "category_id"}} | {"dataset_id": dataset_id}


def _claims(discovery, evidence, member_ids):
    if not discovery or "semantic_profile" not in discovery:
        return "UNKNOWN", []
    if discovery.get("catalog_sha256") != evidence["sha256"]:
        return "STALE", []
    claims = discovery["semantic_profile"]["claims"]
    for claim in claims:
        support = claim["support_member_ids"]
        if (not support or not set(support) <= member_ids
                or claim["evidence_kind"] != "SEMANTIC_INFERRED"
                or claim["status"] != "PROPOSED"):
            raise ValueError("profile claim lacks current member evidence")
    return ("PROPOSED" if claims else "UNKNOWN"), claims


def _family(key, group, definitions, classification, claims):
    members = group["member_ids"]
    member_set = set(members)
    relevant = [claim for claim in claims
                if set(claim["support_member_ids"]) <= member_set]
    identity = {**_scope(key), "axis": FAMILY_AXIS, "label": group["label"]}
    conflicts = sorted({row["id"] for row in classification["conflicts"]
                        if row["axis"] == FAMILY_AXIS and row["id"] in member_set})
    supporting = {member for claim in relevant for member in claim["support_member_ids"]}
    return _version({"family_id": fingerprint_json(identity),
                     "axis": FAMILY_AXIS, "label": group["label"],
                     "rule_version": classification["rule_version"],
                     "member_count": len(members),
                     "member_definitions_sha256": fingerprint_json(
                         [[member, definitions[member]] for member in members]),
                     "conflicting_member_ids": conflicts,
                     "semantic_status": "PROPOSED" if relevant else "UNKNOWN",
                     "semantic_claims": relevant, "semantic_support_count": len(supporting),
                     "semantic_basis": "REPRESENTATIVE_MEMBERS_ONLY",
                     "observations_status": "UNKNOWN",
                     "evidence_kind": "SEMANTIC_INFERRED"})


def _dataset_members(key, rows, classification):
    assignments, conflicts = classification["assignments"], classification["conflicts"]
    by_member = {}
    for row in conflicts:
        by_member.setdefault(row["id"], []).append(row["axis"])
    output = []
    for row in sorted(rows, key=lambda item: item["id"]):
        member = row["id"]
        identity = _dataset_identity(key, member)
        output.append(_version({"profile_id": fingerprint_json(identity),
                                "dataset_id": member, "category_id": key.category_id,
                                "rule_version": classification["rule_version"],
                                "source_definition_sha256": fingerprint_json(row),
                                "classification_sha256": fingerprint_json(assignments[member]),
                                "classification_status": ("CONFLICT" if member in by_member else
                                                          "PROPOSED" if assignments[member] else "UNCLASSIFIED"),
                                "classification_axes": sorted({tag["axis"] for tag in assignments[member]}),
                                "conflicting_axes": sorted(by_member.get(member, [])),
                                "individual_semantic_status": "UNKNOWN",
                                "observations_status": "UNKNOWN"}))
    return output


def _field_members(key, rows, classification, families):
    """Project exact catalog members without promoting group claims to fields."""
    assignments = classification["assignments"]
    conflicts = {}
    for row in classification["conflicts"]:
        conflicts.setdefault(row["id"], set()).add(row["axis"])
    family_ids = {row["label"]: row["family_id"] for row in families}
    output = []
    for row in sorted(rows, key=lambda item: item["id"]):
        member = row["id"]
        tags = assignments[member]
        identity = {**_scope(key), "field_id": member}
        linked = sorted({family_ids[tag["label"]] for tag in tags
                         if tag["axis"] == FAMILY_AXIS})
        output.append(_version({
            "profile_id": fingerprint_json(identity), "field_id": member,
            "dataset_id": key.dataset_id, "source_definition_sha256": fingerprint_json(row),
            "rule_version": classification["rule_version"],
            "classification": tags, "family_ids": linked,
            "classification_status": ("CONFLICT" if member in conflicts else
                                      "PROPOSED" if tags else "UNCLASSIFIED"),
            "conflicting_axes": sorted(conflicts.get(member, ())),
            "individual_semantic_status": "UNKNOWN", "observations_status": "UNKNOWN",
        }))
    return output


def classified_profiles(key, evidence, taxonomy, classification, rows, *, discovery=None):
    """Build one deterministic projection from the canonical taxonomy assignment.

    The existing classification supplies member IDs and rule provenance.
    Consumers join by axis/label or member ID instead of reclassifying.
    """
    if key.kind not in {"category_taxonomy", "scope_dataset_taxonomy", "dataset_taxonomy"}:
        raise ValueError("classified profile requires taxonomy identity")
    if taxonomy.summarize(classification["assignments"]) != classification:
        raise ValueError("classification summary disagrees with assignments")
    definitions = {row["id"]: fingerprint_json(row) for row in rows}
    assignments = classification["assignments"]
    if len(definitions) != len(rows) or set(definitions) != set(assignments):
        raise ValueError("profile members differ from catalog")
    semantic_status, claims = _claims(discovery, evidence, set(definitions))
    coverage = {"total": len(rows), "classified": classification["classified_count"],
                "unclassified": len(classification["unclassified_ids"]),
                "conflicting": len({row["id"] for row in classification["conflicts"]})}
    identity = _scope(key)
    result = {"contract": CONTRACT, "catalog_sha256": evidence["sha256"],
              "rule_version": taxonomy.version, "coverage": coverage,
              "semantic_status": semantic_status,
              "observations_status": "UNKNOWN"}
    if taxonomy.vocabulary is not None:
        result.update(contract="classified_profiles_v2", vocabulary=taxonomy.vocabulary,
                      quality=quality_review(classification, rows))
    if key.kind in {"category_taxonomy", "scope_dataset_taxonomy"}:
        profile = _version({
            "profile_id": fingerprint_json(identity), "catalog_sha256": evidence["sha256"],
            "rule_version": taxonomy.version, "coverage": coverage,
            "semantic_status": semantic_status, "semantic_claims": claims,
            "observations_status": "UNKNOWN",
            **({"category_id": key.category_id} if key.kind == "category_taxonomy" else {})})
        result["category_profile" if key.kind == "category_taxonomy" else "scope_dataset_profile"] = profile
        result["dataset_members"] = _dataset_members(key, rows, classification)
        return result

    family_groups = [group for group in classification["groups"] if group["axis"] == FAMILY_AXIS]
    assigned = {member for group in family_groups for member in group["member_ids"]}
    families = [_family(key, group, definitions, classification, claims) for group in family_groups]
    if taxonomy.vocabulary is not None:
        index = {row["id"]: row for row in rows}
        for i, (family, group) in enumerate(zip(families, family_groups)):
            details = family_details(group, index, taxonomy, classification, family["family_id"])
            identity = {**_scope(key), "axis": FAMILY_AXIS, "label_id": details["label_id"]}
            families[i] = _version({**{k: v for k, v in family.items() if k != "version"}, **details,
                                    "family_id": fingerprint_json(identity)})
        result["identity_mapping"] = {row["legacy_family_id"]: row["family_id"] for row in families}
    types = Counter(row["type"] if isinstance(row.get("type"), str) and row["type"]
                    else "UNKNOWN" for row in rows)
    result["dataset_profile"] = _version({
        "profile_id": fingerprint_json(_dataset_identity(key, key.dataset_id)), "dataset_id": key.dataset_id,
        "catalog_sha256": evidence["sha256"], "rule_version": taxonomy.version,
        "coverage": coverage,
        "member_definitions_sha256": fingerprint_json(definitions),
        "storage_type_counts": dict(sorted(types.items())),
        "family_count": len(families), "family_member_count": len(assigned),
        "without_family_count": len(rows) - len(assigned),
        "semantic_status": semantic_status, "semantic_claims": claims,
        "semantic_basis": "FIELD_PARTITION_SAMPLE",
        "observations_status": "UNKNOWN",
        "family_versions": [row["version"] for row in families]})
    result["field_families"] = families
    result["field_members"] = _field_members(key, rows, classification, families)
    return result
