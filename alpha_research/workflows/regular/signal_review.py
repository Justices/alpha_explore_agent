from alpha_research.expressions.economic_review import validate_review as _validate_review

from alpha_research.workflows.regular.errors import ResearchError

REVIEW_CONTRACT = "signal_economic_review_v1"

def validate_review(row, request):
    try:
        return _validate_review(row, request)
    except ValueError as exc:
        raise ResearchError(str(exc)) from exc
