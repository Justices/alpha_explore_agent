"""Workbench child-owned lifecycle; local process evidence, never platform authority.

The lease spans CLI startup, dispatch, cleanup and receipt publication. An
abrupt exit without a terminal receipt is never considered proof of completion.
"""
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout
from datetime import datetime
from alpha_research.clock import utc_now_iso as now
from pathlib import Path

from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.paths import expand_path
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.trusted_evidence import read_trusted_json

LAUNCH_ID_ENV = "ALPHA_WORKBENCH_LAUNCH_ID"
LAUNCH_ROOT_ENV = "ALPHA_WORKBENCH_STATE_ROOT"
PROTOCOL = 1


def lifecycle_paths(log_dir, launch_id):
    if not isinstance(launch_id, str) or not re.fullmatch(r"[0-9a-f]{32}", launch_id):
        raise ValueError("invalid workbench launch ID")
    directory = Path(log_dir)
    paths = tuple(directory / (launch_id + suffix) for suffix in
                  (".launch.json", ".child.json", ".child.lock"))
    if any(path.is_symlink() for path in (directory, directory.parent,
                                         directory.parent.parent, *paths)):
        raise ValueError("workbench lifecycle symlink forbidden")
    return paths


def exit_acknowledged(row, workspace):
    """Local operator confirmation applies to exactly one superseded launch."""
    launch_id = row.get("launch_id")
    if (row.get("status") != "execution_unknown" or not row.get("exit_acknowledged_at")
            or row.get("exit_acknowledged_launch_id", launch_id) != launch_id
            or row.get("old_process_may_be_running")):
        return False
    try:
        manifest, _, _ = lifecycle_paths(Path(workspace) / "state/logs/workbench", launch_id)
        saved = read_trusted_json(manifest, label="acknowledged launch")
        if not isinstance(saved, dict):
            return False
        confirmed_at = datetime.fromisoformat(row["exit_acknowledged_at"])
        if saved.get("started_at") and confirmed_at < datetime.fromisoformat(saved["started_at"]):
            return False
    except (OSError, RuntimeError, ValueError, TypeError):
        return False
    # Older confirmations have only a timestamp on the task. The supervisor
    # also retired the matching manifest under both locks in that version.
    return (saved.get("status") == "superseded"
            and saved.get("launch_id") == launch_id and saved.get("task_id") == row["task_id"])


def read_receipt(path, launch_id):
    if path.is_symlink():
        raise ValueError("workbench lifecycle receipt symlink forbidden")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("invalid workbench lifecycle receipt")
    row = json.loads(path.read_text(encoding="utf-8"))
    if (not is_sealed_state(row) or type(row.get("protocol")) is not int
            or row["protocol"] != PROTOCOL or row.get("launch_id") != launch_id
            or type(row.get("pid")) is not int or row["pid"] <= 0
            or not isinstance(row.get("started_at"), str)
            or row.get("status") not in ("running", "exited")):
        raise ValueError("invalid workbench lifecycle identity")
    if row["status"] == "exited" and (
            not isinstance(row.get("finished_at"), str)
            or type(row.get("exit_code")) is not int
            or not isinstance(row.get("outcome"), dict)
            or row["outcome"].get("status") not in ("exited", "failed")
            or row["outcome"].get("exit_code") != row["exit_code"]):
        raise ValueError("invalid workbench lifecycle terminal receipt")
    return row


