"""Discover and retire Regular batches across a research workspace."""

from datetime import datetime
from pathlib import Path
import json
import re

from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.batch_evidence import BatchEvidenceInspector


class BatchCatalog:
    """Find and void local drafts without constructing an Agent or provider."""

    def __init__(self, *, runs_root, case_evidence=None, cases=None):
        self.runs_root = Path(runs_root).resolve()
        self.case_evidence = case_evidence
        self.cases = cases

    def find_unfinished(self, *, objective=None, research_id=None):
        return next(
            iter(self.unfinished(objective=objective, research_id=research_id)), None
        )

    def unfinished(self, *, objective=None, research_id=None):
        if not self.runs_root.exists():
            return
        for path in sorted(self.runs_root.rglob("batch_context.json")):
            context = read_json(path)
            if objective is not None and (
                not isinstance(context, dict) or context.get("objective") != objective
            ):
                continue
            if research_id is not None and (
                not isinstance(context, dict)
                or context.get("research_id") != research_id
            ):
                continue
            if not BatchEvidenceInspector(path.parent).is_closed():
                yield path.parent
        if objective is None and research_id is None:
            for batch_dir in sorted(self.runs_root.glob("*/*/*/*/*")):
                if (
                    batch_dir.is_dir()
                    and re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_dir.name)
                    and not (batch_dir / "batch_context.json").exists()
                    and not (batch_dir / "void.json").exists()
                ):
                    yield batch_dir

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
        BatchRepository(batch_dir).record_retirement(reason.strip())
        context = json.loads(context_path.read_text(encoding="utf-8"))
        if (
            not isinstance(context, dict)
            or not isinstance(context.get("scope"), dict)
            or not context.get("objective")
        ):
            return record
        case_path = self.case_evidence.case_path(context["objective"], context["scope"])
        case = self.cases.get(case_path.stem)
        if case is not None:
            self.cases.void_batch(case_path.stem, batch_dir)
        return record

    def finish_field_batch(self, batch_dir):
        repository = BatchRepository(batch_dir)
        batch = repository.record_results()
        if batch.context.memory_account_namespace is not None:
            from alpha_research.workflows.regular.mechanism_memory import publish_history
            from alpha_research.observability import get_logger
            try:
                publish_history(batch)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, ResearchError) as exc:
                get_logger(__name__).warning("研究记忆共享发布未完成 error=%s", type(exc).__name__)
        if batch.result_status in {"complete", "no_signal_hypothesis"}:
            case_path = self.case_evidence.case_path(
                batch.context.objective, batch.context.scope
            )
            self.cases.complete_batch(case_path.stem, batch.context.batch_dir)
        return batch
