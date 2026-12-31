"""Historical native feedback and frozen evidence for the next native iteration."""

import json
from decimal import Decimal
from uuid import uuid4

from .access import authorized_run
from .batch_facts import require_batch_dispatch
from .common import Facts, Records, digest, encoded, require, wire
from .publications import consume_profiles, profile_scope_matches, publish_profile, store_profile
from .simulation_facts import unit_group


def _verified_native(db, run, unit, result):
    if unit["effective_type"] == "REGULAR" and not result["tag_receipt_id"]:
        return False
    if run["workflow"] == "super":
        return True
    branch = db.one("optimization_branch", branch_id=unit["branch_id"], batch_id=unit["batch_id"])
    return bool(branch and branch["aftercheck_id"])


def advisory_observation(db: Facts, target):
    result = db.one("alpha_result", project_id=db.project_id, result_id=target)
    if not result:
        return None
    rid = result["research_id"]
    run = db.one("visible_run", project_id=db.project_id, research_id=rid, workflow=("super", "optimization"))
    if not run or not db.exists("research_task", project_id=db.project_id, task_id=run["task_id"], layout="isolated"):
        return None
    account = db.one("platform_account", source_type="LIVE", columns=("origin", "account_namespace"))
    unit = db.one("simulation_intent", research_id=rid, unit_id=result["unit_id"], status="READ_BACK",
                  readback_id=result["readback_id"])
    if not account or not unit or not _verified_native(db, run, unit, result):
        return None
    batch = db.one("research_batch", research_id=rid, batch_id=unit["batch_id"], status="completed")
    proof = db.one("research_evidence", project_id=db.project_id, evidence_id=result["readback_id"], kind="readback")
    if not batch or not batch["native_run_id"] or not proof:
        return None
    position = result["member_no"] - 1
    group = unit_group(db, unit)
    payload = group["members"][position]["payload"]
    scope = {k: unit[k] for k in ("region", "delay", "universe")}
    return wire(dict(
        workflow=run["workflow"], task_id=run["task_id"], research_id=rid, batch_id=batch["batch_id"],
        run_id=batch["native_run_id"], result_id=target, alpha_id=result["alpha_id"],
        source_alpha_id=run["source_alpha_id"], scope=scope,
        definition={k: v for k, v in payload.items() if k not in ("type", "settings")},
        metrics=db.doc(result["readback_id"])["members"][position]["metrics"],
        effective_settings=group["settings"], observed_at=result["verified_at"], receipt_sha256=proof["bytes_sha"],
        readback_id=proof["evidence_id"], request_sha256=unit["request_sha"], origin=account["origin"],
        account_namespace=account["account_namespace"], qualification_authority=False, causal_effect_proven=False,
        sample="IS"))


def _reviews(db, target):
    rows = db.rows("research_evidence", project_id=db.project_id, owner_kind="result", owner_id=target,
                   kind=("native_readback", "feedback_review"))
    return sorted(rows, key=lambda e: (-e["saved_at"].timestamp(), e["evidence_id"]))


def publish_advisory(db: Records, target, raw, key_digest):
    doc, sha = json.loads(raw), digest(raw)
    body = doc["body"]
    review = body["review"]
    proposal = review["proposal_sha256"]
    observation = advisory_observation(db, target)
    require(observation and body["feedback"] == observation and digest(encoded(observation)) == proposal
            and review["decision"] == "ACCEPT_AS_ADVISORY" and isinstance(review["note"], str) and review["note"].strip()
            and body["qualification_authority"] is False and doc["key"]["entity_id"] == proposal
            and doc["key"]["kind"] == "native_research_feedback"
            and doc["evidence"]["sha256"] == observation["receipt_sha256"])
    for evidence in _reviews(db, target):
        if evidence["kind"] == "native_readback":
            prior = db.require("data_profile", source_id=evidence["evidence_id"], kind="native_research_feedback")
            require(prior["profile_sha"] == sha and prior["key_sha"] == key_digest)
            return dict(profile_id=prior["profile_id"], sha256=sha, status="HISTORICAL")
        require(db.doc(evidence["evidence_id"])["decision"] != "REJECTED")
    source_id = db.proof("result", target, "advisory", "native_readback", observation, observation["readback_id"],
                         observation["receipt_sha256"], proposal, scope=dict(observation["scope"], instrument_type="EQUITY"))
    source = db.require("research_evidence", evidence_id=source_id)
    profile = store_profile(db, key_digest, raw, source, proposal, "native_readback_v1", status="HISTORICAL")
    require(profile["source_id"] == source_id)
    approval = db.proof("profile", profile["profile_id"], "approval", "profile_approval", review,
                        profile["body_id"], sha, metadata={"mode": "MANUAL"})
    verdict, _ = publish_profile(db, profile, None, "MANUAL", approval)
    require(verdict == "PUBLISHED", "40001")
    return dict(profile_id=profile["profile_id"], sha256=sha, status="HISTORICAL")


