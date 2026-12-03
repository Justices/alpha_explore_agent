"""Explicit offline domain runtime for Super and Optimization contract verification.

Invokes the actual domain dispatch/intent/record code while replacing ALL
external model and gateway entrypoints with in-process scripted fakes.
Synthetic data must never be confused with real research evidence.
"""

from alpha_research.agents.decisions import DecisionResult
from alpha_research.workflows.regular.dataset_review import DatasetReviewService
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from alpha_research.errors import ResearchControlError
from alpha_research.state.store import atomic_write_json


class DomainMockGateway:
    is_offline_mock = True

    def __init__(
        self,
        region,
        source_alpha_id=None,
        *,
        lost_response=False,
        dataset_ids=None,
        category=None,
    ):
        self.region = region
        self.source_alpha_id = source_alpha_id
        self.lost_response = lost_response
        self.dataset_ids = list(dataset_ids) if dataset_ids else ["OFFLINE_DATASET"]
        self.category = category or "OTHER"
        self.calls = []

    def call(self, command, **kwargs):
        self.calls.append(command)
        if command == "get_platform_setting_options":
            return {
                "instrument_options": [
                    {
                        "InstrumentType": "EQUITY",
                        "Region": self.region,
                        "Delay": 1,
                        "Universe": ["TOP3000"],
                    }
                ]
            }
        if command == "get_simulation_settings_schema":
            return {
                "selectionHandling": {
                    "type": "choice",
                    "choices": [{"value": "POSITIVE"}],
                }
            }
        if command == "get_datasets":
            return [
                {
                    "id": dataset_id,
                    "category": self.category,
                    "region": self.region,
                    "delay": 1,
                    "universe": "TOP3000",
                    "description": "offline mock dataset",
                }
                for dataset_id in self.dataset_ids
            ]
        if command == "get_user_alphas":
            return {
                "results": [
                    {
                        "id": "OFFLINE_SUBMITTED",
                        "status": "ACTIVE",
                        "type": "REGULAR",
                        "settings": {"region": self.region, "delay": 1},
                    }
                ],
                "count": 1,
            }
        if command == "get_operators":
            return [{"name": "rank", "scope": ["SELECTION", "COMBO"]}]
        if (
            command == "get_alpha_details"
            and kwargs.get("alpha_id") == self.source_alpha_id
        ):
            return {
                "id": self.source_alpha_id,
                "type": "SUPER",
                "settings": {
                    "instrument_type": "EQUITY",
                    "region": self.region,
                    "delay": 1,
                    "universe": "TOP3000",
                },
                "selection": "rank(signal_a)",
                "combo": "rank(signal_b)",
            }
        if command == "simulate_super":
            if self.lost_response:
                raise RuntimeError("injected unknown simulation outcome")
            return {
                "results": [
                    {
                        "alpha_id": "OFFLINE_MOCK_ALPHA",
                        "details": {"id": "OFFLINE_MOCK_ALPHA", "is": {"sharpe": 1.4}},
                    }
                ],
                "runner": {"mock": True},
            }
        raise ResearchControlError("offline gateway rejected unsupported command")


class ScriptedDatasetDecisions:
    def decide(self, task, context, *, identity):
        if task != "review_dataset_results":
            raise ResearchControlError("unsupported offline Regular review task")
        return DecisionResult.create(
            identity,
            uuid4().hex,
            {
                "summary": "Synthetic review: no verified candidate selected",
                "selection": None,
            },
        )


