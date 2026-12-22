from alpha_research.observability import get_logger

logger = get_logger(__name__)

class SimulationStopped(RuntimeError):
    """Local stop was observed before this submission entered POSTING."""
