from alpha_research.observability import get_logger

logger = get_logger(__name__)

NATIVE_FEEDBACK_PHASES = frozenset({"readback", "qualified", "analysis", "data"})
