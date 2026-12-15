"""Focused lifecycle stages with explicit dependencies."""

from alpha_research.orchestration.evidence.trace_records import (
    _read_object,
    _campaign_batch_intents,
)
from alpha_research.state.records import ResearchRecordStore


def collect_domain_trace(*, domain_run_ids, events, research_id, research_ids, root):
    domain = {
        "campaign": None,
        "super_run": None,
        "super_runs": [],
        "optimization": None,
        "optimization_runs": [],
        "simulation_intents": [],
        "qualification_records": {
            "status": "UNAVAILABLE",
            "candidates": [],
            "preferred": [],
        },
    }
    dataset_review_refs = {
        payload.get("dataset_id"): payload.get("review_ref")
        for event in events
        if event.get("event_type") == "regular.dataset_review_completed"
        and isinstance((payload := event.get("payload")), dict)
        and isinstance(payload.get("dataset_id"), str)
        and isinstance(payload.get("review_ref"), str)
    }
    if isinstance(research_id, str) and research_id.startswith("regular:campaign:"):
        campaign_id = research_id.removeprefix("regular:campaign:")
        path = (
            root / "state" / "research_v1_1" / "campaign_runs" / f"{campaign_id}.json"
        )
        saved = _read_object(path, root=root)
        if saved:
            domain["campaign"] = {
                "campaign_id": campaign_id,
                "status": saved.get("status"),
                "budget": saved.get("budget"),
                "completed": [
                    {
                        "dataset_id": row.get("dataset_id"),
                        "alpha_ids": row.get("alpha_ids"),
                        "batch_ref": row.get("batch_dir"),
                        "completed_at": row.get("completed_at"),
                    }
                    for row in saved.get("completed", [])
                    if isinstance(row, dict)
                ],
                "dataset_reviews": {
                    key: {
                        **{
                            field: value.get(field)
                            for field in ("status", "source", "optimization_run_id")
                            if field in value
                        },
                        "review_ref": dataset_review_refs.get(key),
                    }
                    for key, value in saved.get("dataset_reviews", {}).items()
                    if isinstance(value, dict)
                },
                "campaign_state_ref": str(path),
                "campaign_summary_ref": str(
                    path.with_name(f"{campaign_id}_summary.json")
                ),
                "batch_intents": _campaign_batch_intents(
                    root, saved.get("completed", [])
                ),
            }
    elif isinstance(research_id, str) and research_id.startswith("super:"):
        run_id = research_id.removeprefix("super:")
        path = root / "state" / "research_v1_1" / "super_run" / f"{run_id}.json"
        saved = _read_object(path, root=root)
        if saved:
            domain["super_run"] = {
                key: saved.get(key)
                for key in (
                    "run_id",
                    "status",
                    "region",
                    "objective",
                    "batch_id",
                    "candidate_alpha_id",
                    "candidate_id",
                    "candidate_status",
                    "preferred_status",
                    "candidate_record_ref",
                    "preferred_record_ref",
                    "prereg_ref",
                    "simulation_intent_ref",
                    "response_ref",
                    "readback_ref",
                    "audit_ref",
                )
                if key in saved
            }
            domain["super_run"]["record_ref"] = str(path)
    elif isinstance(research_id, str) and research_id.startswith("optimization:"):
        run_id = research_id.removeprefix("optimization:")
        base = root / "state" / "research_v1_1" / "optimization"
        report_path = base / f"{run_id}_optimization_report.json"
        report = _read_object(report_path, root=root)
        branch_id = next(
            (
                event.get("payload", {}).get("branch_id")
                for event in events
                if event.get("event_type") == "optimization.candidate_branch_created"
            ),
            None,
        )
        branch = None
        source = None
        store = ResearchRecordStore(root)
        if branch_id:
            try:
                branch = store.get("candidate_branch", branch_id)
                source = store.get("optimization_source", branch["source_id"])
            except (OSError, ValueError, KeyError):
                pass
        domain["optimization"] = {
            "run_id": run_id,
            "report_ref": str(report_path) if report else None,
            "report": (
                {
                    key: report.get(key)
                    for key in (
                        "source_alpha_id",
                        "candidate_alpha_id",
                        "candidate_id",
                        "candidate_status",
                        "preferred_status",
                        "dataset_id",
                        "candidate_record_ref",
                        "preferred_record_ref",
                        "source_snapshot_ref",
                        "simulation_intent_ref",
                        "readback_ref",
                        "audit_ref",
                        "source_unchanged_verified",
                    )
                }
                if report
                else None
            ),
            "branch": (
                {
                    key: branch.get(key)
                    for key in (
                        "branch_id",
                        "status",
                        "source_id",
                        "source_alpha_id",
                        "source_snapshot_ref",
                        "candidate_alpha_id",
                        "candidate_id",
                        "candidate_status",
                        "preferred_status",
                        "simulation_intent_ref",
                        "receipt_ref",
                        "audit_ref",
                        "report_ref",
                        "candidate_record_ref",
                        "preferred_record_ref",
                    )
                }
                if branch
                else None
            ),
            "source": (
                {
                    key: source.get(key)
                    for key in (
                        "source_id",
                        "alpha_id",
                        "source_type",
                        "snapshot_ref",
                        "details_sha256",
                        "source_properties_sha256",
                    )
                }
                if source
                else None
            ),
        }

    for current_id in research_ids:
        if not current_id.startswith("optimization:"):
            continue
        run_id = current_id.removeprefix("optimization:")
        if any(row.get("run_id") == run_id for row in domain["optimization_runs"]):
            continue
        base = root / "state" / "research_v1_1" / "optimization"
        report_path = base / f"{run_id}_optimization_report.json"
        report = _read_object(report_path, root=root)
        if not report and run_id not in domain_run_ids["optimization"]:
            continue
        branch_id = next(
            (
                event.get("payload", {}).get("branch_id")
                for event in events
                if event.get("event_type") == "optimization.candidate_branch_created"
                and event.get("payload", {}).get("run_id") == run_id
            ),
            None,
        )
        branch = None
        source = None
        if branch_id:
            try:
                record_store = ResearchRecordStore(root)
                branch = record_store.get("candidate_branch", branch_id)
                source = record_store.get("optimization_source", branch["source_id"])
            except (OSError, ValueError, KeyError):
                pass
        run_evidence = {
            "run_id": run_id,
            "report_ref": str(report_path) if report else None,
            "report": (
                {
                    key: report.get(key)
                    for key in (
                        "source_alpha_id",
                        "candidate_alpha_id",
                        "candidate_id",
                        "candidate_status",
                        "preferred_status",
                        "dataset_id",
                        "candidate_record_ref",
                        "preferred_record_ref",
                        "source_snapshot_ref",
                        "simulation_intent_ref",
                        "readback_ref",
                        "audit_ref",
                        "source_unchanged_verified",
                    )
                }
                if report
                else None
            ),
            "branch": (
                {
                    key: branch.get(key)
                    for key in (
                        "branch_id",
                        "status",
                        "source_id",
                        "source_alpha_id",
                        "source_snapshot_ref",
                        "candidate_alpha_id",
                        "candidate_id",
                        "candidate_status",
                        "preferred_status",
                        "simulation_intent_ref",
                        "receipt_ref",
                        "audit_ref",
                        "report_ref",
                        "candidate_record_ref",
                        "preferred_record_ref",
                    )
                }
                if branch
                else None
            ),
            "source": (
                {
                    key: source.get(key)
                    for key in (
                        "source_id",
                        "alpha_id",
                        "source_type",
                        "snapshot_ref",
                        "details_sha256",
                        "source_properties_sha256",
                    )
                }
                if source
                else None
            ),
        }
        domain["optimization_runs"].append(run_evidence)
        if not (domain["optimization"] or {}).get("report"):
            domain["optimization"] = run_evidence

    for current_id in research_ids:
        if not current_id.startswith("super:"):
            continue
        run_id = current_id.removeprefix("super:")
        if any(row.get("run_id") == run_id for row in domain["super_runs"]):
            continue
        path = root / "state" / "research_v1_1" / "super_run" / f"{run_id}.json"
        saved = _read_object(path, root=root)
        if not saved and run_id not in domain_run_ids["super"]:
            continue
        run_evidence = (
            {
                key: saved.get(key)
                for key in (
                    "run_id",
                    "status",
                    "region",
                    "objective",
                    "batch_id",
                    "candidate_alpha_id",
                    "candidate_id",
                    "candidate_status",
                    "preferred_status",
                    "candidate_record_ref",
                    "preferred_record_ref",
                    "prereg_ref",
                    "simulation_intent_ref",
                    "response_ref",
                    "readback_ref",
                    "audit_ref",
                )
                if key in saved
            }
            if saved
            else {"run_id": run_id, "record_status": "missing"}
        )
        run_evidence["record_ref"] = str(path)
        domain["super_runs"].append(run_evidence)
        if domain["super_run"] is None:
            domain["super_run"] = run_evidence
    return domain
