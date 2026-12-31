"""Claim a diagnostic once and accept late results only against that exact claim."""

from collections import defaultdict
from datetime import timedelta
from uuid import uuid4

from alpha_research.domain.field_probe_policy import DEFAULT_DIAGNOSTIC_POLICY, valid_probe_ttl

from .access import authorized_run, require_active_execution
from .batch_facts import batch_view, record_batch_dispatch, require_batch_dispatch
from .common import Facts, Records, instant, require, wire
from .simulation_facts import budget_exceeded

_SCOPE = ("dataset_id", "instrument_type", "region", "delay", "universe")
_PLAN_FIELDS = ("field_id", "dimension", "parameters", "adapter", "expression", "settings_sha",
                "operator_sha", "method", "window_key", "unit_name", "sample_key")
_MEASURED = ("OBSERVED", "VERIFIED", "PARTIAL", "UNKNOWN")


def _select(row, keys):
    return {k: row[k] for k in keys}


def _without_ttl(doc):
    return {k: v for k, v in doc.items() if k != "ttl_days"}


def probe_fresh_at(observed, at_time, ttl_days):
    if observed is None or not valid_probe_ttl(ttl_days):
        return False
    age = instant(at_time) - instant(observed)
    return timedelta(0) <= age <= timedelta(days=ttl_days)


def _availability(db, observations, pools, definition, doc, at_time):
    if any(o["status"] == "IN_FLIGHT" for o in observations):
        return dict(competing=True, cached=None)
    eligible = [o for o in observations if o["pool_id"] in pools and o["status"] in _MEASURED
                and o["probe_definition_sha"] == definition and o["closed_at"] <= at_time
                and probe_fresh_at(o["observed_at"], at_time, doc.get("ttl_days", DEFAULT_DIAGNOSTIC_POLICY["ttl_days"]))]
    for obs in sorted(eligible, key=lambda o: (o["closed_at"], o["observation_id"]), reverse=True):
        if _without_ttl(db.doc(obs["plan_id"])) == _without_ttl(doc):
            return dict(competing=False, cached=obs["observation_id"])
    return dict(competing=False, cached=None)


def _by_condition(db, conditions):
    grouped = defaultdict(list)
    for obs in db.rows("probe_observation", condition_sha=conditions, columns=(
            "observation_id", "pool_id", "condition_sha", "status", "probe_definition_sha", "plan_id",
            "closed_at", "observed_at")):
        grouped[obs["condition_sha"]].append(obs)
    return grouped


def probe_availability(db: Facts, pool, condition, definition, doc, at_time):
    observations = _by_condition(db, condition)[condition]
    previous = {o["pool_id"] for o in observations if o["status"] in _MEASURED}
    if previous and pool:
        scope = db.require("research_evidence", evidence_id=pool, columns=_SCOPE)
        previous = {e["evidence_id"] for e in db.rows("research_evidence", evidence_id=previous,
                                                      columns=("evidence_id",), **scope)}
    return _availability(db, observations, previous if pool else set(), definition, doc, instant(at_time))


def observation_availability(db: Facts, observations, now):
    if not observations:
        return {}
    grouped = _by_condition(db, {o["condition_sha"] for o in observations})
    rows = [o for choices in grouped.values() for o in choices]
    db.prefetch(o["plan_id"] for o in rows)
    scope_by_id, pools = {}, defaultdict(set)
    for row in db.rows("research_evidence", evidence_id={o["pool_id"] for o in rows}, columns=("evidence_id", *_SCOPE)):
        key = tuple(row[k] for k in _SCOPE)
        scope_by_id[row["evidence_id"]] = key
        pools[key].add(row["evidence_id"])
    return {o["observation_id"]: _availability(
        db, grouped[o["condition_sha"]], pools[scope_by_id[o["pool_id"]]], o["probe_definition_sha"],
        db.doc(o["plan_id"]), now) for o in observations}


def _diagnostic_reason(result, requested, blocked):
    if result["competing"]:
        reason = "CLAIM_PENDING"
    elif result["cached"]:
        reason = "REUSABLE"
    elif requested.get("supported") is not True:
        reason = "UNSUPPORTED"
    elif blocked:
        reason = "DUPLICATE_UNRESOLVED"
    else:
        reason = "MISSING"
    return dict(key=requested["key"], condition_sha=requested["condition"], field_id=requested["plan"]["field_id"],
                reusable=bool(result["cached"]), current_reason=reason)


