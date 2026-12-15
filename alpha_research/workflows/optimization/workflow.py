"""One admitted Optimization session with an immutable source and finite rounds."""

from alpha_research.domain.requests import OptimizationRequest
from alpha_research.workflows.outcomes import native_outcome


class OptimizationWorkflow:
    def __init__(self, *, iterations, recovery):
        self.iterations = iterations
        self.recovery = recovery

    def execute(self, session):
        request = session.request
        if not isinstance(request, OptimizationRequest):
            raise ValueError("Optimization workflow requires an Optimization request")
        result = self.iterations.run(
            workflow="optimization",
            objective=request.objective,
            scope={
                "source_alpha_id": request.source_alpha_id,
                "region": request.region,
            },
            source_ref=request.source_alpha_id,
            max_iterations=request.max_iterations,
            research_id=session.identity.research_id,
        )
        return native_outcome("optimization", result)

    def resume(self, session, request):
        return native_outcome("optimization", self.recovery.recover(request))
