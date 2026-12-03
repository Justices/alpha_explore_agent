"""One admitted Super research session over bounded native selection/combo runs."""

from alpha_research.domain.requests import SuperRequest
from alpha_research.workflows.outcomes import native_outcome


class SuperWorkflow:
    def __init__(self, *, iterations, recovery):
        self.iterations = iterations
        self.recovery = recovery

    def execute(self, session):
        request = session.request
        if not isinstance(request, SuperRequest):
            raise ValueError("Super workflow requires a Super request")
        result = self.iterations.run(
            workflow="super",
            objective=request.objective,
            scope={"region": request.region, "delay": request.delay},
            source_ref=None,
            max_iterations=request.max_iterations,
            research_id=session.identity.research_id,
        )
        return native_outcome("super", result)

    def resume(self, session, request):
        return native_outcome("super", self.recovery.recover(request))
