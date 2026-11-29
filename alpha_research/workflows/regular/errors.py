"""Research workflow contract violations shared by validation modules."""


class ResearchError(RuntimeError):
    pass


class BatchRecoveryRequired(ResearchError):
    """A batch has persisted execution evidence and must not be skipped."""
