"""Shared control-plane failure contract; no runtime dependencies."""

class ResearchControlError(ValueError):
    pass


class ResearchError(RuntimeError):
    pass


class BatchRecoveryRequired(ResearchError):
    """A batch has persisted execution evidence and must not be skipped."""

    def __init__(self, message, *, code=None):
        super().__init__(message)
        self.code = code
