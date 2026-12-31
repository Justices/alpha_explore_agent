"""Append-only project journals for remedies, feedback and evidence annotations."""

import json
from uuid import uuid4

from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.research_feedback import reviewed_proposals

from .publications import publish_profile, store_profile
from .reviews import assessments
from .task_facts import visible_run
from .common import Facts, Records, digest, encoded, reject, require
from .simulation_facts import unit_group

_ANNOTATIONS = ("operator_note", "field_note", "evidence_validity")
_INDEXED = ("knowledge_pack", "feedback_decision", "remedy_decision", "operator_note_decision", "field_note_decision")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _head(db, topic, subject):
    events = db.events.find(stream_kind=topic, stream_id=db.project_id + ":" + subject)
    return max(events, key=lambda e: e["seq"], default=None)


def _heads(db, topics):
    prefix = db.project_id + ":"
    latest = {}
    for event in db.events.find(stream_kind=topics, columns=("stream_kind", "stream_id", "seq", "proof_id")):
        if event["stream_id"].startswith(prefix):
            key = event["stream_kind"], event["stream_id"]
            if key not in latest or latest[key]["seq"] < event["seq"]:
                latest[key] = event
    return [latest[k]["proof_id"] for k in sorted(latest)]


def note_decision(db: Records, topic, subject, action, operation, raw, parent=None):
    require(topic in ("remedy", "feedback", *_ANNOTATIONS) and _text(subject))
    head = _head(db, topic, subject)
    seq = head["seq"] + 1 if head else 1
    previous = head["event_sha"] if head else None
    proof = db.proof(topic, subject, "decision:" + str(seq), topic + "_decision", raw,
                     head["proof_id"] if head else parent)
    db.events.add(event_id=str(uuid4()), stream_kind=topic, stream_id=db.project_id + ":" + subject,
              seq=seq, kind=action, operation_id=operation, proof_id=proof, occurred_at=db.now(), previous_sha=previous,
              event_sha=digest((previous or "").encode("utf-8") + raw), details={"subject": subject})
    return proof


def remedy_observation(db: Facts, bid, alpha):
    batch = db.batches.get(batch_id=bid, status="completed")
    if not batch:
        return None
    reviews = assessments(db, origin_batch_id=bid, alpha_id=alpha,
                      research_id=batch["research_id"])
    if not reviews:
        return None
    review = max(reviews, key=lambda r: (r["reviewed_at"], r["review_no"]))
    result = db.results.require(project_id=db.project_id, result_id=review["result_id"])
    unit = db.intents.require(unit_id=result["unit_id"], batch_id=bid)
    require(unit["kind"] != "diagnostic")
    return dict(batch_id=bid, alpha_id=alpha, result_id=result["result_id"], request_sha=unit["request_sha"],
                readback_id=result["readback_id"], review_id=review["review_id"], audit_id=review["audit_id"],
                evidence_sha=review["evidence_sha"], gate=review["candidate_status"])


def remedy_entries(db: Facts):
    proofs = _heads(db, "remedy")
    db.prefetch(proofs)
    return [db.doc(proof)["entry"] for proof in proofs]


def _equal_except(before, after, *keys):
    return all(before.get(k) == after.get(k) and (k in before) == (k in after)
               for k in (before.keys() | after.keys()) - set(keys))


def _require_review(db, prior, entry):
    history = entry["review_history"]
    require(prior and _equal_except(prior, entry, "status", "review_history")
            and entry["status"] in ("pending_review", "verified", "void", "falsified")
            and history and history[:-1] == prior["review_history"])
    if entry["status"] == "verified":
        refs = history[-1].get("evidence_refs")
        require(isinstance(refs, list) and refs)
        for ref in refs:
            require(ref == remedy_observation(db, ref["batch_id"], ref["alpha_id"]))