def _diagnostic_decisions(db, entries, pools, now):
    if not entries:
        return
    observations = _by_condition(db, {entry["condition"] for entry in entries})
    db.prefetch(o["plan_id"] for rows in observations.values() for o in rows
                if o["pool_id"] in pools and o["status"] in _MEASURED)
    held = {r["key_sha"] for r in db.rows("research_expression", key_held=True,
                                         key_sha={e["submission"] for e in entries}, columns=("key_sha",))}
    history = {r["fingerprint"] for r in db.rows("backtest_fingerprint", domain_key="PLATFORM_REGULAR",
                                                 contract="backtest_v2", fingerprint={e["history"] for e in entries},
                                                 columns=("fingerprint",))}
    for entry in entries:
        result = _availability(db, observations[entry["condition"]], pools, entry["definition"], entry["plan"], now)
        yield _diagnostic_reason(result, entry, entry["submission"] in held or entry["history"] in history)


def diagnostic_facts(db: Facts, scope, dataset):
    now = db.now()
    pools = db.rows("research_evidence", dataset_id=dataset, region=scope["region"], delay=scope["delay"],
                    universe=scope["universe"], kind="fields", columns=("evidence_id", "project_id", "instrument_type"))
    own = [e["evidence_id"] for e in pools if e["project_id"] == db.project_id]
    facts = []
    if own:
        filters = {"field_id": scope["field_ids"]} if "field_ids" in scope else {}
        observations = db.rows("probe_observation", pool_id=own, **filters)
        batches = db.rows("research_batch", batch_id={o["batch_id"] for o in observations},
                          columns=("research_id", "batch_id"))
        runs = db.rows("visible_run", project_id=db.project_id,
                       research_id={b["research_id"] for b in batches}, columns=("research_id",))
        visible = {r["research_id"] for r in runs}
        allowed = {b["batch_id"] for b in batches if b["research_id"] in visible}
        observed = [o for o in observations if o["batch_id"] in allowed]
        results = {r["result_id"]: r for r in db.rows(
            "alpha_result", result_id={o["result_id"] for o in observed if o["result_id"]},
            columns=("result_id", "long_count", "short_count"))}
        proofs = {e["evidence_id"]: e["bytes_sha"] for e in db.rows(
            "research_evidence", project_id=db.project_id,
            evidence_id={o["proof_id"] for o in observed if o["proof_id"]}, columns=("evidence_id", "bytes_sha"))}
        for obs in observed:
            result = results.get(obs["result_id"], {})
            facts.append(dict(
                **_select(obs, ("field_id", "definition_sha", "dimension", "status", "observed_at", "expires_at",
                                "reason", "condition_sha", "expression", "operator_sha", "settings_sha", "method")),
                parameter=obs["parameter_number"] if obs["parameter_number"] is not None else obs["parameter_code"],
                adapter=None if obs["adapter"] == "matrix" else obs["adapter"],
                window=obs["window_key"], unit=obs["unit_name"], sample=obs["sample_key"],
                fresh=obs["expires_at"] and obs["expires_at"] > now, long_count=result.get("long_count"),
                short_count=result.get("short_count"), source_sha256=proofs.get(obs["proof_id"])))
    facts.sort(key=lambda row: (row["observed_at"] is None,
                                -row["observed_at"].timestamp() if row["observed_at"] else 0, row["condition_sha"]))
    # Account-wide matching releases a decision only. Receipts above remain project-local.
    equity = {e["evidence_id"] for e in pools if e["instrument_type"] == "EQUITY"}
    facts.extend(_diagnostic_decisions(db, scope.get("conditions"), equity, now))
    return wire(facts)


def dispatch_prestudy(db: Records, worker, bid, did, run_id):
    run = authorized_run(db, worker, "batch")
    rid = run["research_id"]
    require(run["mode"] == "field_prestudy" and run["workflow"] == "regular"
            and run["campaign_batch_limit"] == 1
            and not db.exists("research_batch", research_id=rid))
    task = db.require("research_task", task_id=run["task_id"], project_id=db.project_id, mode="field_prestudy")
    pool = db.require("research_evidence", evidence_id=task["input_id"], project_id=db.project_id, kind="fields")
    require(1 <= pool["member_count"] <= 100 and pool["region"] == run["request_region"])
    cid = str(uuid4())
    db.insert("research_case", case_id=cid, research_id=rid, case_key=bid, platform_run_id=run_id,
              inputs_id=pool["evidence_id"], status="running", revision=1, **_select(pool, _SCOPE))
    now = db.now()
    batch = db.insert("research_batch", batch_id=bid, research_id=rid, case_id=cid, attempt_no=1,
                      context_id=run["request_id"], status="running", revision=1, pool_id=pool["evidence_id"],
                      created_at=now, updated_at=now, started_at=now)
    authorized_run(db, worker, "dispatch", bid)
    record_batch_dispatch(db, run, batch, worker, did, "regular.batch_started")
    return batch_view(db, batch)