def _matches(db, run, batch, source, profile):
    feedback = profile["content"]["feedback"]
    origin = feedback["research_id"]
    if (feedback["workflow"] != run["workflow"] or feedback.get("source_alpha_id") != run["source_alpha_id"]
            or origin == run["research_id"] or not profile_scope_matches(db, profile, source, run["workflow"])):
        return False
    if run["workflow"] == "optimization" and not db.exists(
            "research_batch", research_id=origin, batch_id=feedback["batch_id"], properties_sha=batch["properties_sha"]):
        return False
    return (db.exists("visible_run", project_id=db.project_id, research_id=origin)
            and db.exists("research_evidence", project_id=db.project_id, evidence_id=profile["source_id"])
            and db.exists("profile_publication", profile_id=profile["profile_id"], decision="PUBLISHED", mode="MANUAL"))


def consume_advisories(db: Records, run, batch):
    """Freeze matching approved notes for a dispatched native batch before generation."""
    accepted, refs = [], []
    source_id = batch["pool_id"] or batch["inputs_id"]
    if batch["status"] == "running" and source_id:
        source = db.require("research_evidence", project_id=db.project_id, evidence_id=source_id)
        profiles = db.rows("data_profile", kind="native_research_feedback", status="HISTORICAL", region=source["region"])
        selected = []
        for profile in sorted(profiles, key=lambda row: (-row["created_at"].timestamp(), row["profile_id"])):
            if not _matches(db, run, batch, source, profile):
                continue
            selected.append(profile)
            accepted.append(dict(sha256=profile["profile_sha"], advisory_only=True, qualification_authority=False,
                                 observation=profile["content"]["feedback"]))
            if len(accepted) == 8:
                break
        refs = consume_profiles(db, run, batch, selected, source)
    return dict(advisory_feedback=accepted, knowledge_sources=refs)


def _generation(db, batch):
    return db.one("research_evidence", project_id=db.project_id, owner_kind="batch", owner_id=batch["batch_id"],
                  usage_key="native-generation", parent_id=batch["inputs_id"])


def _baseline(db, flow, previous, generation, payload):
    if flow == "optimization":
        evidence = db.doc(previous["inputs_id"])["inputs"]["evidence"]
        return dict(source_snapshot_id=previous["source_snapshot_id"],
                    metrics=(evidence.get("source_diagnosis") or {}).get("metrics"))
    prior = db.doc(generation["evidence_id"]).get("prior_super_findings")
    if prior and prior["payload"]["settings"] == payload["settings"]:
        return dict(readback_id=prior["readback_id"], metrics=prior["metrics"])
    return {}


def _prior_findings(db, run, batch):
    rid, flow = run["research_id"], run["workflow"]
    previous = db.require("research_batch", research_id=rid, attempt_no=batch["attempt_no"] - 1,
                          status="completed", properties_sha=batch["properties_sha"])
    decision = previous["outcome"]["iteration_decision"]
    generation = _generation(db, previous)
    require(generation and decision["action"] == "continue")
    unit = db.require("simulation_intent", research_id=rid, batch_id=previous["batch_id"], kind=flow,
                      status="READ_BACK", member_count=1)
    result = db.require("alpha_result", project_id=db.project_id, research_id=rid, unit_id=unit["unit_id"],
                        readback_id=unit["readback_id"], member_no=1)
    require(_verified_native(db, run, unit, result))
    # A later reassessment cannot replace the review that authorized this next iteration.
    review = db.require("alpha_review", project_id=db.project_id, result_id=result["result_id"],
                        review_id=previous["outcome"]["review"])
    proof = db.require("research_evidence", project_id=db.project_id, evidence_id=result["readback_id"], kind="readback")
    payload = unit_group(db, unit)["members"][0]["payload"]
    metrics = db.doc(result["readback_id"])["members"][0]["metrics"]
    correlations = {"prod": review["prod_corr"], "self": review["self_corr"]}
    findings = dict(
        research_id=rid, batch_id=previous["batch_id"], iteration=previous["attempt_no"],
        result_id=result["result_id"], alpha_id=result["alpha_id"], review_id=review["review_id"],
        readback_id=result["readback_id"], receipt_sha256=proof["bytes_sha"], payload=payload, metrics=metrics,
        decision=decision, failures=(review["audit"].get("gate") or {}).get("failures"),
        preferred_failures=(review["audit"].get("preferred") or {}).get("failures"),
        correlations={k: v for k, v in correlations.items() if v is not None},
        qualification_authority=False, causal_effect_proven=False)
    baseline = _baseline(db, flow, previous, generation, payload)
    if isinstance(baseline.get("metrics"), dict) and baseline["metrics"]:
        original = baseline["metrics"]
        changes = {k: Decimal(str(metrics[k])) - Decimal(str(original[k])) for k in metrics.keys() & original.keys()
                   if metrics[k] is not None and original[k] is not None}
        findings.update(baseline=baseline, metric_deltas=changes or None)
    return wire(findings)


