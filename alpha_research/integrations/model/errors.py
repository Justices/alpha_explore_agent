"""Canonical model-adapter and model-journal error."""


class ModelError(RuntimeError):
    def __init__(self, message, *, receipt=None):
        super().__init__(message)
        self.receipt = receipt
