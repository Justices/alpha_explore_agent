"""Execute only frozen work items and commit publication and checkpoint together."""

import json
import re
from uuid import uuid4

from alpha_research.domain.profile_build import FAILURES, RECEIPT_STATES, STAGE_KINDS

from .access import authorized_run
from .batch_facts import require_batch_dispatch
from .common import Facts, Records, digest, encoded, require
from .discovery import discovery_proposal, freeze_discovery_report, publish_research_objects
from .profile_state import (
    DISCOVERY_STAGES, EXPANDABLE_STAGES, UNSETTLED_CALLS, discovery_outcome, expansion_for,
    profile_dependency_ready, profile_outcome,
)
from .publications import (
    consume_profiles, current_field_profiles, publication_basis, publish_profile, require_predecessor, store_profile, visible_versions,
)

_SPEC_FIELDS = ("position_key", "stage", "target_id", "packet_no", "action", "input_id", "input_sha",
                "item_sha", "profile_key_sha", "expected_sha")
_INPUT_FIELDS = ("source_sha", "bytes_sha", "contract", "kind", "instrument_type", "region", "delay", "universe",
                 "dataset_id", "selection_mode", "query_sha", "canonical_sha", "definition_sha", "source_count", "member_count")
_MEMBER_FIELDS = ("member_pos", "source_ordinal", "member_key", "definition_sha")
_BLOCKING = FAILURES | {"UNKNOWN", "CONFLICT", "BUDGET_PENDING"}


def _view(item):
    return dict(item["details"], state=item["status"], item_id=item["item_id"], action=item["action"],
                expected=item["expected_sha"], revision=item["revision"], position_key=item["position_key"])


def profile_progress(db: Facts, tid, pos):
    run = db.one("visible_run", project_id=db.project_id, task_id=tid, mode="profile")
    if not run:
        return {}
    if pos is None:
        return profile_outcome(db, tid)
    item = db.one("research_item", research_id=run["research_id"], position_key=pos, kind="profile")
    if not item:
        return {}
    proposal = None
    if item["status"] == "PROPOSAL_READY" and item["stage"] in DISCOVERY_STAGES:
        proposal = db.raw(discovery_proposal(db, item)["evidence_id"]).decode("utf-8")
    return dict(_view(item), has_call=db.exists("model_call", item_id=item["item_id"]), proposal=proposal)


def reusable_profile_input(db, profile, spec):
    original = db.require("research_evidence", evidence_id=profile["source_id"], columns=_INPUT_FIELDS)
    frozen = db.require("research_evidence", evidence_id=spec["input_id"], columns=_INPUT_FIELDS)
    if original["kind"] not in ("fields", "datasets") or original != frozen:
        return False
    if spec["stage"] not in ("dataset_taxonomy", "field_taxonomy"):
        contract = profile["content"].get("model_contract_sha256")
        if (profile["input_sha"] != spec["input_sha"] or not isinstance(contract, str)
                or not re.fullmatch("[0-9a-f]{64}", contract) or contract != spec.get("model_contract_sha256")):
            return False
    if profile["source_id"] == spec["input_id"]:
        return True

    def members(ref):
        rows = db.rows("evidence_member", evidence_id=ref, columns=_MEMBER_FIELDS)
        return sorted(rows, key=lambda m: m["member_pos"])

    return members(profile["source_id"]) == members(spec["input_id"])


def _find_spec(db, run, plan, pos):
    manifest = db.doc(plan["manifest_id"])
    matches = [s for s in manifest["items"] if s["position_key"] == pos]
    if matches:
        require(len(matches) == 1)
        return matches[0], None, None
    parents = db.rows("research_item", research_id=run["research_id"], kind="profile", stage=EXPANDABLE_STAGES)
    expansions = db.rows("research_evidence", project_id=db.project_id, kind="profile_expansion", owner_kind="item",
                         owner_id=[p["item_id"] for p in parents])
    for evidence in expansions:
        for spec in db.doc(evidence["evidence_id"])["items"]:
            if spec["position_key"] == pos:
                matches.append((spec, evidence))
    require(len(matches) == 1)
    spec, expansion = matches[0]
    parent = next(p for p in parents if p["item_id"] == expansion["owner_id"])
    require(profile_dependency_ready(db, parent) and parent["position_key"] == spec["depends_on"][0]
            and parent["stage"] == ("research_directions" if spec["stage"] == "research_patterns" else "field_taxonomy")
            and parent["target_id"] == spec["target_id"] and parent["input_id"] == spec["input_id"]
            and parent["plan_sha"] == plan["plan_sha"] and expansion_for(db, db.project_id, parent) == expansion)
    return spec, parent["item_id"], expansion["evidence_id"]


