from dataclasses import dataclass

import json

from alpha_research.workflows.regular.errors import ResearchError

from alpha_research.state.fingerprint import canonical_json_text

_json = canonical_json_text

@dataclass(frozen=True)
class BatchOrigin:
    execution_id: str
    policy_ref: str
    policy_sha256: str
    budget_json: str

    def __post_init__(self):
        if not all(
            isinstance(value, str) and value
            for value in (self.execution_id, self.policy_ref, self.policy_sha256)
        ):
            raise ResearchError("batch origin requires execution and policy evidence")
        if not isinstance(json.loads(self.budget_json), dict):
            raise ResearchError("batch origin requires its admitted budget limits")

    def to_record(self):
        return {
            "execution_id": self.execution_id,
            "policy_ref": self.policy_ref,
            "policy_sha256": self.policy_sha256,
            "budget_snapshot": json.loads(self.budget_json),
        }
