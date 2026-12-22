"""Public profile request fixture shared between contract and database cases."""
from uuid import uuid4

from alpha_research.domain.profile_build import STAGES

SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}


def payload(**kwargs):
    return {**SCOPE, "schema_version": 1, "operation_id": uuid4().hex, "mode": "build_missing",
            "target": {"kind": "scope"}, "stages": list(STAGES), "maximum": 10,
            "lead": "codex", "executor": "codex", "max_model_calls": 500, "max_reported_tokens": 50000,
            **kwargs}
