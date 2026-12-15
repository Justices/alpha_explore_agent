"""Domain-specific evidence loading and record enrichment for status views."""

import json
import re
from pathlib import Path

from alpha_research.orchestration.recovery.inspection import RecoveryInspector
from alpha_research.orchestration.recovery.contracts import RecoveryError


def read_optimization_snapshot(root, snapshot_ref):
    if not isinstance(snapshot_ref, str) or not snapshot_ref:
        return {}
    try:
        snapshot_path = Path(snapshot_ref)
        state_dir = root / "state"
        research_dir = state_dir / "research_v1_1"
        optimization_dir = research_dir / "optimization"
        snapshot_dir = optimization_dir / "snapshots"
        if any(
            path.is_symlink()
            for path in (state_dir, research_dir, optimization_dir, snapshot_dir)
        ):
            return {}
        snapshot_root = snapshot_dir.resolve(strict=True)
        resolved = snapshot_path.resolve(strict=True)
        if (
            snapshot_path.is_symlink()
            or not resolved.is_relative_to(snapshot_root)
            or not resolved.is_relative_to(root.resolve())
            or not resolved.is_file()
            or resolved.stat().st_size > 5 * 1024 * 1024
        ):
            return {}
        value = json.loads(resolved.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError, RuntimeError):
        return {}


def metric_snapshot(details):
    block = details.get("is") if isinstance(details.get("is"), dict) else {}
    keys = ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "weight")
    return {
        key: block[key]
        for key in keys
        if isinstance(block.get(key), (int, float)) and not isinstance(block[key], bool)
    }


