"""Validate a requested task recovery against its locked workflow evidence."""

from pathlib import Path
from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS, validate_cognition_admission
from alpha_research.domain.research_contract import require_current_research_contract

from alpha_research.orchestration.recovery.inspection import RecoveryInspector
from alpha_research.orchestration.recovery.intent_path import recovery_intent_path
from alpha_research.state.records import ResearchRecordStore
from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.workflows.regular.campaign.preflight import require_batch_recovery, require_recovery
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget


class TaskRecoveryPlanner:
    def cli_command(self, binding, row, args):
        workspace = binding.root
        if row["workflow"] in COGNITION_WORKFLOWS:
            if list(args.command_arguments) != row["args"]:
                raise ValueError("cognition recovery must preserve the original command")
            return self.command(binding, row, row["task_id"], row["workflow"])
        control_target = None
        if args.command == "run-campaign" and getattr(args, "resume_campaign", None):
            _, workflow = self.command(binding, row, args.resume_campaign, "regular",
                                       continuous=getattr(args, "continuous", False),
                                       attribution_only=getattr(args, "attribution_only", False))
            return list(args.command_arguments), workflow
        if args.command == "recover-task":
            control = ControlTaskService(binding.shared_root)
            control_target = ControlRecoveryTarget.load(
                control, args.task_id, workspace, expected_workflow=row["workflow"]
            )
            target = control_target.reference
        else:
            target = next(
                (
                    getattr(args, key, None)
                    for key in ("batch_dir", "intent_path", "target")
                    if getattr(args, key, None) is not None
                ),
                None,
            )
        if target is None or args.command not in {
            "recover",
            "recover-research",
            "recover-workflow",
            "recover-task",
        }:
            raise ValueError(
                "an existing research task requires an explicit recovery command"
            )
        expected = getattr(args, "workflow", row["workflow"])
        if expected != row["workflow"]:
            raise ValueError("recovery workflow conflicts with the original task")
        if not binding.owns(target):
            raise ValueError("recovery target belongs to another research")
        report = RecoveryInspector(workspace).inspect_target(
            target, expected_workflow=expected, control_target=control_target
        )
        if report["status"] not in {"RECOVERABLE", "COMPLETED"}:
            raise ValueError("saved evidence cannot be recovered")
        if expected == "regular":
            require_batch_recovery(workspace, target)
        return list(
            args.command_arguments
        ), expected if expected == "regular" else expected + "_recovery"

    def command(self, binding, row, target, workflow, *, continuous=False, attribution_only=False):
        if type(attribution_only) is not bool or (attribution_only and
                (workflow != "regular" or continuous or Path(target).is_absolute())):
            raise ValueError("独立归因只能用于原 Regular Campaign")
        workspace = binding.root
        if type(continuous) is not bool or (continuous and (workflow != "regular" or Path(target).is_absolute())):
            raise ValueError("continuous recovery requires a Regular Campaign")
        if workflow != row["workflow"]:
            raise ValueError("recovery workflow conflicts with the original task")
        if workflow in COGNITION_WORKFLOWS:
            if target != row["task_id"] or continuous:
                raise ValueError("cognition recovery requires its original task ID")
            validate_cognition_admission(workflow, row["args"], row["models"], row["slots"])
            return list(row["args"]), workflow
        if workflow == "regular":
            if isinstance(target, str) and Path(target).is_absolute():
                if not binding.owns(target):
                    raise ValueError("Regular batch belongs to another research")
                report = RecoveryInspector(workspace).inspect_target(
                    target, expected_workflow=workflow
                )
                if report["status"] not in {"RECOVERABLE", "COMPLETED"}:
                    raise ValueError("saved Regular batch cannot be recovered")
                require_batch_recovery(workspace, target)
                return ["recover-workflow", "--workflow=regular", target], workflow
            path, campaign = CampaignRepository(
                workspace, ResearchRecordStore(workspace)
            ).load(target)
            if not binding.owns(path):
                raise ValueError("Campaign belongs to another research")
            require_current_research_contract(campaign)
            require_recovery(workspace, campaign, attribution_only=attribution_only)
            if attribution_only:
                return ["run-campaign", "--resume-campaign=" + target, "--attribution-only"], workflow
            if not campaign_can_resume(campaign) and not continuous:
                raise ValueError("campaign has no recoverable batches")
            return ["run-campaign", "--resume-campaign=" + target] + (["--continuous"] if continuous else []), workflow
        if workflow in {"super", "optimization"}:
            path = recovery_intent_path(workspace, target)
            if not binding.owns(path):
                raise ValueError("recovery target belongs to another research")
            admission = RecoveryInspector(workspace).inspect_target(
                path, expected_workflow=workflow
            )
            if admission["status"] != "RECOVERABLE":
                raise ValueError("simulation receipt cannot be recovered")
            return [
                "recover-workflow",
                "--workflow=" + workflow,
                str(path),
            ], workflow + "_recovery"
        raise ValueError("planning tasks cannot be resumed")