def _public(obs):
    return {k: v for k, v in obs.items() if k != "account_id"}


def _claim_condition(doc):
    require(set(_without_ttl(doc)) == {*_PLAN_FIELDS, "parameter"})
    ttl = doc.get("ttl_days", DEFAULT_DIAGNOSTIC_POLICY["ttl_days"])
    param = doc["parameter"]
    require(valid_probe_ttl(ttl) and isinstance(doc["parameters"], dict))
    require(type(param) in (float, int) or isinstance(param, str) and param)
    return dict(**_select(doc, _PLAN_FIELDS), ttl_days=ttl,
                parameter_number=None if isinstance(param, str) else param,
                parameter_code=param if isinstance(param, str) else None)


def claim_probe(db: Records, worker, bid, condition, definition, doc):
    run = authorized_run(db, worker, "postprocess", bid)
    batch = db.require("research_batch", research_id=run["research_id"], batch_id=bid)
    require_batch_dispatch(db, run["research_id"], bid, worker["launch_id"])
    fields = _claim_condition(doc)
    member = db.require("evidence_member", evidence_id=batch["pool_id"], member_key=doc["field_id"])
    if run["mode"] == "field_prestudy":
        plan = db.require("research_plan", project_id=db.project_id, plan_id=run["plan_id"])
        require(fields["ttl_days"] == db.doc(plan["manifest_id"]).get("ttl_days", DEFAULT_DIAGNOSTIC_POLICY["ttl_days"]))
    original_only = db.exists("task_execution", launch_id=worker["launch_id"], command_kind="prestudy")
    obs = db.one("probe_observation", batch_id=bid, condition_sha=condition)
    if obs:
        require(db.doc(obs["plan_id"]) == doc and obs["probe_definition_sha"] == definition)
        if obs["status"] != "PLANNED":
            unit = db.one("simulation_intent", unit_id=obs["unit_id"], batch_id=bid) if obs["unit_id"] else None
            return dict(**_public(obs), group_key=unit["group_key"] if unit else None)
        if obs["reason"] != "CLAIM_PENDING" or original_only:
            return dict(status="CLAIM_PENDING", reason=obs["reason"])
    if original_only:
        return dict(status="MISSING_ORIGINAL_CLAIM")
    authorized_run(db, worker, "probe", bid)
    require(batch["status"] == "running")
    now = db.now()
    availability = probe_availability(db, batch["pool_id"], condition, definition, doc, now)
    cached, competing = availability["cached"], availability["competing"]
    reason = "CLAIM_PENDING" if competing else None
    if obs:
        # A waiting task can reuse a result, never acquire a new dispatch right.
        status = "REUSED" if cached else "CLAIM_PENDING" if competing else "PLANNED"
        obs = db.update("probe_observation", obs, status=status, reused_id=cached, reused_at=now if cached else None,
                        reason=reason if competing or cached else "NOT_REUSABLE")
        return _public(obs) if cached else dict(status="CLAIM_PENDING", reason=obs["reason"])
    plan_id = db.proof("batch", bid, "probe:" + condition, "probe_plan", doc, parent=batch["pool_id"],
                       canonical=condition, protocol="probe_plan_v1", definition=definition)
    status = "PLANNED" if competing else "REUSED" if cached else "IN_FLIGHT"
    obs = db.insert("probe_observation", observation_id=str(uuid4()), batch_id=bid, case_id=batch["case_id"],
                    condition_sha=condition, plan_id=plan_id, status=status, claimed_at=now if status == "IN_FLIGHT" else None,
                    reused_id=cached, reused_at=now if cached else None, pool_id=batch["pool_id"],
                    definition_sha=member["definition_sha"], probe_definition_sha=definition, reason=reason, **fields)
    return dict(status="CLAIM_PENDING", reason=reason) if competing else _public(obs)


