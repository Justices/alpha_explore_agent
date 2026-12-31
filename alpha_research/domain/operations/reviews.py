"""Immutable qualification rounds, evidence freshness and task goal projections."""

import json
from collections import Counter
from math import isfinite
from operator import itemgetter

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

from .access import recovery_step_permitted
from .task_facts import visible_run, visible_runs
from .common import Facts, Records, digest, encoded, instant, require
from .simulation_facts import case_results, unit_group


_ASSESSMENT = (
    "candidate_id", "source_ref", "candidate_ref", "review_batch_id", "candidate_status", "preferred_status",
    "policy_sha", "evidence_sha", "ra_fail_count", "prod_corr", "self_corr", "local_corr", "sharpe", "fitness",
    "turnover", "drawdown", "weight", "coverage", "ppa_eligible", "audit",
)
_PEER = ("peer_alpha_id", "status", "correlation", "reason_code", "decision_id")


def _case_basis(db, scopes):
    bases = {}
    for scope, rows in case_results(db, scopes).items():
        # A new result with an existing Alpha identity also invalidates the case.
        identities = sorted((r["result_id"], r["readback_id"], r["alpha_id"]) for r in rows)
        bases[scope] = ({r["alpha_id"] for r in rows}, digest(encoded(identities)) if identities else None)
    return bases


def review_cases(db: Facts, result_ids):
    """Map a case result to the full Alpha set (including itself) and its evidence version."""
    results = {r["result_id"]: r["unit_id"] for r in db.results.find(result_id=list(result_ids), project_id=db.project_id, columns=("result_id", "unit_id"),
    )}
    units = {r["unit_id"]: r["batch_id"] for r in db.intents.find(unit_id=list(results.values()), columns=("unit_id", "batch_id"),
    )}
    scopes = {r["batch_id"]: (r["research_id"], r["case_id"]) for r in db.batches.find(batch_id=set(units.values()), columns=("batch_id", "research_id", "case_id"),
    ) if r["case_id"]}
    cases = _case_basis(db, set(scopes.values()))
    return {target: cases[scopes[units[unit]]] for target, unit in results.items() if units[unit] in scopes}


def _current_review(db, alpha):
    ids = [r["result_id"] for r in db.results.find(project_id=db.project_id,
                                          alpha_id=alpha, columns=("result_id",))]
    reviews = db.reviews.find(project_id=db.project_id, result_id=ids,
                      columns=("review_id", "reviewed_at", "candidate_id", "review_no"))
    key = itemgetter("reviewed_at", "candidate_id", "review_no")
    latest = max(reviews, key=key, default=None)
    return min((h["review_id"] for h in reviews if key(h) == key(latest)), default=None)


def review_expectation(db: Facts, target):
    result = db.results.get(result_id=target, project_id=db.project_id)
    if not result:
        return None
    run = visible_run(db, research_id=result["research_id"], project_id=db.project_id)
    unit = db.intents.require(unit_id=result["unit_id"])
    if (not run or unit["kind"] == "diagnostic" or unit["status"] != "READ_BACK"
            or (unit["effective_type"] == "REGULAR" and not result["tag_receipt_id"])):
        return None
    task = db.tasks.require(task_id=run["task_id"], project_id=db.project_id)
    launch = db.launches.get(task_id=task["task_id"], closed_at=None)
    if launch and (launch["status"] != "running" or launch["session_status"] != "running"
                   or launch["session_stop_at"] or task["stop_requested_at"]
                   or not recovery_step_permitted(db, launch, run["research_id"], "review",
                                                  unit["unit_id"], result["member_no"])):
        return None
    after = None
    if run["workflow"] == "optimization":
        branch = db.branches.get(batch_id=unit["batch_id"], branch_id=unit["branch_id"])
        if not branch or not branch["aftercheck_id"]:
            return None
        after = branch["aftercheck_id"]
    previous = max(db.reviews.find(result_id=target, columns=("review_no", "review_id")),
                   key=lambda h: h["review_no"], default={})
    peers = version = None
    case = db.batches.require(batch_id=unit["batch_id"], columns=("case_id",))["case_id"]
    if case:
        scope = (unit["research_id"], case)
        identities, version = _case_basis(db, [scope])[scope]
        peers = sorted(identities - {result["alpha_id"]})
    return {
        "previous": previous.get("review_id"), "current": _current_review(db, result["alpha_id"]),
        "readback_id": result["readback_id"], "tag_receipt_id": result["tag_receipt_id"], "peers": peers,
        "case_version": version, "workflow": run["workflow"], "source_after": after,
        "member_no": result["member_no"], "result_id": target, "group_sha": unit["group_sha"],
        "task_revision": task["revision"], "launch_id": launch["launch_id"] if launch else None,
        "ppa": run["workflow"] == "regular" and bool(run["ppa"]),
    }