def remedy_decision(db: Records, raw):
    doc = json.loads(raw)
    entry, event = doc["entry"], doc["event"]
    remedy_id, action, bid = entry["remedy_id"], event["action"], event.get("batch_id")
    head = _head(db, "remedy", remedy_id)
    prior = db.doc(head["proof_id"])["entry"] if head else None
    require(prior == doc.get("previous"), "CATALOG_CHANGED")
    if action == "add_remedy":
        require(prior is None and entry["status"] == "pending_review")
    elif action == "review_remedy":
        _require_review(db, prior, entry)
    elif action == "record_outcome":
        outcomes = entry["outcomes"]
        require(prior and prior["status"] == "verified"
                and _equal_except(prior, entry, "status", "status_reason", "uses", "successes", "outcomes")
                and outcomes and outcomes[:-1] == prior["outcomes"] and outcomes[-1]["batch_id"] == bid
                and bool(assessments(db, origin_batch_id=bid, columns=("review_id",))))
    else:
        reject()
    note_decision(db, "remedy", remedy_id, action, bid, raw)
    return entry


def research_feedback(db: Facts, bid, after_key, page_size):
    batch = db.batches.get(batch_id=bid)
    if not batch or not visible_run(db, project_id=db.project_id, research_id=batch["research_id"]):
        return []
    rows = db.items.find(research_id=batch["research_id"], batch_id=bid, kind="feedback")
    page = sorted((i for i in rows if after_key is None or i["position_key"] > after_key),
                  key=lambda i: i["position_key"])[:max(1, min(page_size, 101))]
    db.prefetch([ref for i in page for ref in (i["input_id"], i["output_id"]) if ref])
    return [dict(sha256=i["position_key"], proposal=db.doc(i["input_id"]),
                 review=db.doc(i["output_id"]) if i["output_id"] else None) for i in page]


def feedback_original(db: Facts, tid, bid, proposal_digest):
    item = db.items.get(batch_id=bid, kind="feedback", position_key=proposal_digest)
    if not item or not visible_run(db, project_id=db.project_id, task_id=tid, research_id=item["research_id"]):
        return None
    return db.doc(item["input_id"])


def _verified_feedback(db, rid, bid, doc):
    """Reproduce this proposal from its member, readback and first review, never today's verdict."""
    source = doc["source"]
    account = db.accounts.require(account_namespace=doc["account_namespace"], source_type="LIVE",
                         columns=("origin", "account_namespace"))
    result = db.results.require(project_id=db.project_id, research_id=rid, alpha_id=doc["alpha_id"],
                        result_id=source["result_id"])
    require(result["tag_receipt_id"])
    unit = db.intents.require(unit_id=result["unit_id"], research_id=rid, batch_id=bid, kind="regular",
                      status="READ_BACK", request_sha=source["request_sha256"], readback_id=result["readback_id"])
    receipt = db.evidence.require(project_id=db.project_id, evidence_id=result["readback_id"],
                         owner_kind="intent", owner_id=unit["intent_id"], kind="readback",
                         bytes_sha=source["receipt_sha256"], source_sha=unit["request_sha"])
    review = db.reviews.require(project_id=db.project_id, result_id=result["result_id"],
                        review_no=1, review_id=source["review_id"])
    audit = db.evidence.require(project_id=db.project_id, evidence_id=review["audit_id"],
                       kind="qualification", owner_kind="review", owner_id=review["review_id"],
                       parent_id=receipt["evidence_id"], canonical_sha=review["evidence_sha"])
    request = db.doc(audit["evidence_id"])["request"]
    group, index = unit_group(db, unit), result["member_no"] - 1
    readback = db.doc(receipt["evidence_id"])
    member = readback["members"][index]
    require(member["alpha_id"] == result["alpha_id"] == request["alpha_id"]
            and member["member_no"] == result["member_no"] and request["workflow"] == "regular"
            and member["key_sha"] == group["members"][index]["key_sha"]
            and request["payload"] == group["members"][index]["payload"]
            and request["assessment"]["candidate_status"] == review["candidate_status"]
            and request["assessment"]["evidence_sha"] == review["evidence_sha"])
    originals = reviewed_proposals(
        account_namespace=account["account_namespace"], research_id=rid, result_id=result["result_id"],
        review_id=review["review_id"], group=group, member_no=result["member_no"],
        receipt_sha256=receipt["bytes_sha"], request_sha256=unit["request_sha"],
        readback=readback, assessment=request["assessment"])
    require(encoded(doc) in map(encoded, originals))
    return account, result