def _require_diagnostic_member(db, obs, unit_id, member_no):
    unit = db.require("simulation_intent", batch_id=obs["batch_id"], unit_id=unit_id,
                      kind="diagnostic", settings_sha=obs["settings_sha"])
    expr = db.require("research_expression", batch_id=obs["batch_id"], unit_id=unit_id, member_no=member_no,
                      expression=obs["expression"])
    require(db.exists("expression_field", batch_id=obs["batch_id"], expression_id=expr["expression_id"],
                      pool_id=obs["pool_id"], field_id=obs["field_id"], definition_sha=obs["definition_sha"]))
    return unit


def attach_probe(db: Records, observation, unit_id, member_no):
    obs = db.require("probe_observation", observation_id=observation["observation_id"], batch_id=observation["batch_id"],
                     status="IN_FLIGHT")
    batch = db.require("research_batch", batch_id=obs["batch_id"], status="running")
    require_active_execution(db, batch["research_id"], None, "probe", batch["batch_id"])
    _require_diagnostic_member(db, obs, unit_id, member_no)
    if obs["unit_id"] is not None:
        require((obs["unit_id"], obs["member_no"]) == (unit_id, member_no))
        return obs
    return db.update("probe_observation", obs, unit_id=unit_id, member_no=member_no)


def _failure_proof(db, obs, unit, failure):
    require(isinstance(failure, str) and failure.strip())
    phase, original, closure = "before_group", obs["plan_id"], {}
    if unit is None:
        for u in db.rows("simulation_intent", batch_id=obs["batch_id"], kind="diagnostic", settings_sha=obs["settings_sha"]):
            require(not db.exists("research_expression", batch_id=obs["batch_id"], unit_id=u["unit_id"],
                                  expression=obs["expression"]))
    else:
        attempt = db.one("submission_attempt", unit_id=unit["unit_id"], status="TERMINAL_FAILURE")
        terminal = attempt and attempt["settlement_id"]
        status = unit["status"]
        require(terminal or status in ("CANCELLED_UNSENT", "BUDGET_EXHAUSTED")
                or (status == "BLOCKED" and unit["close_id"])
                or (status == "BUDGET_SKIPPED" and unit["reason"] == "expression_limit" and budget_exceeded(db, unit)))
        phase = "terminal" if terminal else "unsubmitted"
        original = terminal or unit["close_id"] or original
        if status in ("BLOCKED", "BUDGET_SKIPPED"):
            closure = dict(unit_revision=unit["revision"], closed_as=status,
                           **_select(unit, ("group_sha", "dispatch_id", "close_id")))
    data = _select(obs, ("observation_id", "batch_id", "case_id", "plan_id", "unit_id", "member_no", "condition_sha"))
    return db.proof("probe", obs["observation_id"], "failure", "probe_failure",
                    dict(**data, stage=phase, reason=failure, closure=closure), parent=original,
                    source_digest=obs["condition_sha"], canonical=obs["probe_definition_sha"],
                    protocol="probe_failure_v2" if closure else "probe_failure_v1")


def close_probe(db: Records, observation_id, failure):
    obs = db.require("probe_observation", observation_id=observation_id)
    db.require("research_evidence", evidence_id=obs["plan_id"], project_id=db.project_id, kind="probe_plan",
               owner_kind="batch", owner_id=obs["batch_id"], parent_id=obs["pool_id"],
               canonical_sha=obs["condition_sha"], definition_sha=obs["probe_definition_sha"], contract="probe_plan_v1")
    if obs["status"] != "IN_FLIGHT":
        require((obs["status"] == "FAILED") == (failure is not None) and obs["reason"] == failure)
        return _public(obs)
    require(db.exists("research_batch", batch_id=obs["batch_id"], status=("running", "pending")))
    unit = _require_diagnostic_member(db, obs, obs["unit_id"], obs["member_no"]) if obs["unit_id"] else None
    if failure is not None:
        proof = _failure_proof(db, obs, unit, failure)
        changes = dict(proof_id=proof, reason=failure, status="FAILED", closed_at=db.now())
    else:
        require(unit and unit["status"] == "READ_BACK")
        result = db.require("alpha_result", unit_id=obs["unit_id"], member_no=obs["member_no"], readback_id=unit["readback_id"])
        measured = all(result[k] is not None and result[k] >= 0 for k in ("long_count", "short_count"))
        observed, now = result["verified_at"], db.now()
        require(obs["claimed_at"] <= observed <= now)
        changes = dict(result_id=result["result_id"], proof_id=result["readback_id"], observed_at=observed,
                       expires_at=observed + timedelta(days=obs["ttl_days"]), closed_at=now,
                       status="PARTIAL" if measured else "UNKNOWN")
    return _public(db.update("probe_observation", obs, **changes))
