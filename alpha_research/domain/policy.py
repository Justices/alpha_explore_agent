"""A research execution's fixed, defensively copied policy configuration."""

from dataclasses import dataclass
from hashlib import sha256
import json


@dataclass(frozen=True)
class ResearchPolicySnapshot:
    configuration_json: str

    def __post_init__(self):
        configuration = json.loads(self.configuration_json)
        if not isinstance(configuration, dict):
            raise ValueError("research policy must be an object")
        object.__setattr__(
            self,
            "configuration_json",
            json.dumps(
                configuration,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ),
        )

    @classmethod
    def capture(cls, configuration):
        return cls(json.dumps(configuration, allow_nan=False))

    @property
    def configuration(self):
        return json.loads(self.configuration_json)

    @property
    def sha256(self):
        return sha256(self.configuration_json.encode("utf-8")).hexdigest()
