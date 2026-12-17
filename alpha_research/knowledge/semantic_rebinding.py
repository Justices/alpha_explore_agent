"""Rebind an unchanged semantic input to a newly retained catalog snapshot.

The old immutable proposal and model lineage stay intact. A new proposal
records the exact prior version and current source definition; no observation
is promoted or copied into an Alpha research result.
"""
from alpha_research.knowledge.semantic_inputs import field_input, dataset_input
from alpha_research.knowledge.cognition_discovery import sample_context
from alpha_research.state.fingerprint import fingerprint_json


def _body(knowledge, key, prior_sha, evidence):
    saved = knowledge.latest(key)
    if saved["status"] != "AVAILABLE" or saved["sha256"] != prior_sha:
        raise ValueError("semantic version changed before rebind")
    previous = saved["record"]
    source = previous["evidence"]
    if (source.get("retained") is not True or source["sha256"] == evidence["sha256"] or
            source.get("account_namespace") != evidence.get("account_namespace") or
            source.get("origin") != evidence.get("origin") or
            source.get("scope") != evidence.get("scope") or
            source.get("dataset_id") != evidence.get("dataset_id")):
        return None
    return previous["body"]


def rebind_field(knowledge, key, prior_sha, partition, row, *, archived_rows=None):
    body = _body(knowledge, key, prior_sha, partition["evidence"])
    # A body-reported input digest cannot prove what the old catalog actually
    # contained. Without the verified archived rows, rebuild instead.
    if body is None or archived_rows is None:
        return None
    previous = knowledge.latest(key)["record"]["evidence"]
    old = [member for member in archived_rows(previous) if member["id"] == row["id"]]
    if (not isinstance(body, dict) or body.get("field_id") != row["id"] or
            body.get("status") not in {"PROPOSED", "UNKNOWN"} or
            len(old) != 1 or field_input(old[0]) != field_input(row) or
            body.get("semantic_input_sha256") != field_input(row)):
        return None
    return {**body, "source_definition_sha256": fingerprint_json(row),
            "rebound_from_sha256": prior_sha}


def rebind_dataset(knowledge, key, prior_sha, partition, *, archived_rows=None):
    body = _body(knowledge, key, prior_sha, partition["evidence"])
    # Dataset definitions live in a second scope archive; a field archive
    # alone cannot establish the old native Dataset attributes.
    if archived_rows is None:
        return None
    if not isinstance(body, dict) or body.get("status") not in {"PROPOSED", "UNKNOWN"}:
        return None
    count = body.get("sample_count")
    if type(count) is not int or not 0 <= count <= 100:
        return None
    sample = sample_context(partition, maximum=max(1, count))
    native = partition["dataset"]
    if (body.get("dataset_id") != native["id"] or
            body.get("sample_member_ids") != [row["id"] for row in sample["members"]] or
            body.get("semantic_input_sha256") != dataset_input(native, sample["members"])):
        return None
    return {**body, "source_definition_sha256": fingerprint_json(native),
            "field_catalog_sha256": partition["snapshot_sha256"],
            "rebound_from_sha256": prior_sha}