def canonical_review_peers(peers):
    require(isinstance(peers, list))
    normalized = []
    for peer in peers:
        require(isinstance(peer, dict) and peer.keys() <= set(_PEER))
        require(isinstance(peer.get("peer_alpha_id"), str) and peer["peer_alpha_id"].strip())
        require(peer.get("status") in ("MEASURED", "PENDING", "EXCLUDED"))
        correlation = peer.get("correlation")
        require((peer["status"] == "MEASURED") == (correlation is not None))
        if correlation is not None:
            require(type(correlation) in (int, float) and abs(correlation) <= 1)
        else:
            require(peer.get("reason_code") is not None)
        for key in ("reason_code", "decision_id"):
            require(peer.get(key) is None or isinstance(peer[key], str))
        normalized.append({k: peer.get(k) for k in _PEER})
    require(len(normalized) == len({p["peer_alpha_id"] for p in normalized}))
    return sorted(normalized, key=lambda p: p["peer_alpha_id"])


def _verify_collection(db, doc, result, identity, account, now):
    target = result["result_id"]
    basis = review_expectation(db, target)
    assessment = doc["assessment"]
    evidence = doc["evidence"]
    refs = evidence["evidence_refs"]
    require(basis and dict(basis, policy_sha=assessment["policy_sha"]) == doc["basis"], "OPERATION_CONFLICT")
    require(assessment["candidate_ref"] == target and assessment["source_ref"] == result["readback_id"], "OPERATION_CONFLICT")
    keys = dict(result_id=target, readback_id=result["readback_id"], review_id=identity,
                workflow=doc["workflow"], account_namespace=account["account_namespace"])
    require(all(refs.get(k) == v for k, v in keys.items()), "OPERATION_CONFLICT")
    require(basis["ppa"] is (evidence.get("ppa") or {}).get("enabled", False), "OPERATION_CONFLICT")
    require(refs.get("started_at"), "OPERATION_CONFLICT")
    started = instant(refs["started_at"])
    checked = instant(refs["checked_at"]) if refs.get("checked_at") is not None else None
    expiry = instant(doc["valid_until"]) if doc.get("valid_until") is not None else None
    require(result["verified_at"] <= started <= now and (checked is None or started <= checked <= now)
            and (expiry is None or (checked and expiry > now)), "OPERATION_CONFLICT")
    if checked or assessment["candidate_status"] == "CANDIDATE":
        details, snapshots = evidence.get("details"), refs.get("snapshots")
        require(details and details.get("id") == result["alpha_id"] and snapshots
                and snapshots[0].get("details") == details, "OPERATION_CONFLICT")
        if result["tag_receipt_id"]:
            tags = details.get("tags")
            require(isinstance(tags, list) and set(tags).issuperset(db.doc(result["tag_receipt_id"])["requested"]), "OPERATION_CONFLICT")
    if basis["previous"] and basis["launch_id"]:
        require(not db.launches.exists(launch_id=basis["launch_id"], command_kind=("batch", "prestudy")), "OPERATION_CONFLICT")
    if basis["current"]:
        current = db.reviews.require(review_id=basis["current"], columns=("reviewed_at",))
        require(current["reviewed_at"] <= started, "OPERATION_CONFLICT")
    return basis