def _feedback_fields(db, batch, result, doc):
    pool = db.evidence.require(project_id=db.project_id, evidence_id=batch["pool_id"],
                      kind="fields", usage_key="field-pool", selection_mode="SELECTED", instrument_type="EQUITY",
                      dataset_id=doc["dataset_id"], **doc["scope"])
    expression = db.expressions.require(research_id=batch["research_id"], batch_id=batch["batch_id"],
                            unit_id=result["unit_id"], member_no=result["member_no"], expression=doc["expression"])
    consumed = db.expression_fields.find(expression_id=expression["expression_id"], batch_id=batch["batch_id"],
                       pool_id=pool["evidence_id"])
    definitions = {row["field_id"]: row["definition_sha"] for row in sorted(consumed, key=lambda f: f["member_pos"])}
    require(definitions and list(definitions) == doc["field_ids"] and len(definitions) == expression["field_count"])
    members = db.members.find(evidence_id=pool["evidence_id"], member_key=list(definitions))
    require({m["member_key"]: m["definition_sha"] for m in members} == definitions)
    fields = db.doc(pool["evidence_id"])
    require(all(digest(encoded(fields[m["member_pos"]-1])) == m["definition_sha"]
                and fields[m["member_pos"]-1]["id"] == m["member_key"] for m in members))
    return pool, definitions


def _publish_feedback(db, run, batch, item, decision, proof):
    sha = item["position_key"]
    original = db.evidence.require(project_id=db.project_id, evidence_id=item["input_id"],
                          owner_kind="feedback", owner_id=sha, kind="feedback_decision", bytes_sha=sha)
    doc = db.doc(original["evidence_id"])
    account, result = _verified_feedback(db, run["research_id"], batch["batch_id"], doc)
    pool, definitions = _feedback_fields(db, batch, result, doc)
    evidence = dict(account, kind="field_catalog", scope=doc["scope"], dataset_id=doc["dataset_id"],
                    sha256=pool["source_sha"], observed_at=pool["observed_at"].isoformat(), retained=True)
    key = KnowledgeKey.from_evidence(evidence, doc["kind"], sha)
    review = dict(decision="ACCEPT_AS_ADVISORY", proposal_sha256=sha, note=decision["reason"],
                  reviewer=decision["reviewer"], task_id=run["task_id"], batch_ref=batch["batch_id"])
    body = dict(feedback=doc, review=review, field_definition_sha256=definitions, qualification_authority=False)
    record = proposal(key, evidence, body, "explicit-feedback-review")
    record.update(status="HISTORICAL", evidence_kind=doc["evidence_kind"])
    profile = store_profile(db, digest(encoded(key.payload())), encoded(record), pool, sha,
                            "regular_feedback_v1", status="HISTORICAL")
    require(profile["source_id"] == pool["evidence_id"])
    approval = db.proof("profile", profile["profile_id"], "approval", "profile_approval", review,
                        proof, profile["profile_sha"], metadata={"mode": "MANUAL"})
    verdict, _ = publish_profile(db, profile, None, "MANUAL", approval)
    require(verdict == "PUBLISHED", "CATALOG_CHANGED")