def _create_item(db, run, plan, pos):
    spec, parent, expansion = _find_spec(db, run, plan, pos)
    stage, rid = spec["stage"], run["research_id"]
    require(run["mode"] == "profile" and (run["workflow"] == "research_cognition") == (stage in DISCOVERY_STAGES)
            and (stage != "research_patterns" or expansion) and (stage != "research_directions" or not expansion)
            and db.exists("plan_target", project_id=db.project_id, plan_id=run["plan_id"],
                          target_id=spec["target_id"], input_id=spec["input_id"]))
    if spec["action"] in ("REUSE", "REBIND", "RECLASSIFY"):
        prior = db.require("data_profile", key_sha=spec["profile_key_sha"], profile_sha=spec["expected_sha"])
        require(db.exists("profile_publication", profile_id=prior["profile_id"], decision="PUBLISHED")
                and db.exists("research_evidence", project_id=db.project_id, evidence_id=prior["body_id"]))
        if spec["action"] == "REUSE":
            require(reusable_profile_input(db, prior, spec))
    # Only link to existing positions in this run. New edges can never point back to this new item.
    deps = spec.get("depends_on", [])
    require(isinstance(deps, list) and len(deps) == len(set(deps)) and pos not in deps)
    existing = db.rows("research_item", research_id=rid, kind="profile", position_key=deps) if deps else []
    item = db.insert("research_item", item_id=str(uuid4()), research_id=rid, kind="profile", status="PENDING",
                     revision=1, details={}, updated_at=db.now(), parent_id=parent, expansion_id=expansion,
                     plan_sha=plan["plan_sha"], **{k: spec[k] for k in _SPEC_FIELDS})
    for dep in existing:
        db.insert("item_dependency", research_id=rid, item_id=item["item_id"], depends_on=dep["item_id"])
    return item


def _frozen_spec(db, plan, item):
    manifest = db.doc(item["expansion_id"] or plan["manifest_id"])
    matches = [s for s in manifest["items"] if s["position_key"] == item["position_key"]]
    require(len(matches) == 1 and item["plan_sha"] == plan["plan_sha"]
            and all(matches[0][k] == item[k] for k in _SPEC_FIELDS))
    return matches[0]


def _require_dependencies(db, plan, item, target):
    expected = _frozen_spec(db, plan, item).get("depends_on", [])
    links = db.rows("item_dependency", item_id=item["item_id"])
    deps = db.rows("research_item", research_id=item["research_id"], kind="profile",
                   item_id=[link["depends_on"] for link in links]) if links else []
    require(len(expected) == len(links) and sorted(expected) == sorted(d["position_key"] for d in deps))
    if target == "BLOCKED":
        require(any(d["status"] in _BLOCKING or (d["output_id"] and not profile_dependency_ready(db, d)) for d in deps))
    else:
        require(all(profile_dependency_ready(db, d) for d in deps))


def _transition(db, plan, item, target):
    current, action = item["status"], item["action"]
    calls = dict(research_id=item["research_id"], item_id=item["item_id"])
    if target == "FAILED":
        require(current in ("PENDING", "BUDGET_PENDING", "INPUT_FROZEN", "DECISION_RECORDED", "PROPOSAL_READY")
                and not db.exists("model_call", status=UNSETTLED_CALLS, **calls))
    elif current == "PENDING":
        if target == "UNAVAILABLE":
            require(action == "UNAVAILABLE")
        else:
            require(target == "BLOCKED" or target == "BUDGET_PENDING" and action == "BUILD"
                    or target == "INPUT_FROZEN" and action != "UNAVAILABLE")
            _require_dependencies(db, plan, item, target)
    elif current == "INPUT_FROZEN" and action == "BUILD":
        require(target == "DECISION_RECORDED" and any(c["response_id"] and c["audit_id"]
                for c in db.rows("model_call", status="OK", **calls)))
    else:
        require(target == "PROPOSAL_READY" and (current == "DECISION_RECORDED"
                                               or current == "INPUT_FROZEN" and action != "BUILD"))


