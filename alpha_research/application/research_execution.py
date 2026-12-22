from alpha_research.domain.outcomes import Disposition

from alpha_research.observability import get_logger

logger = get_logger(__name__)

_EXIT_CODES = {
    Disposition.COMPLETED: 0,
    Disposition.PARTIAL: 2,
    Disposition.STOPPED: 130,
    Disposition.BLOCKED: 2,
    Disposition.UNRESOLVED: 3,
    Disposition.FAILED: 1,
}
