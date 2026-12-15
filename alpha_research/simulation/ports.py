"""Immutable case identity carried with every scoped platform operation."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CaseBinding:
    case_key: str
    run_id: str

    def __post_init__(self):
        if any(
            not isinstance(value, str) or not value
            for value in (self.case_key, self.run_id)
        ):
            raise ValueError("platform case and run identities are required")

    @classmethod
    def from_params(cls, params):
        if params.get("case_key") is None and params.get("run_id") is None:
            return None
        return cls(params.get("case_key"), params.get("run_id"))

    @property
    def parameters(self):
        return {"case_key": self.case_key, "run_id": self.run_id}


@dataclass(frozen=True)
class PlatformCasePort:
    port: object
    binding: CaseBinding

    def call(self, command, **params):
        if any(
            key in params and params[key] != value
            for key, value in self.binding.parameters.items()
        ):
            raise ValueError("platform request conflicts with its case binding")
        return self.port.call(command, **{**params, **self.binding.parameters})

    @property
    def supports_deferred_simulations(self):
        return getattr(self.port, "supports_deferred_simulations", False) is True
