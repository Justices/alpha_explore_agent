"""Build a validated branch without changing its source Alpha."""

import json
from uuid import uuid4

from alpha_research.domain.native_execution import NativeExecution
from alpha_research.workflows.optimization.aggregate import CandidateBranch
from alpha_research.workflows.optimization.contracts import OptimizationError


class BranchFactory:
    def __init__(self, *, runs):
        self.runs = runs

    def create(self, *, run, proposal, proposal_sha256, definition_sha256):
        details = self.runs.source_details(run.source)
        settings = json.loads(run.settings_json)
        for key in ("region", "delay", "universe"):
            if settings.get(key) != details["settings"].get(key):
                raise OptimizationError(
                    f"candidate {key} differs from the source Alpha"
                )
        branch = CandidateBranch(
            branch_id=uuid4().hex,
            run_id=run.run_id,
            research_id=run.research_id,
            source=run.source,
            objective=run.objective,
            rationale=proposal["rationale"],
            changes_json=json.dumps(
                proposal["changes"], ensure_ascii=False, allow_nan=False
            ),
            settings_json=run.settings_json,
            execution=NativeExecution.start("draft"),
            hypothesis=proposal["hypothesis"],
            dataset_id=run.dataset_id,
            proposal_sha256=proposal_sha256,
            candidate_definition_sha256=definition_sha256,
        )
        branch = self.runs.save_branch(branch)
        self.runs.save_optimization(run.register_branch(branch))
        return branch
