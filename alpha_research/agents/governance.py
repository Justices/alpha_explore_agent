"""Durable model usage accounting. No provider calls or automatic failover.

Call counts and cumulative tokens are observations, never execution quotas.
Historical policy fields remain part of sealed evidence identity; neither
max_calls nor an old token enforcement flag can stop new, reconciled work.

A reservation is persisted BEFORE calling a model. A crashed / ambiguous
in-flight reservation is never retried automatically. The reservation and settlement
transactions are owned by the PostgreSQL model service.
"""
import json
from dataclasses import dataclass



UNSETTLED_CALL_REASON = "unresolved model call intent; explicit reconciliation required"


class ModelBudgetError(ValueError):
    pass


def validate_policy(policy):
    if not isinstance(policy, dict):
        raise ModelBudgetError("model governance policy must be an object")
    required = {"max_calls", "max_reported_tokens", "failover"}
    if not required <= set(policy) or set(policy) - required - {"enforce_reported_token_limit"}:
        raise ModelBudgetError(
            "model governance requires max_calls, max_reported_tokens, failover")
    for field in ("max_calls", "max_reported_tokens"):
        limit = policy[field]
        if type(limit) is not int or not 1 <= limit <= 10_000_000:
            raise ModelBudgetError(f"{field} must be a positive bounded integer")
    if policy["failover"] != "manual":
        raise ModelBudgetError("automatic model failover is not authorized")
    if type(policy.get("enforce_reported_token_limit", False)) is not bool:
        raise ModelBudgetError("token limit enforcement must be an explicit boolean")
    return dict(policy)


@dataclass(frozen=True, init=False)
class ModelCallPolicy:
    """Preserve recorded policy identity while reporting unlimited usage."""
    policy_json: str

    def __init__(self, policy):
        object.__setattr__(self, "policy_json", json.dumps(validate_policy(policy), sort_keys=True))

    @property
    def values(self):
        return json.loads(self.policy_json)

    @property
    def reported_token_limit(self):
        return None

    @property
    def model_call_limit(self):
        return None

    @property
    def call_usage_mode(self):
        return "observe"

    @property
    def token_usage_mode(self):
        return "observe"

    def accepts_recorded_token_limit(self, value):
        """Accept unchanged signed legacy encoding, never rewrite its claims."""
        if value is None:
            return self.reported_token_limit is None
        return type(value) is int and value == self.values["max_reported_tokens"]