def _review_origin(db, unit, result, assessment, basis, now):
    if basis["source_after"]:
        branch = db.branches.require(branch_id=unit["branch_id"], batch_id=unit["batch_id"])
        after = db.evidence.require(evidence_id=basis["source_after"], project_id=db.project_id,
                           kind="source_after", owner_kind="branch", owner_id=unit["branch_id"],
                           parent_id=unit["readback_id"], source_sha=branch["candidate_sha"])
        require(after["observed_at"] <= now)
    if assessment.get("review_batch_id"):
        batch = db.batches.require(batch_id=assessment["review_batch_id"])
        require(visible_run(db, research_id=batch["research_id"], project_id=db.project_id))
    if not basis["previous"]:
        return 1
    previous = db.reviews.require(result_id=result["result_id"], review_id=basis["previous"])
    require(previous["reviewed_at"] < now and all(
        previous[k] == assessment[k] for k in ("candidate_id", "source_ref", "candidate_ref")
    ))
    return previous["review_no"] + 1


def _validate_assessment(db, row, peers, alpha):
    status, preferred = row["candidate_status"], row["preferred_status"]
    require(status and status != "UNREVIEWED")
    if status == "CANDIDATE":
        require(preferred in ("PREFERRED", "NOT_PREFERRED", "PENDING_PREFERRED")
                and row["ra_fail_count"] == 0 and row["prod_corr"] is not None and row["self_corr"] is not None)
    elif status == "EVALUATION_PENDING":
        require(preferred == "PENDING_PREFERRED")
    else:
        require(preferred == "NOT_CANDIDATE")
    for key in ("prod_corr", "self_corr", "local_corr"):
        value = row[key]
        require(value is None or (type(value) in (float, int) and isfinite(value) and abs(value) <= 1))
    audit = row["audit"]
    require(isinstance(audit, dict) and isinstance(audit.get("checks"), list) and isinstance(audit.get("preferred"), dict))
    require(not {"metrics", "candidate_status", "preferred_status", "policy_sha", "evidence_sha"} & audit.keys())
    require(not {"status", "policy_sha", "evidence_sha", "policy_sha256", "evidence_sha256",
                 "candidate_id", "alpha_id"} & audit["preferred"].keys())
    for peer in peers:
        require(peer["peer_alpha_id"] != alpha and (status != "CANDIDATE" or peer["status"] != "PENDING"))
        if peer["decision_id"] is not None:
            require(db.evidence.exists(project_id=db.project_id, evidence_id=peer["decision_id"],
                              kind="pairwise_decision", owner_id=row["review_id"]))


def _public(row):
    return {k: v for k, v in row.items() if k not in ("account_id", "project_id")}


