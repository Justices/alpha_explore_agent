"""Run a frozen diagnostic plan. A competing claim permits one reuse check, never a new send."""

from types import SimpleNamespace

from alpha_research.application.simulation_execution import deliver_in_slots
from alpha_research.workflows.regular.scope_resolver import diagnostic_settings
from alpha_research.domain.field_probe_policy import DEFAULT_DIAGNOSTIC_POLICY
from alpha_research.domain.platform_failures import SIMULATION_PLATFORM_FAILED, SIMULATION_RESOURCE_LIMIT
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.field_probe_plan import candidates, fill_selection


def execute_probes(grant, batch, *, facts, config, plan, limit, namespace, claim_probe, close_probe,
                   complete, change, check_stop, collect=None, simulate=None, slots=1):
    if (collect is None) == (simulate is None):
        raise TaskStorageError("INVALID_PROBE_AUTHORIZATION")
    recovering = collect is not None
    settings = diagnostic_settings(config, batch, facts["settings"])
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
    count, missing, observations = 0, False, {}

    def claim_one(probe):
        check_stop()
        return claim_probe(grant, batch, field_id=probe["field_id"], probe=probe, settings=settings, ttl_days=ttl_days)

    def jobs():
        nonlocal count, missing
        for index, (probe, supported) in enumerate(entries):
            if not supported or (allowed is not None and probe["probe_key"] not in allowed):
                continue
            if count >= limit:
                break
            claim = claim_one(probe)
            status = claim["status"]
            if status in ("PLANNED", "CLAIM_PENDING") and not recovering:
                waiting.append((index, probe))
            elif status in ("PLANNED", "CLAIM_PENDING", "MISSING_ORIGINAL_CLAIM", "FAILED"):
                missing = True
            elif status == "IN_FLIGHT":
                # Reserve before handing off. A reusable observation never spends this budget.
                count += 1
                yield index, (probe, claim)
            else:
                observations[index] = claim
                if claim.get("unit_id"):
                    count += 1

    def deliver(probe, claim):
        identity = claim["observation_id"]
        if recovering:
            if not claim["group_key"]:
                return None
            try:
                packet = collect(claim["group_key"])
            except TaskStorageError as error:
                if error.code not in {"PLATFORM_ACK_REQUIRED", "ORIGINAL_SENDER_PROOF_REQUIRED",
                                      "SIMULATION_RECONCILIATION_REQUIRED", SIMULATION_PLATFORM_FAILED,
                                      SIMULATION_RESOURCE_LIMIT}:
                    raise
                return None
            member = packet["group"]["members"][claim["member_no"] - 1]["variant"]
            if (packet["kind"] != "diagnostic" or member["observation_id"] != identity
                    or member["name"] != probe["probe_key"]):
                raise TaskStorageError("DIAGNOSTIC_RECEIPT_MISMATCH")
        else:
            check_stop()
            variant = dict(probe, name=probe["probe_key"], observation_id=identity)
            simulate(batch, settings, [variant], diagnostic=True)
        return close_probe(identity)

    completed = deliver_in_slots(jobs(), deliver, 1 if recovering else slots)
    missing |= any(value is None for value in completed.values())
    observations.update(completed)
    incomplete = []
    for index, probe in waiting:
        claim = claim_one(probe)
        if claim["status"] != "REUSED":
            incomplete.append(probe["probe_key"])
            continue
        observations[index] = claim
    if incomplete and not missing:
        change(grant, batch, status="failed", reason="DIAGNOSTIC_CLAIM_UNAVAILABLE")
    if missing or incomplete:
        raise TaskStorageError("DIAGNOSTIC_PLAN_INCOMPLETE")
    if not entries or not any(supported for _, supported in entries):
        raise TaskStorageError("NO_SUPPORTED_DIAGNOSTICS")
    results = [dict(observation_id=observations[i]["observation_id"], status=observations[i]["status"],
                    field_id=entries[i][0]["field_id"], probe_key=entries[i][0]["probe_key"])
               for i in sorted(observations)]
    complete(grant, batch, cursor=0, report={"observations": count, "probe_results": results})