def record_feedback(db: Records, bid, proposal_digest, raw):
    doc = json.loads(raw)
    batch = db.batches.require(batch_id=bid)
    rid = batch["research_id"]
    run = visible_run(db, project_id=db.project_id, research_id=rid, workflow="regular")
    require(run)
    item = db.items.get(research_id=rid, kind="feedback", position_key=proposal_digest)
    status = doc["status"]
    if status == "PENDING_REVIEW" and doc.get("kind") in ("research_feedback", "data_feedback"):
        require(digest(raw) == proposal_digest and doc["research_id"] == rid and doc["qualification_authority"] is False)
        _verified_feedback(db, rid, bid, doc)
        if item:
            require(item["batch_id"] == bid and db.doc(item["input_id"]) == doc)
            return doc
        proof = note_decision(db, "feedback", proposal_digest, "proposed", proposal_digest, raw)
        db.items.add(item_id=str(uuid4()), research_id=rid, batch_id=bid, kind="feedback",
                  position_key=proposal_digest, input_id=proof, status=status, revision=1, details={}, updated_at=db.now())
    else:
        require(item and item["batch_id"] == bid and status in ("ACCEPTED", "REJECTED", "NEEDS_EVIDENCE", "PUBLISHED")
                and _text(doc.get("reviewer")) and _text(doc.get("reason")) and doc.get("proposal_sha256") == proposal_digest)
        if item["output_id"]:
            if db.doc(item["output_id"]) == doc:
                return doc
            require(item["status"] == "NEEDS_EVIDENCE")
        proof = note_decision(db, "feedback", proposal_digest, "reviewed", None, raw)
        if status == "PUBLISHED":
            _publish_feedback(db, run, batch, item, doc, proof)
        db.items.update(item, status=status, output_id=proof, revision=item["revision"] + 1, updated_at=db.now())
    return doc


def read_annotations(db: Facts, topic):
    if topic not in _ANNOTATIONS:
        return {}
    proofs = _heads(db, topic)
    db.prefetch(proofs)
    return {doc["key"]: doc["value"] for doc in map(db.doc, proofs)}


def annotate_knowledge(db: Records, raw):
    doc = json.loads(raw)
    topic, key, value, event = doc["topic"], doc["key"], doc["value"], doc["event"]
    require(topic in _ANNOTATIONS)
    head = _head(db, topic, key)
    prior = db.doc(head["proof_id"])["value"] if head else None
    require(prior == doc.get("previous"), "CATALOG_CHANGED")
    require(_text(event.get("operator")) and (prior is None or _text(event.get("reason")))
            and value.get("validity") in ("valid", "void", "falsified", "pending"))
    if topic == "evidence_validity":
        require(event["action"] == "set_evidence_validity"
                and db.evidence.exists(project_id=db.project_id, evidence_id=key, kind=_INDEXED))
    else:
        require(event["action"] == ("add_note" if prior is None else "replace_note")
                and _text(value.get("content")) and _text(value.get("source")))
    note_decision(db, topic, key, event["action"], None, raw)
    return value


def _validity(row, doc, current, overrides):
    kind, eid = row["kind"], row["evidence_id"]
    if kind != "knowledge_pack" and eid not in current:
        return "void"
    if kind == "feedback_decision" or kind == "remedy_decision" and doc["entry"]["status"] != "verified":
        return "pending"
    return overrides.get(eid, {}).get("validity", doc.get("value", {}).get("validity", "valid"))


def knowledge_index(db: Facts):
    overrides = read_annotations(db, "evidence_validity")
    current = set(_heads(db, ("operator_note", "field_note", "remedy", "feedback")))
    evidence = db.evidence.find(project_id=db.project_id, kind=_INDEXED,
                       columns=("evidence_id", "kind", "owner_id", "bytes_sha", "observed_at"))
    db.prefetch([e["evidence_id"] for e in evidence])
    result = []
    for row in sorted(evidence, key=lambda e: e["evidence_id"]):
        doc = db.doc(row["evidence_id"])
        content = doc.get("value", {}).get("content")
        if content is None:
            content = encoded({k: v for k, v in doc.items() if k != "previous"}).decode("utf-8")
        result.append(dict(id=row["evidence_id"], source=row["kind"] + ":" + row["owner_id"], sha256=row["bytes_sha"],
                           date=row["observed_at"], scope=doc.get("scope", {}), content=content,
                           tags=dict(dataset_id=doc.get("dataset_id") or "*",
                                     failure_signature=doc.get("entry", {}).get("applies_to", [])),
                           validity=_validity(row, doc, current, overrides)))
    return result
