"""Durable Regular batch discovery and retirement."""

from alpha_research.simulation.ports import CaseBinding

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.workflows.regular.contracts import saved_research_id

from datetime import datetime
from pathlib import Path
import re
from alpha_research.state.store import (
    atomic_write_json,
    read_json,
)
import json
from alpha_research.workflows.regular.errors import ResearchError


class BatchRepository:
    @staticmethod
    def platform_binding(batch_dir):
        context = read_json(Path(batch_dir) / "batch_context.json")
        if not isinstance(context, dict):
            raise ResearchError("batch platform identity is unavailable")
        return CaseBinding(context.get("platform_case_key"), context.get("platform_run_id"))

    @staticmethod
    def decision_identity(batch_dir):
        context = read_json(Path(batch_dir) / "batch_context.json")
        return DecisionIdentity.for_research(
            saved_research_id(context), batch_dir=batch_dir
        )

    """Find and void local drafts without constructing an Agent or provider."""

    def __init__(self, *, runs_root, case_evidence, campaigns):
        self.runs_root = Path(runs_root).resolve()
        self.case_evidence = case_evidence
        self.campaigns = campaigns

    def find_unfinished(self, *, objective=None, research_id=None):
        if not self.runs_root.exists():
            return None
        for path in self.runs_root.rglob("batch_context.json"):
            batch_dir = path.parent
            if (batch_dir / "void.json").exists():
                continue
            if objective is not None:
                context = read_json(path)
                if (
                    not isinstance(context, dict)
                    or context.get("objective") != objective
                ):
                    continue
                if research_id and context.get("research_id") not in (
                    None,
                    research_id,
                ):
                    continue
            intent_path = batch_dir / "simulation_intent.json"
            results_path = batch_dir / "results.json"
            if not results_path.exists():
                return batch_dir
            if intent_path.exists():
                try:
                    intent = json.loads(intent_path.read_text(encoding="utf-8"))
                    closed = intent.get("status") == "READ_BACK"
                except (OSError, ValueError):
                    closed = False
                if not closed:
                    return batch_dir
                prereg_path = batch_dir / "prereg.json"
                if prereg_path.exists():
                    try:
                        prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
                        if prereg.get("remedy_reference"):
                            diagnosis = json.loads(
                                (batch_dir / "diagnosis.json").read_text(
                                    encoding="utf-8"
                                )
                            )
                            if (diagnosis.get("remedy_outcome") or {}).get(
                                "status"
                            ) != "recorded":
                                return batch_dir
                    except (OSError, ValueError):
                        return batch_dir
            elif (batch_dir / "prereg.json").exists():
                return path.parent
        for batch_dir in self.runs_root.glob("*/*/*/*/*"):
            if (
                batch_dir.is_dir()
                and re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_dir.name)
                and not (batch_dir / "batch_context.json").exists()
                and not (batch_dir / "results.json").exists()
                and not (batch_dir / "void.json").exists()
            ):
                if objective is not None:
                    continue
                return batch_dir
        return None

    def void_batch(self, batch_dir: Path, reason: str) -> dict:
        batch_dir = Path(batch_dir).resolve()
        if not batch_dir.is_relative_to(self.runs_root.resolve()):
            raise ResearchError("batch path outside research runs")
        if not reason or not reason.strip():
            raise ResearchError("void reason is required")
        context_path = batch_dir / "batch_context.json"
        if not context_path.exists():
            # A process can stop after mkdir and before the first durable batch
            # artifact. Only this provably unsubmitted empty directory is voidable.
            relative_parts = batch_dir.relative_to(self.runs_root.resolve()).parts
            if (
                not batch_dir.is_dir()
                or len(relative_parts) != 5
                or not re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_dir.name)
            ):
                raise ResearchError(
                    "contextless batch is not a recognized batch directory"
                )
            if (
                any(
                    (batch_dir / name).exists()
                    for name in (
                        "prereg.json",
                        "simulation_intent.json",
                        "simulation_raw.json",
                        "state.json",
                        "gate.json",
                        "results.json",
                    )
                )
                or list(batch_dir.glob("probe_*_intent.json"))
                or list(batch_dir.glob("probe_*_raw.json"))
            ):
                raise ResearchError(
                    "contextless batch has submission evidence; recovery required"
                )
            record = {
                "status": "VOID",
                "reason": reason.strip(),
                "at": datetime.now().astimezone().isoformat(),
            }
            atomic_write_json(batch_dir / "void.json", record)
            return record
        probe_intents = list(batch_dir.glob("probe_*_intent.json"))
        if (
            (batch_dir / "simulation_intent.json").exists()
            or any((batch_dir / "execution").glob("*/simulation_intent.json"))
            or any(
                json.loads(path.read_text(encoding="utf-8")).get("status")
                != "READ_BACK"
                or not (
                    batch_dir / path.name.replace("_intent.json", "_raw.json")
                ).exists()
                for path in probe_intents
            )
        ):
            raise ResearchError(
                "submitted or possibly submitted batch requires recovery"
            )
        if (batch_dir / "results.json").exists():
            raise ResearchError("completed batch cannot be voided")
        record = {
            "status": "VOID",
            "reason": reason.strip(),
            "at": datetime.now().astimezone().isoformat(),
        }
        atomic_write_json(batch_dir / "void.json", record)
        context = json.loads(context_path.read_text(encoding="utf-8"))
        if (
            not isinstance(context, dict)
            or not isinstance(context.get("scope"), dict)
            or not context.get("objective")
        ):
            return record
        case_path = self.case_evidence.case_path(context["objective"], context["scope"])
        campaign = self.campaigns.get(case_path.stem)
        if campaign.get("current_batch") == str(batch_dir):
            self.campaigns.update(
                case_path.stem,
                current_batch=None,
                dataset_state="draft_voided",
                status="draft_voided",
                candidate_ledger_ref=str(case_path),
            )
        return record
