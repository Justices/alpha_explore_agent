"""Use the existing diagnostic simulation coordinator and verified readbacks."""
from alpha_research.knowledge.field_probe_cache import FieldProbeRepository, make_observation, probe_cache_scope
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.store import read_json, file_sha256
from alpha_research.state.task_workspace import task_identity
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.mechanism_sharing import managed_owner, capture_memory_namespace
from alpha_research.workflows.regular.field_probe_plan import build_plan, validate_plan


def repository(context):
    owner = managed_owner(context.batch_dir)
    if owner is None:
        raise BatchRecoveryRequired("verified field diagnostic workspace is unavailable")
    root, _ = task_identity(owner.root)
    knowledge = ProjectLayout.discover().catalog_root(root)
    cache = FieldProbeRepository(knowledge, context.memory_account_namespace,
                                 context.dataset_id, probe_cache_scope(context))
    claim = {"task_id": owner.task_id, "research_id": context.research_id,
             "batch_ref": str(context.batch_dir), "account_namespace": context.memory_account_namespace}
    return cache, claim, owner


def plan_field_probes(context, simulation, simulation_cache):
    if capture_memory_namespace(context.batch_dir, simulation.coordinator.gateway) != context.memory_account_namespace:
        raise BatchRecoveryRequired("field diagnostic account identity changed")
    cache, claim, _ = repository(context)
    budget = simulation.coordinator.budget
    remaining = budget.snapshot()["remaining"] if budget is not None else None
    return build_plan(context, cache, claim, remaining=remaining,
        duplicate=lambda expression, settings: simulation_cache.backtest_cache.find(
            expression, context.dataset_id, context.scope, settings))


def _verify_account_output(context, owner, label, rows):
    binding = context.platform_binding
    base = (owner.root / "state" / "platform" / "cases" / binding.case_key
            / "sessions" / binding.run_id / "batches" / (context.batch_dir.name + "_" + label + ".json"))
    paths = [base, base.with_suffix(".post_started.json"), base.with_suffix(".progress.json"),
             base.with_suffix(".request.json"), base.with_suffix(".admission.json")]
    if any(not FS.path(p).is_file() or any(FS.path(q).is_symlink() for q in (p, *p.parents)) for p in paths):
        raise BatchRecoveryRequired("diagnostic account-owned platform evidence missing")
    output, marker_path, progress_path, request_path, admission_path = paths
    marker, progress = read_json(marker_path), read_json(progress_path)
    if (not isinstance(marker, dict) or not isinstance(progress, dict)
            or marker.get("task_id") != owner.task_id
            or marker.get("account_namespace") != context.memory_account_namespace
            or progress.get("status") != "COMPLETE"
            or marker.get("request_sha256") != progress.get("request_sha256")
            or marker.get("receipt_sha256") != progress.get("receipt_sha256")
            or file_sha256(request_path) != progress.get("request_sha256")
            or file_sha256(admission_path) != progress.get("receipt_sha256")
            or file_sha256(output) != progress.get("output_sha256")
            or read_json(output) != rows):
        raise BatchRecoveryRequired("diagnostic platform receipt identity changed")


def collect_verified(context, plan, simulation):
    validate_plan(context, plan)
    cache, claim, owner = repository(context)
    if capture_memory_namespace(context.batch_dir, simulation.coordinator.gateway) != context.memory_account_namespace:
        raise BatchRecoveryRequired("field diagnostic account identity changed")
    measurements = list(plan["reused_observations"])
    for offset in range(0, len(plan["probes"]), 8):
        group = plan["probes"][offset:offset + 8]
        label = f"probe_{offset // 8 + 1}"
        intent_path = simulation.intent_path(context.batch_dir, label)
        intent = simulation.intent(context.batch_dir, label)
        response, receipt = simulation.coordinator.receipts.readback(intent_path, expected_count=len(group))
        if (intent.get("workflow") != "diagnostic"
                or intent.get("settings") != platform_settings(context.scope, probe=True)
                or intent.get("request", {}).get("dataset_id") != context.dataset_id
                or [v["expression"] for v in intent["request"]["variants"]] != [p["expression"] for p in group]):
            raise BatchRecoveryRequired("diagnostic intent differs from frozen plan")
        _verify_account_output(context, owner, label, receipt.rows)
        observed = next((row["at"] for row in reversed(intent.get("history", []))
                         if row["status"] == "READ_BACK"), None)
        source = {**claim, "label": label, "response_sha256": response.response_sha256,
                  "receipt_sha256": file_sha256(receipt.receipt_ref),
                  "intent_sha256": file_sha256(intent_path)}
        for probe, row in zip(group, receipt.rows):
            record = make_observation(probe["probe_identity"], row, source, observed)
            cache.publish(probe["probe_identity"], record, claim)
            measurements.append({"probe_key": probe["probe_key"], "record": record})
    return measurements
