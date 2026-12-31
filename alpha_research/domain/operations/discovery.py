"""Bind a discovery report and each of its proposals to one audited model response."""

import json

from .common import Records, digest, encoded, require
from .publications import publication_basis, publish_profile, store_profile


def _scope(key):
    return {k: v for k, v in key.items() if k not in ("kind", "entity_id")}


def _objects(stage, response):
    if stage == "research_directions":
        return [("research_direction", d["id"]) for d in response["directions"]]
    require(stage == "research_patterns")
    return ([("research_method", m["id"]) for m in response["methods"]]
            + [("signal_pattern", p["id"]) for p in response["patterns"]])


def freeze_discovery_report(db: Records, item, raw, expected):
    report = json.loads(raw)
    body, key = report["body"], report["key"]
    entries, stage = body["records"], item["stage"]
    require(digest(raw) == expected and body["contract"] == "research_discovery_v1" and key["kind"] == stage
            and digest(encoded(key)) == item["profile_key_sha"] and isinstance(entries, list) and len(entries) <= 32)
    call = db.require("model_call", research_id=item["research_id"], item_id=item["item_id"],
                      position_key=item["position_key"], status="OK", call_id=body["lineage"]["call_id"])
    require(call["session_info"]["identity"]["context_sha"] == item["input_sha"] and call["audit_id"])
    objects = _objects(stage, db.doc(call["response_id"])["result"])
    require(len(objects) == len(entries))
    versions, seen = [], set()
    for entry, (kind, entity) in zip(entries, objects):
        record = json.loads(entry["canonical"])
        child = record["key"]
        key_sha = digest(entry["key"].encode("utf-8"))
        lineage = record["body"]["discovery"]["lineage"]
        require(key_sha not in seen and encoded(child) == entry["key"].encode("utf-8")
                and (child["kind"], child["entity_id"]) == (kind, entity) and _scope(child) == _scope(key)
                and lineage["call_id"] == call["call_id"] and lineage["research_id"] == item["research_id"]
                and lineage["context_sha256"] == item["input_sha"] and record["evidence"] == report["evidence"])
        seen.add(key_sha)
        basis = {"status": "CREATE_ONLY"} if stage == "research_directions" else publication_basis(db, key_sha)
        versions.append(dict(basis, key_sha=key_sha))
    proof = db.proof("item", item["item_id"], "proposal", "discovery_proposal", raw,
                     call["response_id"], call["invocation_sha"], expected)
    metadata = dict(versions=versions, position=item["position_key"], input_sha256=item["input_sha"],
                    call_id=call["call_id"], invocation_sha=call["invocation_sha"])
    db.proof("item", item["item_id"], "proposal-basis", "discovery_basis", metadata, proof, expected, item["plan_sha"])


def discovery_proposal(db, item):
    return db.require("research_evidence", project_id=db.project_id, owner_kind="item", owner_id=item["item_id"],
                      kind="discovery_proposal", bytes_sha=item["proposal_sha"])


def publish_research_objects(db: Records, item, source, call_id, raw, verdict):
    proposal = discovery_proposal(db, item)
    require(db.raw(proposal["evidence_id"]) == raw and source["kind"] == "fields")
    basis = db.require("research_evidence", project_id=db.project_id, kind="discovery_basis", owner_kind="item",
                       owner_id=item["item_id"], parent_id=proposal["evidence_id"], source_sha=item["proposal_sha"],
                       canonical_sha=item["plan_sha"])
    manifest = db.doc(basis["evidence_id"])
    require(manifest["call_id"] == call_id and manifest["input_sha256"] == item["input_sha"]
            and manifest["position"] == item["position_key"])
    versions, objects = manifest["versions"], json.loads(raw)["body"]["records"]
    require(len(versions) == len(objects) <= 32)
    if verdict == "CONFLICT":
        return [dict(position=n, key_sha=v["key_sha"], status="NOT_EXECUTED", reason="REPORT_CONFLICT")
                for n, v in enumerate(versions, 1)]
    receipts = []
    for n, (entry, frozen) in enumerate(zip(objects, versions), 1):
        child = entry["canonical"].encode("utf-8")
        key = json.loads(child)["key"]
        key_sha = digest(encoded(key))
        require(key_sha == frozen["key_sha"])
        current = publication_basis(db, key_sha)
        expected = {k: v for k, v in frozen.items() if k != "key_sha"}
        detail = dict(position=n, key_sha=key_sha, key=key, sha256=digest(child))
        if "RESTRICTED" in (expected["status"], current["status"]):
            detail.update(status="CONFLICT", reason="PUBLICATION_RESTRICTED")
        elif any(current.get(k) != expected.get(k) for k in ("sha256", "publication_no")):
            detail.update(status="CONFLICT", reason="STALE_PREDECESSOR", expected=expected, current=current)
        else:
            profile = store_profile(db, key_sha, child, source, item["input_sha"],
                                    "research_discovery_v1", call_id=call_id)
            status, _ = publish_profile(db, profile, expected.get("sha256"))
            detail.update(status=status, expected=expected, current=publication_basis(db, key_sha))
        receipts.append(detail)
    return receipts