def native_evidence(db: Records, worker, bid):
    run = authorized_run(db, worker, "model", bid)
    batch = db.require("research_batch", research_id=run["research_id"], batch_id=bid, status="running")
    require(batch["native_run_id"] and run["workflow"] in ("super", "optimization"))
    require_batch_dispatch(db, run["research_id"], bid, worker["launch_id"])
    db.require("research_evidence", project_id=db.project_id, evidence_id=batch["inputs_id"],
               owner_kind="batch", owner_id=bid, kind="native_inputs")
    original = db.doc(batch["inputs_id"])
    generation = _generation(db, batch)
    if generation:
        saved = db.doc(generation["evidence_id"])
    else:
        require(not db.exists("profile_relation", batch_id=bid, relation="consumed_by")
                and not db.exists("model_call", batch_id=bid) and not db.exists("simulation_intent", batch_id=bid))
        saved = consume_advisories(db, run, batch)
        if batch["attempt_no"] > 1:
            saved["prior_" + run["workflow"] + "_findings"] = _prior_findings(db, run, batch)
        db.proof("batch", bid, "native-generation", "native_generation_input", saved, batch["inputs_id"])
    result = dict(original.get("inputs", {}).get("evidence", {}))
    result.update({k: v for k, v in saved.items() if k != "knowledge_sources"})
    if run["workflow"] == "optimization":
        result["frozen_source"] = original["source"]
    return result


def _native_review(db, target):
    reviews = _reviews(db, target)
    if not reviews:
        return "PENDING_REVIEW", None
    latest = reviews[0]
    if latest["kind"] == "native_readback":
        profile = db.require("data_profile", source_id=latest["evidence_id"], kind="native_research_feedback")
        return "HISTORICAL", profile["content"]["review"]["note"]
    doc = db.doc(latest["evidence_id"])
    return doc["decision"], doc["review_note"]


def feedback_page(db: Facts, after_source, after_id, size):
    limit = min(size, 51)
    require(limit >= 0)
    if not limit:
        return []
    project = db.project_id
    runs = db.rows("visible_run", project_id=project, columns=("research_id", "workflow", "task_id"))
    index = {r["research_id"]: r for r in runs}
    page = []
    if after_source in (None, "native"):
        native = [r["research_id"] for r in runs if r["workflow"] in ("optimization", "super")]
        results = db.rows("alpha_result", project_id=project, research_id=native, columns=("result_id",))
        for target in sorted(x["result_id"] for x in results):
            if after_source and target <= after_id:
                continue
            observation = advisory_observation(db, target)
            if observation:
                status, note = _native_review(db, target)
                page.append(dict(source="native", id=target, task_id=observation["task_id"], batch_id=observation["batch_id"],
                                 workflow=observation["workflow"], digest=None, observation=observation,
                                 status=status, review_note=note))
                if len(page) == limit:
                    return page
    rows = db.rows("research_item", research_id=list(index), kind="feedback")
    for item in sorted(rows, key=lambda i: i["item_id"]):
        if after_source == "regular" and item["item_id"] <= after_id:
            continue
        run = index[item["research_id"]]
        review = db.doc(item["output_id"]) if item["output_id"] else {}
        page.append(dict(source="regular", id=item["item_id"], task_id=run["task_id"], batch_id=item["batch_id"],
                         workflow=run["workflow"], digest=item["position_key"], observation=db.doc(item["input_id"]),
                         status=item["status"], review_note=review.get("reason")))
        if len(page) == limit:
            break
    return page


def feedback_decision(db: Records, target, doc):
    observation = advisory_observation(db, target)
    require(observation and doc.get("receipt") == observation["receipt_sha256"]
            and doc.get("decision") in ("NEEDS_EVIDENCE", "REJECTED")
            and isinstance(doc.get("review_note"), str) and doc["review_note"].strip(), "40001")
    reviews = _reviews(db, target)
    result = dict(status=doc["decision"], result_id=target)
    if reviews and db.doc(reviews[0]["evidence_id"]) == doc:
        return result
    for review in reviews:
        require(review["kind"] != "native_readback" and db.doc(review["evidence_id"])["decision"] != "REJECTED", "40001")
    db.proof("result", target, str(uuid4()), "feedback_review", doc,
             observation["readback_id"], observation["receipt_sha256"])
    return result
