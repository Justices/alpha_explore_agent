"""Finish a one-POST pilot from its saved BRAIN readback and model response."""

from alpha_research.workflows.regular.dataset_review import DatasetReviewService
from alpha_research.knowledge.distillation import ResearchLogDistiller
from alpha_research.qualification.diagnostics import ResearchDiagnostics
import hashlib
from pathlib import Path

from alpha_research.application.model_factory import build_model_invocations
from alpha_research.application.model_factory import build_model_runtime
from alpha_research.integrations.model.evidence import check_trusted_path
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.qualification.pool import pool_snapshot
from alpha_research.orchestration.recovery.workflow import RecoveryCoordinator
from alpha_research.orchestration.recovery.task import TaskRecoveryService
from alpha_research.application.regular_composition import build_campaign_execution
from alpha_research.orchestration.recovery.contracts import RecoveryError
from alpha_research.orchestration.contracts.workflow import (
    project_existing_qualification,
)
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import verify_prereg


class SavedPilotAttribution:
    def attribute_saved_batch(self, batch, result):
        raise RecoveryError("saved Pilot batch attribution is missing")


class SavedPilotDecisions:
    def __init__(self, recorder, research_id, call_id):
        self.recorder = recorder
        self.research_id = research_id
        self.call_id = call_id

    def decide(self, task, context, *, identity):
        if identity.research_id != self.research_id or identity.batch_dir is None:
            raise RecoveryError("saved Pilot decision belongs to a different research")
        return self.recorder.replay_saved_decision(
            self.research_id,
            self.call_id,
            task=task,
            context=context,
            batch_dir=identity.batch_dir,
        )


class SavedPilotEvidence:
    """Only local reads and verified response replay are exposed to recovery."""

    def __init__(self, root, task, config, call_id):
        self.runs_root = root / "runs"
        self.stop_flag = None
        self.simulation_slots = 1
        self.batches = None
        self.attribution = SavedPilotAttribution()
        self.request = task["request"]
        self.research_id = (task.get("research_identity") or {}).get("research_id")
        self.call_id = call_id
        self.recorder = build_model_invocations(
            build_model_runtime(config["model"]),
            root / "state",
            governance=config["model_governance"],
        )
        self.decisions = SavedPilotDecisions(self.recorder, self.research_id, call_id)
        self.dataset_reviews = DatasetReviewService(
            runs_root=self.runs_root,
            state_root=root,
            decisions=self.decisions,
            attribution=self.attribution,
            distiller=ResearchLogDistiller(ResearchDiagnostics()),
            execute_optimization=None,
            recover_optimization=None,
        )

    def resume(self, batch_dir):
        batch = check_trusted_path(Path(batch_dir), label="pilot batch directory")
        if not batch.is_relative_to(self.runs_root):
            raise RecoveryError("Pilot batch is outside the saved runs directory")

        def read(name):
            path = check_trusted_path(batch / name, label="pilot batch evidence")
            return read_strict_object(path, name, error_type=RecoveryError)

        context = read("batch_context.json")
        prereg = read("prereg.json")
        state = read("state.json")
        intent = read("simulation_intent.json")
        result = read("results.json")
        raw = read("simulation_raw.json")
        prereg_digest = hashlib.sha256((batch / "prereg.json").read_bytes()).hexdigest()
        alphas = result.get("alpha_ids")
        expressions = [row["expression"] for row in prereg["variants"]]
        settings = intent.get("settings")
        if (
            not isinstance(self.research_id, str)
            or self.research_id != context.get("research_id")
            or not verify_prereg(batch / "prereg.json", state)
            or (intent.get("metadata") or {}).get("prereg_sha256") != prereg_digest
            or intent.get("status") != "READ_BACK"
            or settings != prereg.get("simulation_settings")
            or not isinstance(settings, dict)
            or any(
                settings.get(key) != self.request[key]
                for key in ("region", "delay", "universe")
            )
            or self.request["dataset_ids"] != [prereg.get("dataset_id")]
            or self.request["objective"] != prereg.get("objective")
            or not isinstance(alphas, list)
            or not 1 <= len(alphas) <= 8
            or len(alphas) != len(expressions)
            or any(not isinstance(alpha, str) or not alpha for alpha in alphas)
            or len(set(alphas)) != len(alphas)
            or intent.get("alpha_ids") != alphas
            or result.get("child_batches") is not None
            or result.get("attribution_status") != "complete"
        ):
            raise RecoveryError("Pilot requires a verified, attributed READ_BACK batch")
        rows = raw.get("alpha_results")
        if (
            not isinstance(rows, list)
            or len(rows) != len(alphas)
            or any(
                not isinstance(row, dict)
                or row.get("success") is not True
                or row.get("expression") != expression
                or row.get("alpha_id") != alpha
                for row, expression, alpha in zip(rows, expressions, alphas)
            )
        ):
            raise RecoveryError(
                "Pilot raw simulation receipt differs from preregistration"
            )
        return result


class SavedPilotProjection:
    def __init__(self, root, config):
        self.root = root
        self.config = config

    def run(self, workflow, step, request, checkpoints, context=None):
        if workflow != "regular":
            raise RecoveryError("saved Pilot projection supports Regular only")
        if step == "qualify":
            return project_existing_qualification(workflow, checkpoints)
        if step == "collect":
            return {
                "mode": "supervised_local_real_pilot",
                "production_release_authorized": False,
                "qualification": checkpoints["qualify"],
                "dataset_reviews": checkpoints["execute"]["dataset_reviews"],
                "pool": pool_snapshot(self.root, self.config),
            }
        raise RecoveryError(
            "saved Pilot projection requires a verified execute checkpoint"
        )


def recover_saved_pilot(root, task_id, call_id, config):
    runner = ControlTaskService(
        root, adapter=SavedPilotProjection(root, config), config=config
    )
    task = runner.load(task_id)
    workspace = runner.bindings.workspace_for((task)["task_id"])
    runner = ControlTaskService(
        root, adapter=SavedPilotProjection(workspace, config), config=config
    )
    if (
        task["workflow"] != "regular"
        or (task["checkpoints"].get("validate") or {}).get("mode")
        != "supervised_local_real_pilot"
    ):
        raise RecoveryError(
            "saved-review recovery supports supervised Local Regular Pilot only"
        )
    if task["status"] == "COMPLETED":
        return task
    identity_path = (
        runner.tasks.root.parent / "execution_identities" / f"{task_id}.json"
    )
    document = read_strict_object(
        identity_path, "saved Pilot identity", error_type=RecoveryError
    )
    identity = document.get("identity")
    if (
        not isinstance(identity, dict)
        or document.get("identity_sha256") != fingerprint_json(identity)
        or identity.get("task_id") != task_id
        or identity.get("workflow") != "regular"
        or identity.get("request_sha256") != task["request_sha256"]
        or identity.get("model_profile_sha256") != fingerprint_json(config["model"])
        or identity.get("model_governance_policy_sha256")
        != fingerprint_json(config["model_governance"])
    ):
        raise RecoveryError(
            "saved Pilot execution identity differs from current configuration"
        )
    if task["steps"]["execute"] != "DONE":
        evidence = SavedPilotEvidence(workspace, task, config, call_id)
        TaskRecoveryService(
            RecoveryCoordinator(workspace, batches=evidence),
            campaigns=build_campaign_execution(evidence, None),
        ).recover_task(
            runner,
            task_id,
            expected_workflow="regular",
            saved_pilot=True,
        )
    elif not task.get("reconciliation"):
        raise RecoveryError("saved Pilot projection is missing a coordinator receipt")
    return runner.resume(task_id)
