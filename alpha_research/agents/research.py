"""One admitted Agent owns one session, workflow and durable operation index."""

from alpha_research.domain.outcomes import WorkflowOutcome, Disposition
from alpha_research.simulation.budget import SimulationBudgetExceeded
from dataclasses import replace
import json


class ResearchAgent:
    def __init__(self, *, session, workflow, sessions, in_flight, stop_token, drain,
                 simulation_budget=None):
        self.session = session
        self.workflow = workflow
        self.sessions = sessions
        self.in_flight = in_flight
        self.stop_token = stop_token
        self.drain = drain
        self.simulation_budget = simulation_budget

    @property
    def session_ref(self):
        return self.sessions.path_for(self.session.identity.execution_id)

    def run(self):
        return self._execute(None)

    def resume(self, request):
        if request.workflow != self.session.request.workflow:
            raise ValueError("recovery workflow differs from its admitted session")
        return self._execute(request)

    def _save(self, session):
        self.session = self.sessions.save(session)

    def _execute(self, recovery):
        self._save(self.session)
        self._save(self.session.begin())
        workflow = self.session.request.workflow
        outcome = None
        try:
            self.in_flight.restore()
            if self.stop_token.exists():
                self._save(self.session.request_stop())
            if self.session.stop_requested and recovery is None:
                outcome = WorkflowOutcome.create(
                    workflow,
                    Disposition.STOPPED,
                    "user_stop_requested",
                    result={"status": "USER_STOPPED", "simulation_invoked": False},
                )
            else:
                outcome = (
                    self.workflow.resume(self.session.view, recovery)
                    if recovery is not None
                    else self.workflow.execute(self.session.view)
                )
                if not isinstance(outcome, WorkflowOutcome):
                    raise TypeError("workflow returned no typed outcome")
        except SimulationBudgetExceeded:
            outcome = WorkflowOutcome.create(workflow, Disposition.PARTIAL,
                "simulation_budget_exhausted", result={"status": "SIMULATION_BUDGET_EXHAUSTED"})
        except Exception as exc:
            outcome = WorkflowOutcome.create(
                workflow,
                Disposition.FAILED,
                type(exc).__name__,
                result={"status": "FAILED", "error_type": type(exc).__name__},
            )
        finally:
            try:
                if self.stop_token.exists() and not self.session.stop_requested:
                    self._save(self.session.request_stop())
                self._save(self.session.drain())
            finally:
                try:
                    self.drain()
                except Exception as exc:
                    if outcome is not None:
                        outcome = outcome.with_unresolved(
                            [str(self.session_ref)],
                            "resource_drain_" + type(exc).__name__,
                        )
        if outcome is None:
            raise RuntimeError("research execution interrupted without an outcome")
        try:
            self.in_flight.restore()
            unresolved = self.in_flight.snapshot()
        except Exception as exc:
            unresolved = (str(self.in_flight.path),)
            outcome = outcome.with_unresolved(
                unresolved, "operation_evidence_" + type(exc).__name__
            )
        if unresolved:
            outcome = outcome.with_unresolved(
                unresolved, "operations_require_reconciliation"
            )
        else:
            try:
                pending = self.in_flight.pending_research()
            except Exception:
                pending = (str(self.in_flight.path),)
            if pending:
                outcome = outcome.with_unresolved(
                    pending, "research_evidence_unresolved"
                )
        if self.simulation_budget is not None:
            snapshot = self.simulation_budget.snapshot()
            outcome = replace(outcome,
                budget_json=json.dumps({**json.loads(outcome.budget_json), "simulations": snapshot}),
                result_json=json.dumps({**outcome.result, "simulation_budget": snapshot}, ensure_ascii=False))
        self._save(self.session.finish(outcome))
        return outcome
