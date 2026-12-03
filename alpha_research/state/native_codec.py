"""Explicit mapping of native aggregates to the project's current records."""

import json
from dataclasses import fields

from alpha_research.domain.native_execution import NativeExecution
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.super_alpha.aggregate import SuperRun
from alpha_research.workflows.optimization.aggregate import (
    CandidateBranch,
    OptimizationRun,
    SourceIdentity,
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def execution_record(execution):
    record = {
        field.name: getattr(execution, field.name)
        for field in fields(execution)
        if field.name not in {"runner_json", "reserved", "used", "unresolved_json"}
    }
    record.update(
        runner=json.loads(execution.runner_json),
        unresolved=list(execution.unresolved),
        budget=execution.budget,
        alpha_submission_invoked=False,
    )
    return record


def read_execution(record, *, projection=None):
    projection = projection or {}
    budget = record.get("budget")
    # Branch records before the first readback have no budget field in v1;
    # these counters follow the original intent phase, never platform capacity.
    if budget is None:
        used = int(bool(record.get("receipt_ref")))
        reserved = int(bool(record.get("simulation_intent_ref")) and not used)
    else:
        used, reserved = (
            budget["used"]["experiments"],
            budget["reserved"]["experiments"],
        )
    values = {
        field.name: record[field.name]
        for field in fields(NativeExecution)
        if field.name in record
        and field.name not in {"runner_json", "reserved", "used", "unresolved_json"}
    }
    for name in ("batch_id", "prereg_ref", "response_ref", "audit_ref", "manifest_ref"):
        if not values.get(name) and projection.get(name):
            values[name] = projection[name]
    values["readback_ref"] = (
        record.get("readback_ref")
        or record.get("receipt_ref")
        or projection.get("readback_ref")
    )
    values["candidate_alpha_id"] = record.get("candidate_alpha_id") or projection.get(
        "alpha_id"
    )
    values["runner_json"] = encoded(record.get("runner", projection.get("runner")))
    values["unresolved_json"] = encoded(record.get("unresolved") or [])
    return NativeExecution(**values, used=used, reserved=reserved)


def super_record(run):
    result = {
        **run.scope_evidence(),
        **execution_record(run.execution),
        "platform_record_ref": run.platform_record_ref,
        "active_submitted_pool_ref": run.platform_record_ref,
        "proposal_sha256": run.proposal_sha256,
        "candidate_definition_sha256": run.candidate_definition_sha256,
    }
    if run.evidence_origin:
        result["evidence_origin"] = run.evidence_origin
    return result


def read_super(record, projection):
    if (
        projection.get("run_id") != record["run_id"]
        or projection.get("region") != record["region"]
    ):
        raise ValueError("Super scope evidence disagrees with its record")
    # The v1 platform file supplies immutable scope evidence. Lifecycle state is
    # owned by the canonical record; it is never inferred from file timestamps.
    return SuperRun(
        run_id=record["run_id"],
        research_id=record.get("research_id"),
        region=record["region"],
        objective=record["objective"],
        requested_delay=projection.get("requested_delay"),
        allowed_delays=tuple(projection["allowed_delays"]),
        schema_json=encoded(projection["platform_super_schema"]),
        pool_json=encoded(projection["active_submitted_pool"]),
        observed_at=projection["observed_at"],
        platform_record_ref=record["platform_record_ref"],
        execution=read_execution(record, projection=projection),
        proposal_sha256=record.get("proposal_sha256"),
        candidate_definition_sha256=record.get("candidate_definition_sha256"),
        revision=fingerprint_json(record),
        evidence_origin=record.get("evidence_origin"),
    )


def source_fields(source):
    return {
        "source_id": source.source_id,
        "source_alpha_id": source.alpha_id,
        "source_type": source.source_type,
        "source_snapshot_ref": source.snapshot_ref,
        "source_snapshot_sha256": source.snapshot_sha256,
        "source_properties_sha256": source.properties_sha256,
    }


def read_source_identity(record):
    return SourceIdentity(
        record["source_id"],
        record["source_alpha_id"],
        record["source_type"],
        record["source_snapshot_ref"],
        record["source_snapshot_sha256"],
        record["source_properties_sha256"],
    )


def branch_record(branch):
    result = {
        "schema_version": 1,
        "workflow": "optimization",
        "branch_id": branch.branch_id,
        "run_id": branch.run_id,
        "research_id": branch.research_id,
        **source_fields(branch.source),
        "objective": branch.objective,
        "rationale": branch.rationale,
        "changes": json.loads(branch.changes_json),
        "hypothesis": branch.hypothesis,
        "dataset_id": branch.dataset_id,
        "effective_settings": branch.settings,
        "proposal_sha256": branch.proposal_sha256,
        "candidate_definition_sha256": branch.candidate_definition_sha256,
        "report_ref": branch.report_ref,
        "source_unchanged_verified": branch.source_unchanged_verified,
        **execution_record(branch.execution),
        "receipt_ref": branch.execution.readback_ref,
    }
    if branch.evidence_origin:
        result["evidence_origin"] = branch.evidence_origin
    return result


def read_branch(record, *, intent_run_id=None):
    run_id = record.get("run_id") or intent_run_id
    if intent_run_id is not None and run_id != intent_run_id:
        raise ValueError("branch run identity differs from its simulation intent")
    return CandidateBranch(
        branch_id=record["branch_id"],
        run_id=run_id,
        research_id=record["research_id"],
        source=read_source_identity(record),
        objective=record["objective"],
        rationale=record["rationale"],
        changes_json=encoded(record["changes"]),
        settings_json=encoded(record["effective_settings"]),
        execution=read_execution(record),
        hypothesis=record.get("hypothesis"),
        dataset_id=record.get("dataset_id"),
        proposal_sha256=record.get("proposal_sha256"),
        candidate_definition_sha256=record.get("candidate_definition_sha256"),
        report_ref=record.get("report_ref"),
        source_unchanged_verified=record.get("source_unchanged_verified", False),
        revision=fingerprint_json(record),
        evidence_origin=record.get("evidence_origin"),
    )


def optimization_record(run):
    result = {
        "schema_version": 1,
        "workflow": "optimization",
        "run_id": run.run_id,
        "research_id": run.research_id,
        **source_fields(run.source),
        "objective": run.objective,
        "effective_settings": json.loads(run.settings_json),
        "dataset_id": run.dataset_id,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "status": run.status,
        "branch_ids": list(run.branch_ids),
        "branch_outcomes": dict(run.branch_outcomes),
    }
    if run.evidence_origin:
        result["evidence_origin"] = run.evidence_origin
    return result


def read_optimization(record):
    return OptimizationRun(
        run_id=record["run_id"],
        research_id=record["research_id"],
        source=read_source_identity(record),
        objective=record["objective"],
        settings_json=encoded(record["effective_settings"]),
        dataset_id=record.get("dataset_id"),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
        status=record["status"],
        branch_ids=tuple(record["branch_ids"]),
        branch_outcomes=tuple(sorted(record["branch_outcomes"].items())),
        revision=fingerprint_json(record),
        evidence_origin=record.get("evidence_origin"),
    )