class RegularMockAgent:
    """Scripted per-Dataset batch boundary driven by the real Campaign scheduler."""

    def __init__(self, state_root, *, lost_response=False):
        self.runs_root = Path(state_root) / "runs"
        self.stop_flag = Path(state_root) / "state" / "stop.flag"
        self.simulation_slots = 1
        self.batches = None
        self.active_batch_path = None
        self.lost_response = lost_response
        self.decisions = ScriptedDatasetDecisions()
        self.calls = 0
        self.recorder = SimpleNamespace(
            session_id="OFFLINE_SESSION", call_id="OFFLINE_REVIEW_CALL"
        )
        self.dataset_reviews = DatasetReviewService(
            runs_root=self.runs_root,
            state_root=state_root,
            decisions=self.decisions,
            attribution=None,
            execute_optimization=None,
            recover_optimization=None,
        )

    def execute(self, spec, *, execution_context=None):
        self.calls += 1
        dataset_id = spec.dataset_id
        scope = spec.scope_override
        batch = (
            self.runs_root
            / scope["region"]
            / dataset_id
            / f"offline_mock_batch_{self.calls:04d}"
        )
        self.active_batch_path = batch
        batch.mkdir(parents=True, exist_ok=True)
        intent = batch / "simulation_intent.json"
        alpha_id = f"OFFLINE_REGULAR_ALPHA_{self.calls:04d}"
        atomic_write_json(
            intent,
            {
                "workflow": "regular",
                "mode": "offline_domain_mock",
                "status": ("OUTCOME_UNKNOWN" if self.lost_response else "READ_BACK"),
                "alpha_ids": [alpha_id],
                "settings": scope,
            },
        )
        atomic_write_json(
            batch / "prereg.json",
            {
                "dataset_id": dataset_id,
                "variants": [{"expression": "rank(signal_a)"}],
                "simulation_settings": scope,
            },
        )
        context = execution_context
        if context is not None:
            context.bind_recovery_target("regular_batch", batch)
        if self.lost_response:
            raise RuntimeError("injected lost Regular mock batch response")
        atomic_write_json(
            batch / "results.json",
            {
                "alpha_ids": [alpha_id],
                "attribution_status": "complete",
                "attribution": {"summary": "Synthetic batch attribution"},
                "readback": {
                    alpha_id: {
                        "details": {
                            "id": alpha_id,
                            "is": {"sharpe": 0.2, "fitness": 0.1},
                        }
                    }
                },
            },
        )
        return {
            "batch_dir": str(batch),
            "alpha_ids": [alpha_id],
            "attribution_status": "complete",
            "candidate_status": {alpha_id: "EVIDENCE_PENDING"},
        }


class DomainMockModel:
    is_offline_mock = True


class DomainMockRecorder:
    """Scripted decisions. Does not reserve a live ModelCallLedger budget."""

    def __init__(self, model, state_root, *, governance=None, in_flight=None):
        if not getattr(model, "is_offline_mock", False):
            raise ResearchControlError("offline model required")
        if in_flight is not None:
            raise ResearchControlError("synthetic model cannot attach to an admitted live execution")
        self.model = model
        self._call_sequence = 0

    def invoke(self, request):
        task, context = request.task, request.context
        self._call_sequence += 1
        # Only the explicit P4.18 isolated runtime records this scripted
        # attempt. Its write-ahead entry is durable before the model fake
        # returns. Existing domain mocks remain independent.
        from alpha_research.orchestration.execution.context import (
            active_offline_runtime,
        )

        runtime = active_offline_runtime()
        if runtime is not None:
            runtime.reserve_scripted_model_call(task, context)
        proposal = {
            "selection": "rank(signal_a)",
            "combo": "rank(signal_b)",
            "hypothesis": "synthetic hypothesis",
            "rationale": "offline-only test",
            "failure_criterion": "mock-only",
        }
        if task == "construct_super":
            proposal["settings"] = {
                "region": context.get("region", "GLB")
                if isinstance(context, dict)
                else "GLB",
                "delay": 1,
                "universe": "TOP3000",
            }
        elif task == "optimize_alpha":
            proposal["changes"] = ["change combo expression"]
        else:
            if runtime is not None:
                runtime.conclude_scripted_model_call(unknown=True)
            raise ResearchControlError("unsupported offline model decision task")
        if runtime is not None:
            runtime.conclude_scripted_model_call(proposal)
        return DecisionResult.create(request.identity, uuid4().hex, proposal)


class DomainMockKnowledge:
    def __init__(self, *args, **kwargs):
        pass

    def build_pack(self, task, context):
        return {"task": task, "offline": True}
