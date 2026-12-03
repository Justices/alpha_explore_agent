"""Read-only classification of a saved Regular batch's execution evidence."""

from pathlib import Path

from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.simulation.repository import IntentRepository
from alpha_research.state.store import read_json


class BatchEvidenceInspector:
    def __init__(self, batch_dir):
        self.batch_dir = Path(batch_dir)
        self.intents = IntentRepository(self.batch_dir)
        self.receipts = SimulationReceiptStore(self.intents)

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

    def _completed_probes(self):
        names = {path.name for path in self.batch_dir.iterdir()}
        if names.intersection(
            {
                "simulation_intent.json",
                "simulation_raw.json",
                "results.json",
                "gate.json",
                "void.json",
            }
        ):
            return False
        plan = read_json(self.batch_dir / "probe_plan.json")
        probes = plan.get("probes") if isinstance(plan, dict) else None
        if not isinstance(probes, list) or not probes:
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
