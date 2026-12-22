class ResearchSetupError(ValueError):
    """The requested execution cannot be assembled."""

class AdmittedModelProfileChanged(ResearchSetupError):
    """The current profile cannot be reconciled with the admitted profile."""
