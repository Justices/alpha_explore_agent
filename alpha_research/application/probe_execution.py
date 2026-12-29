"""Run a frozen diagnostic plan. A competing claim permits one reuse check, never a new send."""

from types import SimpleNamespace

from alpha_research.application.database_proposals import regular_settings
from alpha_research.domain.field_probe_policy import DEFAULT_DIAGNOSTIC_POLICY
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.field_probe_plan import candidates, fill_selection


def execute_probes(grant, batch, *, facts, config, plan, limit, namespace, claim_probe, close_probe,
                   complete, change, check_stop, collect=None, simulate=None):
    if (collect is None) == (simulate is None):
        raise TaskStorageError("INVALID_PROBE_AUTHORIZATION")
    recovering = collect is not None
    settings = regular_settings(config, "Field diagnostic preparation", SimpleNamespace(identity=None),
                                batch, facts, diagnostic=True)
    target = next(g for g in plan["request"]["groups"] if g["dataset_id"] == facts["dataset_id"])
    context = SimpleNamespace(scope=settings, fields=facts["fields"], dataset_id=facts["dataset_id"],
                              memory_account_namespace=namespace,
                              operators={row["name"] for row in facts["operators"]}, operator_catalog=facts["operators"],
                              field_diagnostics_contract="field_diagnostics_v3", field_prestudy=target,
                              field_diagnostic_policy={"max_probes": limit})
    ttl_days = plan.get("ttl_days", DEFAULT_DIAGNOSTIC_POLICY["ttl_days"])
    context.field_diagnostic_policy["ttl_days"] = ttl_days
    waiting = []
    entries = candidates(context)
    allowed = fill_selection(context, entries)
    count, missing, observations = 0, False, []
    for probe, supported in entries:
        if not supported or (allowed is not None and probe["probe_key"] not in allowed):
            continue
        if count >= limit:
            break
        check_stop()
        claim = claim_probe(grant, batch, field_id=probe["field_id"], probe=probe, settings=settings, ttl_days=ttl_days)
        if claim["status"] in ("PLANNED", "CLAIM_PENDING") and not recovering:
            waiting.append(probe)
            continue
        if claim["status"] in ("PLANNED", "CLAIM_PENDING", "MISSING_ORIGINAL_CLAIM", "FAILED"):
            missing = True
            continue
        if claim["status"] == "IN_FLIGHT":
            identity = claim["observation_id"]
            if recovering:
                if not claim["group_key"]:
                    missing = True
                    continue
                try:
                    packet = collect(claim["group_key"])
                except TaskStorageError as error:
                    if error.code not in {"PLATFORM_ACK_REQUIRED", "ORIGINAL_SENDER_PROOF_REQUIRED",
                                          "SIMULATION_RECONCILIATION_REQUIRED"}:
                        raise
                    count += 1
                    missing = True
                    continue
                member = packet["group"]["members"][claim["member_no"] - 1]["variant"]
                if packet["kind"] != "diagnostic" or member["observation_id"] != identity or member["name"] != probe["probe_key"]:
                    raise TaskStorageError("DIAGNOSTIC_RECEIPT_MISMATCH")
            else:
                variant = dict(probe, name=probe["probe_key"], observation_id=identity)
                simulate(batch, settings, [variant], diagnostic=True)
            claim = close_probe(identity)
        observations.append({"observation_id": claim["observation_id"], "status": claim["status"],
                             "field_id": probe["field_id"], "probe_key": probe["probe_key"]})
        if claim.get("unit_id"):
            count += 1
    incomplete = []
    for probe in waiting:
        check_stop()
        claim = claim_probe(grant, batch, field_id=probe["field_id"], probe=probe,
                                       settings=settings, ttl_days=ttl_days)
        if claim["status"] != "REUSED":
            incomplete.append(probe["probe_key"])
            continue
        observations.append(dict(observation_id=claim["observation_id"], status="REUSED",
                                 field_id=probe["field_id"], probe_key=probe["probe_key"]))
    if incomplete and not missing:
        change(grant, batch, status="failed", reason="DIAGNOSTIC_CLAIM_UNAVAILABLE")
    if missing or incomplete:
        raise TaskStorageError("DIAGNOSTIC_PLAN_INCOMPLETE")
    if not entries or not any(supported for _, supported in entries):
        raise TaskStorageError("NO_SUPPORTED_DIAGNOSTICS")
    complete(grant, batch, cursor=0, report={"observations": count, "probe_results": observations})