def profile_step(db: Records, worker, pos, doc):
    run = authorized_run(db, worker, "model")
    plan = db.require("research_plan", project_id=db.project_id, plan_id=run["plan_id"], profile_task_id=run["task_id"])
    item = db.one("research_item", research_id=run["research_id"], position_key=pos, kind="profile")
    if not item:
        item = _create_item(db, run, plan, pos)
    if doc is None:
        return _view(item)
    require(doc["previous"] == item["status"] and doc["revision"] == item["revision"], "40001")
    target, change = doc["state"], dict(doc["values"])
    require(not {"receipt", "expected_publication"}.intersection(change))
    _transition(db, plan, item, target)
    sha = item["proposal_sha"]
    if target == "PROPOSAL_READY":
        sha = change["proposal_sha256"]
        require(sha and (item["action"] != "REUSE" or sha == item["expected_sha"]))
        if item["stage"] in DISCOVERY_STAGES:
            freeze_discovery_report(db, item, change.pop("proposal").encode("utf-8"), sha)
    else:
        require("proposal_sha256" not in change)
    require("proposal" not in change)
    if target in FAILURES or target == "BUDGET_PENDING":
        require(isinstance(change.get("reason"), str) and change["reason"].strip())
    updated = db.update("research_item", item, status=target, revision=item["revision"] + 1, proposal_sha=sha,
                        reason_code=change.get("reason"), details={**item["details"], **change}, updated_at=db.now())
    return _view(updated)


def profile_expand(db: Records, worker, pos, doc):
    run = authorized_run(db, worker, "model")
    item = db.require("research_item", research_id=run["research_id"], kind="profile", position_key=pos)
    if doc is not None:
        require(profile_dependency_ready(db, item))
    saved = expansion_for(db, db.project_id, item)
    if saved or doc is None:
        return db.doc(saved["evidence_id"]) if saved else {}
    plan = db.require("research_plan", project_id=db.project_id, plan_id=run["plan_id"],
                      profile_task_id=run["task_id"], plan_sha=item["plan_sha"])
    require(item["stage"] in EXPANDABLE_STAGES and isinstance(doc["items"], list)
            and any(s["depends_on"] == pos and s["target_id"] == item["target_id"]
                    for s in db.doc(plan["manifest_id"]).get("expansions", [])))
    expected_stage = "research_patterns" if item["stage"] == "research_directions" else "family_semantics"
    for spec in doc["items"]:
        require(spec["stage"] == expected_stage and spec["target_id"] == item["target_id"]
                and spec["input_id"] == item["input_id"] and spec["depends_on"][0] == pos)
    db.proof("item", item["item_id"], "expansion", "profile_expansion", doc,
             item["output_id"], item["proposal_sha"], item["plan_sha"])
    return doc


def _check_predecessor(db, item, spec):
    key_sha, expected = item["profile_key_sha"], item["expected_sha"]
    basis = publication_basis(db, key_sha)
    require(basis["status"] != "RESTRICTED", "40001")
    if expected is not None and basis.get("sha256") == expected:
        if "expected_publication" in spec:
            require(spec["expected_publication"] == basis["publication_no"], "40001")
        else:
            require_predecessor(db, key_sha, expected)


def _publish_version(db, item, source, key, raw, body):
    call_id = rebound = None
    if item["action"] == "BUILD":
        lineage = body.get("lineage") or body["discovery"]["lineage"]
        call_id = lineage["call_id"]
        call = db.require("model_call", research_id=item["research_id"], item_id=item["item_id"],
                          status="OK", call_id=call_id)
        require(call["response_id"] and call["audit_id"])
    if item["action"] == "REBIND":
        prior = db.require("data_profile", key_sha=item["profile_key_sha"], profile_sha=item["expected_sha"])
        rebound = prior["profile_id"]
    stage = item["stage"]
    require(key["kind"] in STAGE_KINDS.get(stage, (stage,)) and digest(encoded(key)) == item["profile_key_sha"])
    version = store_profile(db, item["profile_key_sha"], raw, source, item["input_sha"],
                            body.get("contract", "classification_v2"), status=body.get("evaluation", "PROPOSED"),
                            call_id=call_id, item_id=item["item_id"], rebound_from=rebound, reuse=item["action"] == "REUSE")
    require(item["action"] == "REUSE" or version["source_id"] == item["input_id"])
    return version, call_id