def save_review(db: Records, target, identity, raw):
    doc = json.loads(raw)
    peers = canonical_review_peers(doc["peers"])
    result = db.results.require(result_id=target, project_id=db.project_id, alpha_id=doc["alpha_id"])
    account = db.accounts.require(source_type="LIVE", columns=("account_namespace",))
    require(visible_run(db, research_id=result["research_id"], project_id=db.project_id, workflow=doc["workflow"]))
    unit = db.intents.require(unit_id=result["unit_id"])
    require(unit["kind"] != "diagnostic" and (unit["effective_type"] != "REGULAR" or result["tag_receipt_id"]))
    original = db.reviews.get(review_id=identity)
    if original:
        require(original["result_id"] == target and db.doc(original["audit_id"])["request"] == doc)
        return _public(original)
    now = db.now()
    basis = _verify_collection(db, doc, result, identity, account, now)
    require(doc["payload"] == unit_group(db, unit)["members"][result["member_no"] - 1]["payload"])
    assessment = doc["assessment"]
    number = _review_origin(db, unit, result, assessment, basis, now)
    maximum = max((abs(peer["correlation"]) for peer in peers if peer["correlation"] is not None), default=None)
    row = {k: assessment.get(k) for k in _ASSESSMENT}
    row.update(project_id=db.project_id, result_id=target, review_id=identity, review_no=number,
               peer_count=len(peers), pairwise_max_abs=maximum)
    _validate_assessment(db, row, peers, result["alpha_id"])
    proof = dict(alpha_id=result["alpha_id"], reviewed_at=now, request=doc,
                 assessment=dict(row, account_id=db.account_id), peers=peers)
    audit = db.proof("review", identity, "assessment", "qualification", proof, result["readback_id"],
                     row["policy_sha"], row["evidence_sha"])
    saved = db.reviews.add(**row, audit_id=audit, reviewed_at=now)
    for peer in peers:
        db.peers.add(review_id=identity, **peer)
    if (doc.get("valid_until") and row["candidate_status"] != "EVALUATION_PENDING"
            and (doc["workflow"] != "regular" or basis["peers"] == [peer["peer_alpha_id"] for peer in peers])):
        db.proof("review", identity, "verified", "qualification_check",
                 dict(valid_until=doc["valid_until"], case_peers=basis["peers"], case_version=basis["case_version"]),
                 audit, row["policy_sha"], row["evidence_sha"])
    return _public(saved)


def _review_checks(db, judged, latest):
    by_id = {h["review_id"]: h for h in latest}
    if not by_id:
        return []
    proofs = db.evidence.find(project_id=db.project_id, owner_kind="review", owner_id=list(by_id),
                     usage_key="verified", kind="qualification_check")
    db.prefetch(e["evidence_id"] for e in proofs)
    pending, checks = [], []
    for proof in proofs:
        row = by_id[proof["owner_id"]]
        if (proof["parent_id"] != row["audit_id"] or proof["source_sha"] != row["policy_sha"]
                or proof["canonical_sha"] != row["evidence_sha"]):
            continue
        doc = db.doc(proof["evidence_id"])
        expiry = instant(doc["valid_until"])
        if expiry <= judged:
            continue
        check = dict(review_id=row["review_id"], evidence_sha=row["evidence_sha"], verified=True, valid_until=expiry)
        if row["workflow"] == "regular":
            pending.append((row, doc, check))
        else:
            checks.append(check)
    if not pending:
        return checks
    cases = review_cases(db, (row["result_id"] for row, _, _ in pending))
    for row, doc, check in pending:
        peers, version = cases.get(row["result_id"], (set(), None))
        if (version and doc.get("case_version") == version
                and doc.get("case_peers") == sorted(peers - {row["alpha_id"]})):
            checks.append(check)
    return checks


def _head_review_ids(db: Facts):
    """Rank the whole project before visibility or caller filters can revive an older review."""
    rank = itemgetter("reviewed_at", "candidate_id", "review_no")
    heads = {}
    for row in db.review_history.find(project_id=db.project_id, columns=(
            "alpha_id", "review_id", "reviewed_at", "candidate_id", "review_no")):
        head = heads.get(row["alpha_id"])
        if (not head or rank(row) > rank(head)
                or (rank(row) == rank(head) and row["review_id"] < head["review_id"])):
            heads[row["alpha_id"]] = row
    return {r["review_id"] for r in heads.values()}