def project_outcome(exit_code, stdout, workflow, root):
    """Same allowlisted CLI result projection for the parent and child receipt."""
    outcome = {"status": "failed", "workflow": workflow, "exit_code": exit_code}
    try:
        if isinstance(stdout, str):
            report = json.loads(stdout)
            if isinstance(report, dict):
                report_status = report.get("status")
                if workflow == "optimization_plan" and report.get("source_id"):
                    report_status = report_status or "source_captured"
                if isinstance(report_status, str):
                    outcome["status"] = "exited" if exit_code == 0 else "failed"
                    outcome["result_status"] = report_status
                    if workflow == "regular":
                        outcome["campaign_status"] = report_status
                    for key in (
                        "campaign_id", "run_id", "branch_id", "branch_ref",
                        "source_alpha_id", "candidate_alpha_id", "candidate_id",
                        "candidate_ref", "preferred_ref", "alpha_id", "batch_id",
                        "iteration_session_id", "iterations_completed", "iteration_budget", "iteration_status",
                        "iteration_stop_reason", "iteration_ref", "record_ref", "report_ref",
                        "simulation_intent_ref", "receipt_ref", "readback_ref", "audit_ref",
                        "candidate_status", "preferred_status", "proposal_sha256",
                        "candidate_definition_sha256", "policy_sha256",
                        "eligible_alpha_count", "unresolved_count",
                        "simulation_invoked", "alpha_submission_invoked",
                        "source_unchanged_verified", "plan_id", "source_id", "source_type",
                        "source_ref", "snapshot_ref", "details_sha256",
                        "source_properties_sha256", "coverage_complete", "dataset_count",
                        "combination_count", "requested", "allowed_delays", "region", "delay",
                        "execution_session_ref", "workflow_outcome",
                        "control_task_id", "control_status", "recovery_receipt_ref", "explicit_continuation_required",
                        "cognition_result_ref", "catalog_sha256",
                    ):
                        value = report.get(key)
                        if isinstance(value, (str, int, float, bool, dict, list)):
                            outcome[key] = value
                    if workflow == "regular_plan":
                        datasets = report.get("datasets")
                        unresolved = report.get("unresolved")
                        if isinstance(datasets, list):
                            outcome["dataset_count"] = len(datasets)
                            outcome["combination_count"] = sum(
                                len(item.get("combinations", []))
                                for item in datasets if isinstance(item, dict)
                                and isinstance(item.get("combinations"), list))
                        if isinstance(unresolved, list):
                            outcome["unresolved_count"] = len(unresolved)
                        if isinstance(report.get("plan_id"), str):
                            outcome["record_ref"] = str(
                                root / "state" / "research_v1_1" / "plans"
                                / f"{report['plan_id']}.json")
    except (ValueError, TypeError, AttributeError):
        pass
    if outcome["status"] == "failed" and exit_code == 0:
        outcome["result_status"] = "process_result_unreadable"
    return outcome


def run_child(main):
    """Validate the process boundary before entering the shared launch lifecycle."""
    launch_id = os.environ.get(LAUNCH_ID_ENV)
    root_value = os.environ.get(LAUNCH_ROOT_ENV)
    if launch_id is None and root_value is None:
        return main()
    if not launch_id or not root_value:
        raise ValueError("incomplete workbench lifecycle binding")
    root = expand_path(root_value).resolve()
    # Bind the child to the exact state root supplied on the actual CLI.
    args = sys.argv[1:]
    if args.count("--state-root") != 1:
        raise ValueError("workbench child requires an explicit state root")
    index = args.index("--state-root")
    if index + 1 >= len(args) or expand_path(args[index + 1]).resolve() != root:
        raise ValueError("workbench child state root mismatch")
    # Descendants are not independent launches.
    os.environ.pop(LAUNCH_ID_ENV, None)
    os.environ.pop(LAUNCH_ROOT_ENV, None)
    return LaunchExecution(root, launch_id).run(main)


class LaunchExecution:
    """Own one local execution lease and publish a sealed terminal receipt."""
    def __init__(self, root, launch_id):
        self.root = Path(root).resolve()
        self.launch_id = launch_id

    def run(self, main):
        root, launch_id = self.root, self.launch_id
        manifest, receipt, lease = lifecycle_paths(root / "state" / "logs" / "workbench", launch_id)
        with SingleWriterLock(lease):
            saved = json.loads(manifest.read_text(encoding="utf-8"))
            if (saved.get("launch_id") != launch_id
                    or saved.get("lifecycle_protocol") != PROTOCOL
                    or saved.get("status") not in ("starting", "running")
                    or receipt.exists() or not isinstance(saved.get("workflow"), str)):
                raise ValueError("workbench child launch not admitted or already used")
            row = {"protocol": PROTOCOL, "launch_id": launch_id,
                   "pid": os.getpid(), "started_at": now(), "status": "running"}
            write_sealed_json(receipt, row)
            output = io.StringIO()
            # Abnormal termination leaves a running receipt, never a fabricated exit.
            with redirect_stdout(output):
                code = main()
            if type(code) is not int:
                raise ValueError("CLI did not return an exit code")
            stdout = output.getvalue()
            outcome = project_outcome(code, stdout, saved["workflow"], root)
            write_sealed_json(receipt, {
                **row, "status": "exited", "finished_at": now(),
                "exit_code": code, "outcome": outcome,
            })
        try:
            sys.stdout.write(stdout)
            sys.stdout.flush()
        except BrokenPipeError:
            # Parent is gone, but local result evidence is durable.
            pass
        return code