def build_record_extra(root, item, storage_kind, kind):
    extra = {}
    if kind == "super_run":
        run_snapshot = {}
        platform_record_ref = None
        prereg_ref = None
        run_id = item.get("run_id")
        if isinstance(run_id, str) and re.fullmatch(r"[0-9a-f]{32}", run_id):
            state_dir = root / "state"
            research_dir = state_dir / "research_v1_1"
            super_dir = research_dir / "super_runs"
            snapshot_path = super_dir / f"{run_id}.json"
            try:
                if not any(
                    path.is_symlink() for path in (state_dir, research_dir, super_dir)
                ):
                    resolved = snapshot_path.resolve(strict=True)
                    if (
                        not snapshot_path.is_symlink()
                        and resolved.is_relative_to(super_dir.resolve())
                        and resolved.is_relative_to(root.resolve())
                        and resolved.is_file()
                        and resolved.stat().st_size <= 5 * 1024 * 1024
                    ):
                        loaded = json.loads(resolved.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            run_snapshot = loaded
                            platform_record_ref = str(resolved)
            except (OSError, ValueError, RuntimeError):
                run_snapshot = {}
        run_snapshot = {**run_snapshot, **item}
        eligible = run_snapshot.get("active_submitted_pool")
        unresolved = item.get("unresolved", run_snapshot.get("unresolved", []))
        prereg = {}
        batch_id = item.get("batch_id")
        if (
            isinstance(run_id, str)
            and re.fullmatch(r"[0-9a-f]{32}", run_id)
            and isinstance(batch_id, str)
            and re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_id)
        ):
            prereg_path = super_dir / f"{run_id}_{batch_id}_prereg.json"
            try:
                if not any(
                    path.is_symlink() for path in (state_dir, research_dir, super_dir)
                ):
                    resolved = prereg_path.resolve(strict=True)
                    if (
                        not prereg_path.is_symlink()
                        and resolved.is_relative_to(super_dir.resolve())
                        and resolved.is_relative_to(root.resolve())
                        and resolved.is_file()
                        and resolved.stat().st_size <= 5 * 1024 * 1024
                    ):
                        loaded = json.loads(resolved.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            prereg = loaded
                            prereg_ref = str(resolved)
            except (OSError, ValueError, RuntimeError):
                prereg = {}
        proposal = prereg.get("proposal")
        if not isinstance(proposal, dict):
            proposal = {}
        extra = {
            "region": item.get("region") or run_snapshot.get("region"),
            "objective": item.get("objective") or run_snapshot.get("objective"),
            "requested_delay": run_snapshot.get("requested_delay"),
            "allowed_delays": run_snapshot.get("allowed_delays", []),
            "eligible_alpha_count": len(eligible)
            if isinstance(eligible, list)
            else None,
            "unresolved_count": len(unresolved)
            if isinstance(unresolved, list)
            else None,
            "unresolved": unresolved if isinstance(unresolved, list) else [],
            "platform_super_schema": run_snapshot.get("platform_super_schema", {}),
            "platform_record_ref": item.get("platform_record_ref")
            or platform_record_ref,
            "active_submitted_pool_ref": item.get("active_submitted_pool_ref"),
            "prereg_ref": item.get("prereg_ref") or prereg_ref,
            "batch_id": batch_id,
            "selection": proposal.get("selection"),
            "combo": proposal.get("combo"),
            "hypothesis": proposal.get("hypothesis"),
            "rationale": proposal.get("rationale"),
            "failure_criterion": proposal.get("failure_criterion"),
            "settings": proposal.get("settings", {}),
            "validation": prereg.get("validation", {}),
        }
    elif storage_kind == "optimization_source":
        source_details = read_optimization_snapshot(root, item.get("snapshot_ref"))
        extra = {
            "source_metrics": metric_snapshot(source_details),
            "source_settings": source_details.get("settings", {}),
            "source_definition": {
                "regular": source_details.get("regular"),
                "selection": source_details.get("selection"),
                "combo": source_details.get("combo"),
            },
            "source_snapshot_ref": item.get("snapshot_ref"),
        }
    elif storage_kind == "candidate_branch":
        source_details = read_optimization_snapshot(
            root, item.get("source_snapshot_ref")
        )
        source_metrics = metric_snapshot(source_details)
        candidate_record = {}
        candidate_folder = root / "state" / "research_v1_1" / "candidate"
        if candidate_folder.is_dir() and not candidate_folder.is_symlink():
            for candidate_path in candidate_folder.glob("*.json"):
                try:
                    if (
                        candidate_path.is_symlink()
                        or candidate_path.stat().st_size > 1024 * 1024
                    ):
                        continue
                    candidate_value = json.loads(
                        candidate_path.read_text(encoding="utf-8")
                    )
                    if candidate_value.get("candidate_ref") == item.get(
                        "branch_id"
                    ) and candidate_value.get("alpha_id") == item.get(
                        "candidate_alpha_id"
                    ):
                        candidate_record = candidate_value
                        break
                except (OSError, ValueError, AttributeError):
                    continue
        candidate_metrics = candidate_record.get("metrics", {})
        if not isinstance(candidate_metrics, dict):
            candidate_metrics = {}
        metric_deltas = {
            key: candidate_metrics[key] - value
            for key, value in source_metrics.items()
            if isinstance(candidate_metrics.get(key), (int, float))
            and not isinstance(candidate_metrics.get(key), bool)
        }
        extra = {
            "objective": item.get("objective"),
            "rationale": item.get("rationale"),
            "changes": item.get("changes", []),
            "source_metrics": source_metrics,
            "candidate_metrics": candidate_metrics,
            "metric_deltas": metric_deltas,
            "source_settings": source_details.get("settings", {}),
            "candidate_settings": item.get("effective_settings", {}),
            "candidate_failures": candidate_record.get("failures", []),
            "candidate_pending": candidate_record.get("pending", []),
            "source_snapshot_ref": item.get("source_snapshot_ref"),
        }
    if storage_kind in {"super_run", "candidate_branch"} and item.get(
        "simulation_intent_ref"
    ):
        expected = "super" if storage_kind == "super_run" else "optimization"
        try:
            admission = RecoveryInspector(root).inspect_target(
                item["simulation_intent_ref"], expected_workflow=expected
            )
            extra["recovery_status"] = admission["status"]
            extra["recovery_journal_ref"] = admission["journal_ref"]
        except (RecoveryError, OSError, TypeError, KeyError, RuntimeError):
            extra["recovery_status"] = "UNRESOLVED"
    return extra
