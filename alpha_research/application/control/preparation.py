"""staged research preparation in a strictly isolated offline mock root.

This coordinator is a *pre-execution* state machine. It exercises the real
Super/Optimization candidate construction and validation logic with scripted
Gateway and Model fakes, then persists the internal Manifest. It intentionally
does not run ControlTaskService.execute: a model-preparation test must not consume
the Task's one-shot Simulation budget or create a POST recovery target.

No live mode exists here. A permanently marked mock workspace is mandatory,
and a PREPARING/BLOCKED journal cannot be replayed by this entrypoint.
"""

from copy import deepcopy
from pathlib import Path

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.orchestration.execution.mock import DomainMockGateway
from alpha_research.orchestration.execution.mock import DomainMockModel
from alpha_research.application.control.mock import mock_domain_boundary
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.evidence.manifest import inspect_generated_manifest
from alpha_research.orchestration.evidence.manifest import (
    make_agent_preparation_handoff,
)
from alpha_research.orchestration.evidence.manifest import read_generated_manifest
from alpha_research.state.mock_workspace import is_mock_workspace
from alpha_research.orchestration.contracts.task import is_fresh_research_task
from alpha_research.orchestration.execution.runtime import OfflineResearchRuntimeAdapter
from alpha_research.orchestration.evidence.preparation import (
    PREPARATION_SCHEMA_VERSION,
    PREPARATION_COMPLETED,
    PreparationEvidence,
)
from alpha_research.application.model_setup import OFFLINE_PREPARATION_POLICY
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError



def _assert_mock_root(orchestrator):
    stop = Path(orchestrator.state_root) / "state" / "stop.flag"
    if stop.exists() or stop.is_symlink():
        raise ResearchControlError("research preparation blocked by stop signal")
    if not is_mock_workspace(orchestrator.state_root):
        raise ResearchControlError(
            "research preparation mock requires a separately marked offline mock root"
        )


def _assert_fresh(task):
    if not is_fresh_research_task(task):
        raise ResearchControlError(
            "research preparation requires a fresh unexecuted Super/Optimization task"
        )
    req = task["request"]
    if (
        not isinstance(req.get("region"), str)
        or not req["region"].strip()
        or req.get("delay") != 1
        or not isinstance(req.get("universe"), str)
        or req["universe"] != "TOP3000"
    ):
        raise ResearchControlError(
            "offline research mock supports explicit Delay 1 / TOP3000 scope only"
        )
    if task["workflow"] == "optimization" and not req.get("alpha_id"):
        raise ResearchControlError("optimization source Alpha ID required")


class OfflineResearchPreparation:
    def __init__(self, control):
        self.control = control
        self.evidence = PreparationEvidence(control)

    def prepare(self, task_id):
        """Single-use preparation entrypoint; synthetic Agent, no API calls or POST.

        Repeating a successful call returns a reconciled fingerprint-only report.
        An interrupted/failed preparation never generates a second candidate.
        """
        orchestrator = self.control
        _assert_mock_root(orchestrator)
        task = orchestrator.load(task_id)
        _assert_fresh(task)
        path = self.evidence.path_for(task_id)
        self.evidence.assert_safe(path)
        try:
            with SingleWriterLock(path.with_suffix(".lock")):
                _assert_mock_root(orchestrator)
                task = orchestrator.load(task_id)
                _assert_fresh(task)
                self.evidence.assert_safe(path)
                if path.exists():
                    existing = self.evidence.read(task_id)
                    if existing["status"] != PREPARATION_COMPLETED:
                        raise ResearchControlError(
                            "research preparation was interrupted/blocked; no automatic retry"
                        )
                    return self.evidence.inspect(task_id)
                if read_generated_manifest(orchestrator, task_id) is not None:
                    raise ResearchControlError(
                        "Agent Manifest already exists without preparation journal"
                    )
                journal = {
                    "schema_version": PREPARATION_SCHEMA_VERSION,
                    "task_id": task_id,
                    "workflow": task["workflow"],
                    "request_sha256": task["request_sha256"],
                    "mode": "offline_domain_mock",
                    "status": "PREPARING",
                    "manifest_sha256": None,
                    "failure_type": None,
                    "model_response_sha256": None,
                    "catalog_reads": [],
                }
                self.evidence.save(task_id, journal)
                request = task["request"]
                config = deepcopy(DEFAULT_CONFIG)
                config["scope"]["region"] = request["region"]
                config["scope"]["delay"] = request["delay"]
                config["scope"]["universe"] = request["universe"]
                gateway = DomainMockGateway(request["region"], request.get("alpha_id"))
                model = DomainMockModel()
                handoff = make_agent_preparation_handoff(orchestrator, task_id)
                try:
                    runtime = OfflineResearchRuntimeAdapter(
                        orchestrator,
                        task_id,
                        gateway,
                        model,
                        OFFLINE_PREPARATION_POLICY,
                    )
                    # Production ports are NEVER instantiated. A mock-specific
                    # scoped Catalog client and a write-ahead scripted model
                    # reservation are active only during this context.
                    with runtime, mock_domain_boundary(request["region"]):
                        if task["workflow"] == "super":
                            from alpha_research.application.workflow_composition import (
                                build_super_run_runner,
                            )

                            result = build_super_run_runner(
                                runtime.gateway, model, config, orchestrator.state_root
                            ).execute(
                                region=request["region"],
                                delay=request["delay"],
                                objective=request["objective"],
                                preparation_handoff=handoff,
                            )
                        else:
                            from alpha_research.application.workflow_composition import (
                                build_optimization_run_runner,
                            )

                            result = build_optimization_run_runner(
                                runtime.gateway, model, config, orchestrator.state_root
                            ).execute(
                                region=request["region"],
                                alpha_id=request["alpha_id"],
                                objective=request["objective"],
                                preparation_handoff=handoff,
                            )
                    runtime_report = runtime.verify_completed()
                    snapshot = inspect_generated_manifest(orchestrator, task_id)
                    if (
                        result.get("status") != "AWAITING_INDEPENDENT_AUTHORIZATION"
                        or snapshot["status"] != "GENERATED_LOCAL_NOT_AUTHORIZED"
                        or result.get("simulation_invoked") is not False
                        or "simulate_super" in gateway.calls
                        or "simulate_batch" in gateway.calls
                        or "submit_alpha" in gateway.calls
                    ):
                        raise ResearchControlError(
                            "research preparation unexpectedly crossed execution boundary"
                        )
                    finished = orchestrator.load(task_id)
                    _assert_fresh(finished)
                    journal.update(
                        status=PREPARATION_COMPLETED,
                        manifest_sha256=snapshot["manifest_sha256"],
                        model_response_sha256=runtime_report["response_sha256"],
                        catalog_reads=runtime_report["catalog_reads"],
                    )
                    self.evidence.save(task_id, journal)
                except Exception as exc:
                    # No replay: model invocation status could become ambiguous if
                    # this is ever generalized beyond deterministic mock clients.
                    journal.update(
                        status="BLOCKED_MANUAL_REVIEW",
                        failure_type=type(exc).__name__,
                        manifest_sha256=None,
                        model_response_sha256=None,
                        catalog_reads=[],
                    )
                    self.evidence.save(task_id, journal)
                    raise
                return self.evidence.inspect(task_id)
        except WriterLockError as exc:
            raise ResearchControlError(
                "another research preparation is active; automatic retry forbidden"
            ) from exc
