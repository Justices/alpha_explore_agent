"""Workflow-specific recovery execution and iteration reconciliation."""

from pathlib import Path

from alpha_research.state.store import read_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.orchestration.recovery.contracts import (
    RecoveryError,
)


class IterationRecovery:
    def __init__(self, state_root):
        self.state_root = Path(state_root).resolve()

    def _iteration_research_id(self, workflow, target):
        """Resolve the iteration session from its immutable domain record."""
        from alpha_research.state.records import ResearchRecordStore

        store = ResearchRecordStore(self.state_root)
        if workflow == "regular":
            context_path = Path(target) / "batch_context.json"
            context = read_json(context_path)
            return context.get("research_id") if isinstance(context, dict) else None
        intent = read_strict_object(
            target, "simulation intent", error_type=RecoveryError
        )
        run_id = intent.get("run_id")
        if workflow == "super" and isinstance(run_id, str):
            try:
                return store.get("super_run", run_id).get("research_id")
            except (FileNotFoundError, ValueError):
                return None
        if workflow == "optimization":
            matches = [
                row
                for row in store.list("candidate_branch")
                if row.get("simulation_intent_ref") == str(Path(target).resolve())
            ]
            return matches[0].get("research_id") if len(matches) == 1 else None
        return None

    def reconcile(self, workflow, target, result, recovery_ref):
        """Close the interrupted research round only from a verified recovery receipt."""
        research_id = self._iteration_research_id(workflow, target)
        if not isinstance(research_id, str):
            return result
        prefix = {
            "regular": "regular:campaign:",
            "super": "super:",
            "optimization": "optimization:",
        }.get(workflow)
        if not prefix or not research_id.startswith(prefix):
            return result
        session_id = research_id[len(prefix) :]
        if len(session_id) != 32 or any(
            char not in "0123456789abcdef" for char in session_id
        ):
            return result
        from alpha_research.workflows.iteration import IterationLedger

        ledger_path = (
            self.state_root
            / "state"
            / "research_v1_1"
            / "iterations"
            / f"{session_id}.json"
        )
        saved = read_json(ledger_path)
        if not isinstance(saved, dict):
            return result
        request = saved.get("request")
        if not isinstance(request, dict):
            raise RecoveryError(
                "iteration ledger request is unreadable during recovery"
            )
        ledger = IterationLedger(
            self.state_root,
            session_id=session_id,
            workflow=workflow,
            objective=request.get("objective"),
            scope=request.get("scope"),
            source_ref=request.get("source_ref"),
            max_iterations=request.get("max_iterations"),
        )
        reconciled = ledger.record
        if any(
            row.get("status") == "RECOVERY_REQUIRED"
            for row in ledger.record.get("rounds", [])
        ):
            reconciled = ledger.reconcile_recovery(
                recovery_ref=str(recovery_ref), result=result
            )
        output = dict(result)
        output["iteration_session_id"] = session_id
        output["iteration_ref"] = str(ledger.path)
        output["iteration_status"] = reconciled.get("status")
        output["iteration_budget"] = reconciled["budget"]
        output["iteration_stop_reason"] = reconciled["stop_reason"]
        output["iterations_completed"] = len(reconciled["rounds"])
        return output
