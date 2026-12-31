"""Seal field packets and their expression reviews against the original field pool."""

import json
from operator import itemgetter

from .access import authorized_run
from .batch_facts import charged_expressions, require_batch_dispatch
from .common import Records, require
from .profiles import consume_fields


def _batch(db, worker, bid, operation):
    run = authorized_run(db, worker, operation, bid)
    rid = run["research_id"]
    require(run["mode"] in ("case", "campaign", "batch"))
    batch = db.require("research_batch", research_id=rid, batch_id=bid)
    require(batch["pool_id"] and (batch["status"] == "running"
                                or operation == "postprocess" and batch["status"] == "pending"))
    require_batch_dispatch(db, rid, bid, worker["launch_id"])
    return run, batch


def _proofs(db, batch):
    return dict(project_id=db.project_id, owner_kind="batch", owner_id=batch["batch_id"])


def _segments(db, batch):
    saved = db.rows("research_evidence", **_proofs(db, batch), parent_id=batch["pool_id"],
                    kind="generation_segment", columns=("evidence_id",))
    return sorted((db.doc(x["evidence_id"]) for x in saved), key=itemgetter("offset"))


def _seed(db, worker, run, batch, doc):
    bid = batch["batch_id"]
    require("evidence" not in doc and "knowledge_sources" not in doc)
    require(not db.exists("profile_relation", batch_id=bid, relation="consumed_by"))
    doc.update(consume_fields(db, worker, bid))
    limit = db.require("research_task", task_id=run["task_id"])["expression_limit"]
    budget = limit - charged_expressions(db, run["task_id"]) if limit is not None else None
    require(doc.get("budget") == budget and doc.get("pool_id") == batch["pool_id"])
    require(doc.get("policy") == "field_packets_10_v1" and isinstance(doc.get("evidence"), dict))
    for kind in ("settings", "operators"):
        require(db.exists("research_evidence", **_proofs(db, batch), kind=kind, usage_key=kind,
                          evidence_id=doc.get(kind + "_id")))
    require(not db.exists("model_call", batch_id=bid) and not db.exists("simulation_intent", batch_id=bid))


def _groups(doc):
    require(isinstance(doc.get("groups"), list) and isinstance(doc.get("settings"), dict))
    for group in doc["groups"]:
        require(isinstance(group.get("key"), str) and group["key"].strip()
                and isinstance(group.get("variants"), list) and 1 <= len(group["variants"]) <= 8)
    require(len({g["key"] for g in doc["groups"]}) == len(doc["groups"]))


def _require_reviews(db, batch, doc, pos):
    bid = batch["batch_id"]
    ids = doc["calls"]
    require(isinstance(ids, list) and ids and len(ids) == len(set(ids)))
    calls = db.rows("model_call", research_id=batch["research_id"], batch_id=bid, call_id=ids, status="OK")
    require(len(calls) == len(ids))
    constructed = False
    reviews = {}
    for call in calls:
        require(call["position_key"].startswith(f"{bid}:fields:{pos}:"))
        if call["call_task"] == "construct_batch":
            context = db.doc(call["context_id"])
            constructed |= context.get("core_fields") == doc["fields"] and context.get("scope") == doc["settings"]
        if call["call_task"] == "review_signal_expressions":
            reviews[call["call_id"]] = db.doc(call["response_id"])["result"].get("reviews", [])
    require(constructed)
    for group in doc["groups"]:
        for variant in group["variants"]:
            signal = variant["research"]["signal_review"]
            decision = signal["decision"]
            require(decision["verdict"] == "PASS" and decision["expression"] == variant["expression"])
            require(decision in reviews.get(signal["model_call_id"], []))


def _segment(db, batch, seed, parts, pos, doc):
    cursor = parts[-1]["next"] if parts else 0
    pool = batch["pool_id"]
    count = db.require("research_evidence", evidence_id=pool)["member_count"]
    require(seed and pos == cursor and pos < count and doc.get("offset") == pos)
    require(doc.get("next") == min(pos + 10, count))
    members = db.rows("evidence_member", evidence_id=pool, columns=("member_pos", "member_key"))
    expected = [m["member_key"] for m in sorted(members, key=itemgetter("member_pos"))[pos:pos + 10]]
    require(doc.get("fields") == expected and isinstance(doc.get("unselected"), list))
    _groups(doc)
    require(not parts or doc["settings"] == parts[0]["settings"])
    _require_reviews(db, batch, doc, pos)
    groups = [g for piece in (*parts, doc) for g in piece["groups"]]
    if seed.get("budget") is not None:
        require(sum(len(g["variants"]) for g in groups) <= seed["budget"])
    require(len({g["key"] for g in groups}) == len(groups))


def generation_progress(db: Records, worker, bid, pos, body):
    run, batch = _batch(db, worker, bid, "model")
    parent = batch["pool_id"]
    owner = _proofs(db, batch)
    proof = db.one("research_evidence", **owner, usage_key="generation-input", parent_id=parent)
    seed = db.doc(proof["evidence_id"]) if proof else None
    parts = _segments(db, batch)
    if body is None:
        return {"input": seed, "segments": parts}
    doc = json.loads(body)
    require(isinstance(doc, dict) and type(pos) is int and pos >= -1)
    key = "generation-input" if pos == -1 else f"fields:{pos}"
    original = seed if pos == -1 else next((p for p in parts if p["offset"] == pos), None)
    if original is not None:
        if pos == -1 and "evidence" not in doc:
            doc.update(evidence=original["evidence"], knowledge_sources=original["knowledge_sources"])
        require(original == doc)
        return original
    require(not db.exists("research_evidence", **owner, kind="generation_plan"))
    if pos == -1:
        _seed(db, worker, run, batch, doc)
        db.proof("batch", bid, key, "generation_input", doc, parent)
    else:
        _segment(db, batch, seed, parts, pos, doc)
        db.proof("batch", bid, key, "generation_segment", body, parent)
    return doc


def generation_plan(db: Records, worker, bid, body):
    _, batch = _batch(db, worker, bid, "postprocess" if body is None else "model")
    owner = _proofs(db, batch)
    proof = db.one("research_evidence", **owner, kind="generation_plan", usage_key="groups")
    doc = json.loads(body) if body is not None else None
    if proof or body is None:
        saved = db.doc(proof["evidence_id"]) if proof else {}
        require(body is None or doc == saved)
        return saved
    require(isinstance(doc, dict))
    _groups(doc)
    if db.exists("research_evidence", **owner, kind="generation_input"):
        parts = _segments(db, batch)
        count = db.require("research_evidence", evidence_id=batch["pool_id"])["member_count"]
        require(parts and parts[-1]["next"] == count and parts[0]["settings"] == doc["settings"])
        require(doc["groups"] == [group for piece in parts for group in piece["groups"]])
    else:
        require(not db.exists("simulation_intent", batch_id=bid, kind="regular"))
    db.proof("batch", bid, "groups", "generation_plan", body, batch["pool_id"])
    return doc
