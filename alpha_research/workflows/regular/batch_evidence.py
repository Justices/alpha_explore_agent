"""Read-only classification of a saved Regular batch's execution evidence."""

from pathlib import Path

from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.simulation.repository import IntentRepository
from alpha_research.state.store import read_json
from alpha_research.state.store import verify_prereg
import hashlib


class BatchEvidenceInspector:
    def __init__(self, batch_dir):
        self.batch_dir = Path(batch_dir)
        self.intents = IntentRepository(self.batch_dir)
        self.receipts = SimulationReceiptStore(self.intents)

    def is_closed(self):
        """Inspect durable local proof only; an unreadable marker is unresolved."""
        try:
            retired = read_json(self.batch_dir / "void.json")
            if isinstance(retired, dict) and retired.get("status") == "VOID":
                return True
            if (self.batch_dir / "field_prestudy_result.json").exists():
                from alpha_research.workflows.regular.batch_repository import BatchRepository
                from alpha_research.workflows.regular.field_prestudy import inspect_result
                from alpha_research.workflows.regular.errors import ResearchError
                try:
                    return bool(inspect_result(BatchRepository(self.batch_dir).load_context()))
                except ResearchError:
                    return False
            result = read_json(self.batch_dir / "results.json")
            if not isinstance(result, dict):
                return False
            if (self.batch_dir / "field_research_plan.json").exists():
                children = result.get("child_batches")
                if result.get("field_research_status") == "no_signal_hypothesis":
                    return self._closed_without_signal(result)
                if (
                    result.get("field_research_status") != "complete"
                    or not isinstance(children, list)
                    or not children
                ):
                    return False
                for row in children:
                    child = Path(row["batch_dir"]).absolute()
                    if (
                        not child.is_relative_to(
                            self.batch_dir.absolute() / "execution"
                        )
                        or not BatchEvidenceInspector(child).is_closed()
                    ):
                        return False
                return True
            path = self.batch_dir / "simulation_intent.json"
            intent = self.intents.load(path).snapshot
            _, receipt = self.receipts.readback(
                path, expected_count=len(intent["request"]["variants"])
            )
            if result.get("alpha_ids") != [row["alpha_id"] for row in receipt.rows]:
                return False
            prereg_path = self.batch_dir / "prereg.json"
            if not verify_prereg(
                prereg_path, read_json(self.batch_dir / "state.json")
            ) or hashlib.sha256(prereg_path.read_bytes()).hexdigest() != intent[
                "metadata"
            ].get("prereg_sha256"):
                return False
            prereg = read_json(prereg_path)
            if prereg.get("remedy_reference"):
                diagnosis = read_json(self.batch_dir / "diagnosis.json")
                return (diagnosis.get("remedy_outcome") or {}).get(
                    "status"
                ) == "recorded"
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False

    def _closed_without_signal(self, result):
        """A planning outcome is closed only with frozen, zero-POST evidence."""
        from alpha_research.workflows.regular.batch_repository import BatchRepository
        from alpha_research.workflows.regular.structure_research import inspect_structure_plan
        from alpha_research.workflows.regular.errors import ResearchError
        try:
            repo = BatchRepository(self.batch_dir)
            batch = repo.get()
            plan_path = self.batch_dir / "field_research_plan.json"
            result_path = self.batch_dir / "results.json"
            plan = read_json(plan_path)
            if (batch.context.field_research_version != 3
                    or batch.field_plan_sha256 != hashlib.sha256(plan_path.read_bytes()).hexdigest()
                    or batch.results_sha256 != hashlib.sha256(result_path.read_bytes()).hexdigest()
                    or not isinstance(plan, dict) or plan.get("generation_complete") is not True
                    or plan.get("groups") != [] or plan.get("variants") != []
                    or plan.get("field_failures") != []
                    or result.get("alpha_ids") != [] or result.get("child_batches") != []
                    or result.get("candidate_status") != "NO_SIGNAL_HYPOTHESIS"
                    or (self.batch_dir / "execution").exists()
                    or (any(self.batch_dir.rglob("*_intent.json"))
                        and not (batch.context.field_diagnostics_contract in ("field_diagnostics_v2", "field_diagnostics_v3")
                                 and self._completed_probes(allow_results=True)))):
                return False
            return not inspect_structure_plan(batch.context, plan)["relationships"]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ResearchError):
            return False

    def is_unsubmitted(self):
        try:
            names = {path.name for path in self.batch_dir.iterdir()}
        except OSError:
            return False
        return not (
            names.intersection(
                {
                    "simulation_intent.json",
                    "simulation_raw.json",
                    "results.json",
                    "field_prestudy_result.json",
                    "gate.json",
                    "field_research_plan.json",
                    "execution",
                }
            )
            or any(
                (name.startswith("probe_") or name.startswith("simulation_"))
                and name.endswith(
                    (
                        "_intent.json",
                        "_raw.json",
                        "_response.json",
                        "_readback.json",
                        "_handle.json",
                    )
                )
                for name in names
            )
        )

    def has_only_completed_probes(self):
        try:
            return self._completed_probes()
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def _completed_probes(self, *, allow_results=False):
        names = {path.name for path in self.batch_dir.iterdir()}
        if names.intersection(
            {
                "simulation_intent.json",
                "simulation_raw.json",
                *(("results.json",) if not allow_results else ()),
                "gate.json",
                "void.json",
            }
        ):
            return False
        plan = read_json(self.batch_dir / "probe_plan.json")
        probes = plan.get("probes") if isinstance(plan, dict) else None
        if not isinstance(probes, list) or not probes:
            return False
        expected_intents = {self.batch_dir / f"probe_{n}_intent.json"
                            for n in range(1, (len(probes) + 7) // 8 + 1)}
        if set(self.batch_dir.rglob("*_intent.json")) != expected_intents:
            return False
        evidence = {
            name
            for name in names
            if name.startswith("probe_")
            and name.endswith(
                (
                    "_intent.json",
                    "_raw.json",
                    "_response.json",
                    "_readback.json",
                    "_handle.json",
                )
            )
        }
        for number, offset in enumerate(range(0, len(probes), 8), start=1):
            name = f"probe_{number}_intent.json"
            path = self.batch_dir / name
            expressions = [probe["expression"] for probe in probes[offset : offset + 8]]
            intent = self.intents.load(path).snapshot
            if (
                intent["workflow"] != "diagnostic"
                or [v["expression"] for v in intent["request"]["variants"]]
                != expressions
            ):
                return False
            _, receipt = self.receipts.readback(path, expected_count=len(expressions))
            if any(
                row.get("success") is not True or row.get("expression") != expression
                for expression, row in zip(expressions, receipt.rows)
            ):
                return False
            evidence.difference_update(
                f"probe_{number}_{suffix}.json"
                for suffix in ("intent", "raw", "response", "readback")
            )
        return not evidence