def profile_publish(db: Records, worker, key_sha, raw):
    run = authorized_run(db, worker, "model")
    sha, record = digest(raw), json.loads(raw)
    item = db.require("research_item", research_id=run["research_id"], kind="profile",
                      profile_key_sha=key_sha, proposal_sha=sha)
    if item["output_id"]:
        return db.doc(item["output_id"])
    require(item["status"] == "PROPOSAL_READY")
    plan = db.require("research_plan", project_id=db.project_id, plan_id=run["plan_id"], profile_task_id=run["task_id"])
    spec = _frozen_spec(db, plan, item)
    source = db.require("research_evidence", project_id=db.project_id, evidence_id=item["input_id"],
                        source_sha=record["evidence"]["sha256"])
    _check_predecessor(db, item, spec)
    body, key = record["body"], record["key"]
    version, call_id = _publish_version(db, item, source, key, raw, body)
    verdict, seq = publish_profile(db, version, item["expected_sha"])
    receipt = dict(sha256=sha, key_sha=key_sha, publication_no=seq, status=verdict, profile_id=version["profile_id"])
    unknown = body.get("evaluation") == "UNKNOWN"
    if item["stage"] in DISCOVERY_STAGES:
        require(run["workflow"] == "research_cognition" and call_id and key["entity_id"] == run["task_id"])
        children = publish_research_objects(db, item, source, call_id, raw, verdict)
        receipt.update(publications=children, **discovery_outcome(verdict, children, unknown))
    proof = db.proof("item", item["item_id"], "receipt", "profile_receipt", receipt, item["input_id"], item["item_sha"])
    state = "UNKNOWN" if unknown and verdict != "CONFLICT" else RECEIPT_STATES[verdict]
    details = dict(item["details"], receipt=receipt, coverage=body.get("classified_profiles", {}).get("coverage"))
    db.update("research_item", item, status=state, revision=item["revision"] + 1, updated_at=db.now(),
              output_id=proof, publication_no=seq, details=details)
    return receipt


def profile_usage(db: Facts, worker):
    run = authorized_run(db, worker, "model")
    usage = db.rows("model_usage", research_id=run["research_id"])
    reported = [r["effective_in"] + r["effective_out"] for r in usage
                if r["effective_in"] is not None and r["effective_out"] is not None]
    return dict(attempts=len(usage), reported_tokens=sum(reported), blocked=any(r["status"] in UNSETTLED_CALLS for r in usage),
                unknown_usage_attempts=len(usage) - len(reported))


def consume_fields(db: Records, worker, bid):
    run = authorized_run(db, worker, "model", bid)
    require_batch_dispatch(db, run["research_id"], bid, worker["launch_id"])
    batch = db.require("research_batch", research_id=run["research_id"], batch_id=bid)
    accepted, refs = {}, []
    if batch["status"] != "running" or not batch["pool_id"]:
        return dict(evidence=accepted, knowledge_sources=refs)
    pool = db.require("research_evidence", project_id=db.project_id, evidence_id=batch["pool_id"])
    members = db.rows("evidence_member", evidence_id=pool["evidence_id"])
    current = current_field_profiles(db, dataset_id=pool["dataset_id"], delay=pool["delay"], region=pool["region"],
                      universe=pool["universe"], field_id=[m["member_key"] for m in members])
    matches = {(c["field_id"], c["definition_sha"]): c["profile_id"] for c in current
               if c["catalog_fresh"] and c["profile_state"] == "PROPOSED" and c["source_sha"] == pool["source_sha"]}
    visible = visible_versions(db, db.rows("data_profile", profile_id=set(matches.values())))
    selected = [visible[pid] for member in sorted(members, key=lambda m: m["member_pos"])
                if (pid := matches.get((member["member_key"], member["definition_sha"]))) in visible]
    db.prefetch(p["body_id"] for p in selected)
    sources = consume_profiles(db, run, batch, selected, pool)
    for profile, source in zip(selected, sources, strict=True):
        refs.append(dict(source, entity_id=profile["entity_id"]))
        accepted[profile["entity_id"]] = db.doc(profile["body_id"])
    return dict(evidence=accepted, knowledge_sources=refs)