def assessments(db: Facts, *, latest=False, columns=None, **filters):
    """Return only live, read-back research in the current project's visible runs."""
    if latest:
        heads = _head_review_ids(db)
        if "review_id" in filters:
            selected = filters.pop("review_id")
            heads.intersection_update([selected] if isinstance(selected, str) else selected)
        if not heads:
            return []
        filters["review_id"] = heads
    fields = tuple(dict.fromkeys(("research_id", *columns))) if columns else None
    rows = db.review_history.find(project_id=db.project_id, columns=fields,
                   source_type="LIVE", intent_status="READ_BACK", intent_kind=("regular", "super", "optimization"),
                   **filters)
    if not rows:
        return []
    runs = {r["research_id"] for r in visible_runs(
        db, project_id=db.project_id, research_id={r["research_id"] for r in rows}, columns=("research_id",))}
    return [{k: r[k] for k in columns} if columns else r for r in rows if r["research_id"] in runs]


def review_checks_at(db: Facts, judged_at, *, latest=None):
    if latest is None:
        latest = assessments(db, latest=True)
    return _review_checks(db, instant(judged_at), latest)


def review_policy(policy, workflow):
    if isinstance(policy, str) and policy.startswith("{"):
        policy = json.loads(policy)
    return policy.get(workflow) if isinstance(policy, dict) else policy


def _valid_checks(checks, judged):
    copies = Counter(entry.get("review_id") for entry in checks)
    return {entry["review_id"]: entry for entry in checks
            if entry.get("review_id") and copies[entry["review_id"]] == 1 and entry.get("verified") is True
            and entry.get("valid_until") and instant(entry["valid_until"]) > judged}


def _effective(latest, policy, checks):
    result = []
    for row in latest:
        desired = review_policy(policy, row["workflow"])
        check = checks.get(row["review_id"], {})
        if desired is None:
            status = "EVIDENCE_PENDING"
        elif desired != row["policy_sha"]:
            status = "POLICY_STALE"
        elif check.get("evidence_sha") != row["evidence_sha"]:
            status = "EVIDENCE_PENDING"
        else:
            status = row["candidate_status"]
        preferred = row["preferred_status"] if status in ("CANDIDATE", "EVALUATION_PENDING") else "NOT_CANDIDATE"
        result.append({
            **{k: row[k] for k in ("alpha_id", "result_id", "review_id", "reviewed_at", "sharpe", "prod_corr", "self_corr")},
            "candidate_status": status, "preferred_status": preferred,
        })
    return result


def effective_assessments(db: Facts, policy):
    latest = assessments(db, latest=True)
    now = db.now()
    return _effective(latest, policy, _valid_checks(_review_checks(db, now, latest), now))


def review_basis(db: Facts, target, identity, policy):
    expected = review_expectation(db, target)
    require(expected)
    original = db.reviews.get(project_id=db.project_id, result_id=target, review_id=identity)
    effective = None
    if original:
        latest = assessments(db, latest=True, review_id=identity)
        now = db.now()
        current = _effective(latest, policy, _valid_checks(_review_checks(db, now, latest), now))
        effective = (dict(candidate_status=current[0]["candidate_status"], preferred_status=current[0]["preferred_status"])
                     if current else dict(candidate_status="SUPERSEDED", preferred_status="NOT_CANDIDATE"))
    return dict(basis=dict(expected, policy_sha=review_policy(policy, expected["workflow"])),
                original=_public(original) if original else None, effective=effective)


def current_assessments(db: Facts, policy, checks, pool, skip_rows, take_rows):
    require(skip_rows >= 0 and 1 <= take_rows <= 100 and pool in ("all", "candidate", "preferred")
            and (checks is None or isinstance(checks, list)), "CATALOG_REJECTED")
    now = db.now()
    latest = assessments(db, latest=True)
    verified = _valid_checks(_review_checks(db, now, latest), now)
    if checks is not None:
        # Supplied verification can shorten the lifetime, never revive or replace a stored proof.
        supplied = _valid_checks(checks, now)
        verified = {key: value for key, value in verified.items()
                    if supplied.get(key, {}).get("evidence_sha") == value["evidence_sha"]}
    rows = _effective(latest, policy, verified)
    if pool != "all":
        rows = [r for r in rows if r["candidate_status"] == "CANDIDATE"
                and (pool == "candidate" or r["preferred_status"] == "PREFERRED")]
    rows.sort(key=lambda r: r["review_id"])
    rows.sort(key=lambda r: r["reviewed_at"], reverse=True)
    return rows[skip_rows:skip_rows + take_rows]


