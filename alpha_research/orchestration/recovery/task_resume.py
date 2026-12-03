"""Validate a requested task recovery against its locked workflow evidence."""

from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.orchestration.tasks.launch_evidence import recovery_intent_path
from alpha_research.state.records import ResearchRecordStore
from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.orchestration.engine import MainOrchestrator
from alpha_research.state.task_workspace import task_identity


class TaskRecoveryPlanner:
    def cli_command(self, workspace, row, args):
        if args.command == "run-campaign" and getattr(args, "resume_campaign", None):
            _, workflow = self.command(workspace, row, args.resume_campaign, "regular")
            return list(args.command_arguments), workflow
        if args.command == "recover-task":
            shared, _ = task_identity(workspace)
            control = MainOrchestrator(shared)
            task = control.load(args.task_id)
            if control.execution_workspace(task) != workspace:
                raise ValueError(
                    "control-plane task belongs to another execution workspace"
                )
            target = (task.get("recovery_target") or {}).get("ref")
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
        report = RecoveryCoordinator(workspace).inspect_target(
            target, expected_workflow=expected
        )
        if report["status"] != "RECOVERABLE":
            raise ValueError("saved evidence cannot be recovered")
        return list(
            args.command_arguments
        ), expected if expected == "regular" else expected + "_recovery"

    def command(self, workspace, row, target, workflow):
        if workflow != row["workflow"]:
            raise ValueError("recovery workflow conflicts with the original task")
        if workflow == "regular":
            _, campaign = CampaignRepository(
                workspace, ResearchRecordStore(workspace)
            ).load(target)
            if not campaign_can_resume(campaign):
                raise ValueError("campaign has no recoverable batches")
            return ["run-campaign", "--resume-campaign=" + target], workflow
        if workflow in {"super", "optimization"}:
            path = recovery_intent_path(workspace, target)
            admission = RecoveryCoordinator(workspace).inspect_target(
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
