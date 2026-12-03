"""Control-task audit events project identifiers and evidence, never raw prompts."""

from alpha_research.orchestration.evidence.journal import ExecutionEventJournal
from alpha_research.state.fingerprint import fingerprint_json


class ControlTaskEvents:
    def __init__(self, state_root):
        self.state_root = state_root

    def emit(
        self,
        task,
        event_type,
        *,
        step=None,
        payload=None,
        research_id=None,
        projection_id=None,
    ):
        domain = event_type.partition(".")[0]
        return ExecutionEventJournal(self.state_root, task.task_id).append(
            workflow=domain
            if domain in {"regular", "super", "optimization"}
            else task.workflow,
            event_type=event_type,
            research_id=research_id
            or (task.research_identity or {}).get("research_id"),
            step=step,
            payload=payload or {},
            event_id=projection_id,
        )

    def transitioned(self, task):
        self.emit(
            task,
            "task.transition",
            projection_id=self._projection_id(task, "transition", task.revision),
            payload={
                "status": task.status,
                "steps": {row.name: row.status for row in task.checkpoints},
                "budget": task.budget.record(),
                "failure": {
                    "step": task.failure.get("step"),
                    "reason_sha256": fingerprint_json(
                        {"reason": task.failure.get("reason")}
                    ),
                }
                if task.failure is not None
                else None,
                "checkpoint_names": sorted(task.checkpoint_outcomes()),
            },
        )

    @staticmethod
    def _projection_id(task, kind, identity):
        return fingerprint_json(
            {"task_id": task.task_id, "kind": kind, "identity": identity}
        )[:32]

    def project(self, task):
        """Repair missing checkpoint events from durable state without executing work."""
        self.transitioned(task)
        for checkpoint in task.checkpoints:
            if checkpoint.status == "DONE":
                digest = fingerprint_json(checkpoint.outcome)
                self.emit(
                    task,
                    "task.step_completed",
                    step=checkpoint.name,
                    projection_id=self._projection_id(task, checkpoint.name, digest),
                    payload={
                        "outcome_sha256": digest,
                        "outcome": self.outcome_trace(checkpoint.outcome),
                    },
                )
        if task.status == "COMPLETED":
            self.emit(
                task,
                "task.completed",
                projection_id=self._projection_id(
                    task, "completed", task.request_sha256
                ),
                payload={
                    "steps": {row.name: row.status for row in task.checkpoints},
                    "budget": task.budget.record(),
                    "research_id": (task.research_identity or {}).get("research_id"),
                },
            )

    @staticmethod
    def outcome_trace(outcome):
        allowed = (
            "status",
            "campaign_id",
            "run_id",
            "branch_id",
            "alpha_id",
            "source_alpha_id",
            "candidate_alpha_id",
            "candidate_id",
            "candidate_status",
            "preferred_status",
            "record_ref",
            "state_path",
            "report_ref",
            "simulation_intent_ref",
            "readback_ref",
            "candidate_ref",
            "preferred_ref",
            "batches_completed",
        )
        summary = {key: outcome[key] for key in allowed if key in outcome}
        for key in (
            "candidate_ref",
            "preferred_ref",
            "record_ref",
            "state_path",
            "report_ref",
            "simulation_intent_ref",
            "readback_ref",
        ):
            if key in summary and not isinstance(summary[key], str):
                summary.pop(key)
        return summary