def _formal_results(db, tid, root, goal):
    runs = {r["research_id"]: r for r in db.runs.find(project_id=db.project_id, task_id=tid)
            if r["research_id"] == root or (goal.get("include_optimizations") is True
                                            and r["parent_research_id"] == root and r["workflow"] == "optimization")}
    units = {u["unit_id"]: u for u in db.intents.find(research_id=list(runs), status="READ_BACK")
             if u["kind"] in ("regular", "super", "optimization") and u["kind"] == runs[u["research_id"]]["workflow"]}
    if not units:
        return {}
    checked = {b["branch_id"] for b in db.branches.find(research_id=list(runs)) if b["aftercheck_id"]}
    latest = {}
    for row in db.results.find(project_id=db.project_id, unit_id=list(units)):
        run, unit = runs[row["research_id"]], units[row["unit_id"]]
        alpha = row["alpha_id"]
        if alpha == run["source_alpha_id"] or row["readback_id"] != unit["readback_id"]:
            continue
        if alpha in latest:
            prior = latest[alpha]
            if prior["verified_at"] > row["verified_at"] or (
                prior["verified_at"] == row["verified_at"] and prior["result_id"] < row["result_id"]
            ):
                continue
        ready = ((unit["kind"] != "regular" or row["tag_receipt_id"] is not None)
                 and (unit["kind"] != "optimization" or unit["branch_id"] in checked))
        latest[alpha] = dict(row, child=run["parent_research_id"] is not None, ready=ready)
    return latest


def task_goal_facts(db: Facts, tid):
    """Only the latest formal result per Alpha can contribute to the task's goal."""
    task = db.tasks.get(task_id=tid, project_id=db.project_id, deleted_at=None,
                  contract_version=RESEARCH_CONTRACT_VERSION)
    if not task:
        return None
    root = db.runs.get(task_id=tid, project_id=db.project_id, parent_research_id=None,
                  request_id=task["request_id"])
    goal = db.doc(task["request_id"]).get("goal_criteria")
    if root is None or goal is None:
        return None
    request = db.evidence.require(project_id=db.project_id, evidence_id=task["request_id"])
    policies = request["provenance"].get("goal_policies")
    require(policies)
    now = db.now()
    latest = _formal_results(db, tid, root["research_id"], goal)
    ready = [r["result_id"] for r in latest.values() if r["ready"]]
    reviews = assessments(db, latest=True, result_id=ready) if ready else []
    checks = _valid_checks(_review_checks(db, now, reviews), now)
    effective = {r["result_id"]: r for r in _effective(reviews, policies, checks)}
    by_result = {r["result_id"]: r for r in reviews}
    db.prefetch(r["audit_id"] for r in reviews)
    rows = []
    for alpha, result in sorted(latest.items()):
        target = result["result_id"]
        review, current = by_result.get(target, {}), effective.get(target, {})
        ref = {k: result[k] for k in ("research_id", "alpha_id", "result_id", "readback_id", "member_no")}
        ref.update(review_id=review.get("review_id"), evidence_sha=review.get("evidence_sha"),
                   valid_until=checks.get(review.get("review_id"), {}).get("valid_until"))
        margin = None
        if review:
            details = db.doc(review["audit_id"])["request"]["evidence"].get("details") or {}
            value = (details.get("is") or {}).get("margin")
            if type(value) in (float, int):
                margin = str(value)
        rows.append(dict(alpha_id=alpha, child=result["child"], ref=ref, margin=margin,
                         candidate_status=current.get("candidate_status"), preferred_status=current.get("preferred_status")))
    return dict(as_of=now, rows=rows)
