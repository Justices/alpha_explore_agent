"""Inspect existing research and bind its evidence without moving or re-signing it."""

from dataclasses import dataclass
import json
from pathlib import Path
import re

from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.simulation.intent import SimulationIntent
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.workspaces import WorkspaceBinding, SharedWorkspaceLease
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.workflows.regular.campaign import campaign_can_resume


@dataclass(frozen=True)
class ResearchOwnership:
    binding: WorkspaceBinding
    workflow: str
    target: str
    command: tuple[str, ...]
    original_models_json: str | None = None


class ResearchOwnershipInspector:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def inspect(
        self, target, workflow, task_id, *, control_target=None, allow_closed=False
    ):
        if workflow not in {"regular", "super", "optimization"} or not isinstance(
            target, str
        ):
            raise ValueError("research ownership requires a workflow and saved target")
        refs, sessions, read_refs = set(), set(), set()
        campaign_id = (
            target
            if workflow == "regular" and re.fullmatch(r"[0-9a-f]{32}", target)
            else None
        )
        path = None if campaign_id else self._path(target)
        if control_target is not None:
            report = RecoveryCoordinator(self.root).inspect_target(
                path, expected_workflow=workflow, control_target=control_target
            )
            if report["status"] not in {"RECOVERABLE", "COMPLETED"}:
                raise ValueError("saved control recovery evidence is unresolved")
        if workflow == "regular" and path is not None:
            context = self._object(path / "batch_context.json")
            research_id = context.get("research_id")
            if isinstance(research_id, str) and research_id.startswith(
                "regular:campaign:"
            ):
                campaign_id = research_id.removeprefix("regular:campaign:")
        if campaign_id:
            campaign_path, campaign = CampaignRepository(
                self.root, ResearchRecordStore(self.root)
            ).load(campaign_id)
            if not allow_closed and not campaign_can_resume(campaign):
                raise ValueError("saved Campaign has no recoverable work")
            research_id = "regular:campaign:" + campaign_id
            refs.add(campaign_path)
            self._batches(research_id, refs, sessions)
            reviews = campaign_path.parent / "dataset_reviews" / campaign_id
            if reviews.exists():
                refs.add(reviews)
                for review_path in reviews.rglob("review.json"):
                    review = self._object(review_path)
                    if isinstance(review.get("optimization_intent_ref"), str):
                        intent_path = self._path(review["optimization_intent_ref"])
                        intent = SimulationIntent.from_record(
                            self._object(intent_path)
                        ).snapshot
                        if intent["workflow"] != "optimization" or intent[
                            "run_id"
                        ] != review.get("optimization_run_id"):
                            raise ValueError("Dataset optimization ownership changed")
                        refs.add(intent_path)
                        runner = intent["metadata"]["runner"]
                        sessions.add((runner["case_key"], runner["run_id"]))
            command = ("run-campaign", "--resume-campaign=" + campaign_id)
            target = campaign_id
        else:
            report = RecoveryCoordinator(self.root).inspect_target(
                path, expected_workflow=workflow, control_target=control_target
            )
            if report["status"] not in {"RECOVERABLE", "COMPLETED"}:
                raise ValueError("saved recovery evidence is unresolved")
            if workflow == "regular":
                research_id = context.get("research_id")
                if not isinstance(research_id, str) or not research_id:
                    raise ValueError("saved batch has no research identity")
                self._batches(research_id, refs, sessions)
            else:
                record = SimulationIntent.from_record(self._object(path)).snapshot
                run_id = record["run_id"]
                if re.fullmatch(r"[A-Za-z0-9_-]+", run_id) is None:
                    raise ValueError("invalid native research identity")
                research_id = workflow + ":run:" + run_id
                refs.update(
                    self._path(item)
                    for item in path.parent.glob(run_id + "*")
                    if item.is_file()
                    and item.name.startswith((run_id + "_", run_id + "."))
                )
                runner = record["metadata"]["runner"]
                sessions.add((runner["case_key"], runner["run_id"]))
                store = ResearchRecordStore(self.root)
                kind = "super_run" if workflow == "super" else "candidate_branch"
                identity = "run_id" if workflow == "super" else "branch_id"
                for row in store.list(kind):
                    if row.get("run_id") == run_id:
                        refs.add(store.path_for(kind, row[identity]))
                        if workflow == "optimization":
                            source = store.get("optimization_source", row["source_id"])
                            snapshot = self._path(source["snapshot_ref"])
                            if (
                                source["alpha_id"] != row["source_alpha_id"]
                                or source["details_sha256"]
                                != row["source_snapshot_sha256"]
                                or snapshot != self._path(row["source_snapshot_ref"])
                                or fingerprint_json(self._object(snapshot))
                                != source["details_sha256"]
                            ):
                                raise ValueError("Optimization source lineage changed")
                            read_refs.update(
                                (
                                    store.path_for(
                                        "optimization_source", source["source_id"]
                                    ),
                                    snapshot,
                                )
                            )
                refs.add(path)
            target = str(path)
            command = ("recover-workflow", "--workflow=" + workflow, target)
        model_selections = []
        for manifest in (self.root / "state/logs/workbench").glob("*.launch.json"):
            saved = self._object(manifest)
            values = {
                saved.get("campaign_id"),
                saved.get("run_id"),
                saved.get("simulation_intent_ref"),
            }
            outcome = saved.get("outcome") or {}
            values.update(
                outcome.get(key)
                for key in ("campaign_id", "run_id", "simulation_intent_ref")
            )
            if target in values or research_id.rsplit(":", 1)[-1] in values:
                refs.add(manifest)
                if isinstance(saved.get("models"), dict):
                    model_selections.append(saved["models"])
        if model_selections and any(
            item != model_selections[0] for item in model_selections
        ):
            raise ValueError("saved research has conflicting model selections")
        # Descendants are already owned by their batch directory.
        references = tuple(
            sorted(
                str(path.relative_to(self.root).as_posix())
                for path in refs
                if not any(
                    path != parent and path.is_relative_to(parent) for parent in refs
                )
            )
        )
        binding = WorkspaceBinding(
            self.root,
            task_id,
            "shared",
            research_id,
            references,
            tuple(sorted(sessions)),
            tuple(sorted(path.relative_to(self.root).as_posix() for path in read_refs)),
        )
        return ResearchOwnership(
            binding,
            workflow,
            target,
            command,
            json.dumps(model_selections[0], sort_keys=True)
            if model_selections
            else None,
        )

    def _batches(self, research_id, refs, sessions):
        for context_path in (self.root / "runs").rglob("batch_context.json"):
            context = self._object(context_path)
            if context.get("research_id") == research_id:
                refs.add(context_path.parent)
                self._session(context, sessions)

    def _path(self, value):
        path = Path(value).expanduser().absolute()
        if not path.is_relative_to(self.root):
            raise ValueError("research evidence is outside this workspace")
        current = self.root
        for part in path.relative_to(self.root).parts:
            current /= part
            if part == ".." or current.is_symlink():
                raise ValueError("research evidence path is unsafe")
        if not current.exists():
            raise ValueError("research evidence is missing")
        return current.resolve()

    def _object(self, path):
        return read_strict_object(self._path(path), "research evidence")

    @staticmethod
    def _session(context, sessions):
        case, run = context.get("platform_case_key"), context.get("platform_run_id")
        if not all(isinstance(item, str) and item for item in (case, run)):
            raise ValueError("saved batch has no platform session identity")
        sessions.add((case, run))


class ResearchOwnershipMigration:
    def __init__(self, tasks):
        self.tasks = tasks

    def fence(self, ownership, selection):
        """The supervisor calls this under its admission lease, before launch."""
        if (
            ownership.original_models_json is not None
            and (selection is not None or ownership.workflow == "regular")
            and json.loads(ownership.original_models_json) != selection
        ):
            raise ValueError("recovery must use the saved research model selection")
        binding = ownership.binding
        with SharedWorkspaceLease(binding.root):
            for ref in binding.references:
                if ref.endswith(".launch.json"):
                    path = binding.root / ref
                    saved = read_strict_object(path, "original launch manifest")
                    if saved.get("status") in {
                        "starting",
                        "running",
                        "execution_unknown",
                    }:
                        atomic_write_json(path, {**saved, "status": "superseded"})
