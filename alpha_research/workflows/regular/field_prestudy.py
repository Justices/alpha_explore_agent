"""Diagnostic-only completion and recovery evidence; no Alpha production."""
from collections import Counter

from alpha_research.workflows.regular.probe_groups import probe_groups
from alpha_research.state.store import atomic_write_json, read_json, file_sha256
from alpha_research.state.sealed import seal_state, is_sealed_state
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_diagnostics import load_field_diagnostics, _locked_plan
from alpha_research.workflows.regular.field_probe_plan import validate_plan
from alpha_research.simulation.repository import IntentRepository
from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.workflows.regular.field_probe_evidence import has_only_completed_probes
from alpha_research.workflows.regular.field_probe_execution import _verify_account_output
from alpha_research.workflows.regular.mechanism_sharing import managed_owner
from alpha_research.workflows.regular.contracts import platform_settings, verified_runner


def assert_diagnostic_only(context):
    batch = context.batch_dir
    if context.field_prestudy is None or any((batch / name).exists() for name in (
            "field_research_plan.json", "simulation_intent.json", "prereg.json", "gate.json",
            "results.json", "execution", "void.json")):
        raise BatchRecoveryRequired("field prestudy cannot contain production evidence")


def published_plan(context):
    """Read the sealed publication for display. No eligibility or recovery authority."""
    assert_diagnostic_only(context)
    return _locked_plan(context)


def recovery_plan(context):
    plan, digest = published_plan(context)
    validate_plan(context, plan)
    return plan, digest


def _expected(context, profile):
    plan, digest = recovery_plan(context)
    batch = context.batch_dir
    intents = IntentRepository(batch)
    receipts = SimulationReceiptStore(intents)
    if plan["probes"]:
        if not has_only_completed_probes(batch, intents, receipts):
            raise BatchRecoveryRequired("field prestudy diagnostic readback incomplete")
        owner = managed_owner(batch)
        if owner is None:
            raise BatchRecoveryRequired("field prestudy task ownership missing")
        measured = {item["probe_key"]: item["record"] for item in profile["measurements"]}
        for planned in probe_groups(plan["probes"]):
            group, label = planned.probes, planned.name
            path = batch / f"{label}_intent.json"
            intent = intents.load(path).snapshot
            response, receipt = receipts.readback(path, expected_count=len(group))
            verified_runner(intent, batch, context, label, planned.variants(context.dataset_id),
                            platform_settings(context.scope, probe=True))
            _verify_account_output(context, owner, label, receipt.rows)
            for probe, row in zip(group, receipt.rows):
                record = measured[probe["probe_key"]]
                source = record["source"]
                if (record["readback"] != row or source["intent_sha256"] != file_sha256(path)
                        or source["response_sha256"] != response.response_sha256
                        or source["receipt_sha256"] != file_sha256(receipt.receipt_ref)):
                    raise BatchRecoveryRequired("field prestudy observation differs from verified receipt")
    elif any(batch.rglob("*_intent.json")):
        raise BatchRecoveryRequired("unexpected field prestudy simulation intent")
    return {"status": "FIELD_PRESTUDY_COMPLETE", "dataset_id": context.dataset_id,
            "scope": context.scope, "batch_dir": str(batch), "field_selection": context.field_prestudy,
            "profile_sha256": file_sha256(batch / "field_diagnostics_profile.json"),
            "probe_plan_sha256": digest, "new_probes": len(plan["probes"]),
            "reused_probes": len(plan["reused_observations"]),
            "skipped": dict(Counter(row["status"] for row in plan["skipped_observations"])),
            "alpha_ids": []}


def inspect_result(context):
    path = context.batch_dir / "field_prestudy_result.json"
    if path.is_symlink():
        raise BatchRecoveryRequired("field prestudy result path is untrusted")
    record = read_json(path)
    if not is_sealed_state(record) or record != seal_state(_expected(context, load_field_diagnostics(context))):
        raise BatchRecoveryRequired("field prestudy completion evidence changed")
    return record


def complete(context, profile):
    path = context.batch_dir / "field_prestudy_result.json"
    if path.exists() or path.is_symlink():
        return inspect_result(context)
    record = seal_state(_expected(context, profile))
    atomic_write_json(path, record)
    return inspect_result(context)
