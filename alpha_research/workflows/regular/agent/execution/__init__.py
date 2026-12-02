"""Research execution capabilities composed from batch and case responsibilities."""
from alpha_research.workflows.regular.agent.execution.once import ResearchOnceMixin
from alpha_research.workflows.regular.agent.execution.production import ResearchProductionMixin
from alpha_research.workflows.regular.agent.execution.case import ResearchCaseMixin


class ResearchExecutionMixin(
        ResearchOnceMixin, ResearchProductionMixin, ResearchCaseMixin):
    """Compatibility composition mixin for the Regular ResearchAgent."""
