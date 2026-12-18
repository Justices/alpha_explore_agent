"""Durable model usage accounting. No provider calls or automatic failover.

Call counts and cumulative tokens are observations, never execution quotas.
Historical policy fields remain part of sealed evidence identity; neither
max_calls nor an old token enforcement flag can stop new, reconciled work.

A reservation is persisted BEFORE calling a model. A crashed / ambiguous
in-flight reservation is never retried automatically. All actions are under
a per-research cross-platform filesystem lock.
"""
import hashlib
import json
import re
import time
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path

from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.fingerprint import fingerprint_json as _sha
from alpha_research.state.sealed import write_sealed_json, is_sealed_state
from alpha_research.agents.usage_accounting import ModelUsageAccounting
from alpha_research.agents.campaign_calls import has_prior_campaign_calls, pending_calls
from alpha_research.agents.parallel_calls import concurrent_fields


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


class ModelCallLedger:
    SCHEMA_VERSION = 1

    def __init__(self, state_root, policy):
        self.state_root = Path(state_root).expanduser().resolve()
        self.policy_rules = ModelCallPolicy(policy)
        self.policy = dict(self.policy_rules.values)
        self.policy_sha256 = _sha(self.policy)

    def _paths(self, research_id):
        return self.ledger_paths(self.state_root, research_id)

    @staticmethod
    def ledger_paths(state_root, research_id):
        if not isinstance(research_id, str) or not research_id.strip():
            raise ModelBudgetError("research_id required for model call budget")
        stem = hashlib.sha256(research_id.encode("utf-8")).hexdigest()
        root = state_root / "logs" / "model_budget"
        return root / (stem + ".json"), root / (stem + ".lock")

    @staticmethod
    @contextmanager
    def _ledger_guard(lock_path):
        """Bounded wait for a short local ledger transaction, never a model retry."""
        # Check BEFORE the lock is created: a linked ledger directory/lock
        # must not cause even an incidental lockfile write outside state root.
        if lock_path.is_symlink() or lock_path.parent.is_symlink():
            raise ModelBudgetError("model budget ledger lock symlink forbidden")
        deadline = time.monotonic() + 2.0
        while True:
            guard = SingleWriterLock(lock_path)
            try:
                guard.__enter__()
            except WriterLockError as exc:
                if time.monotonic() >= deadline:
                    raise ModelBudgetError("model budget ledger writer remained busy") from exc
                time.sleep(0.01)
            else:
                break
        try:
            yield
        finally:
            guard.__exit__(None, None, None)

    def _write(self, path, state):
        write_sealed_json(path, state)

    def _load(self, path, research_id):
        # A dangling symlink reports exists() == False. Treat it as corrupt
        # budget evidence, never as proof of zero previous model attempts.
        if path.is_symlink() or path.parent.is_symlink():
            raise ModelBudgetError("model budget ledger symlink forbidden")
        if not path.exists():
            return {
                "schema_version": self.SCHEMA_VERSION,
                "research_id": research_id,
                "policy": dict(self.policy),
                "policy_sha256": self.policy_sha256,
                "calls": [],
            }
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ModelBudgetError("model budget ledger unreadable") from exc
        if (not isinstance(state, dict)
                or state.get("schema_version") != self.SCHEMA_VERSION
                or state.get("research_id") != research_id
                or state.get("policy") != self.policy
                or state.get("policy_sha256") != self.policy_sha256
                or not is_sealed_state(state)
                or not isinstance(state.get("calls"), list)):
            raise ModelBudgetError("model budget ledger is invalid or policy changed")
        seen = set()
        for item in state["calls"]:
            if (not isinstance(item, dict) or not isinstance(item.get("call_id"), str)
                    or item["call_id"] in seen
                    or item.get("status") not in {"IN_FLIGHT", "OK", "ERROR", "UNKNOWN"}
                    or not isinstance(item.get("task"), str)
                    or not isinstance(item.get("role"), (str, type(None)))
                    or not isinstance(item.get("backend"), (str, type(None)))
                    or not isinstance(item.get("backend_sha256"), (str, type(None)))
                    or (item.get("backend_sha256") is not None
                        and re.fullmatch(r"[0-9a-f]{64}",
                                         item["backend_sha256"]) is None)
                    or (isinstance(item.get("role"), str)
                        and not item["role"].strip())
                    or (isinstance(item.get("backend"), str)
                        and not item["backend"].strip())):
                raise ModelBudgetError("model budget attempt ledger is invalid")
            seen.add(item["call_id"])
            for field in ("token_in", "token_out"):
                value = item.get(field)
                if value is not None and (type(value) is not int or value < 0):
                    raise ModelBudgetError("model usage must be nonnegative integer or unknown")
            if item["status"] == "IN_FLIGHT" and (
                    item.get("token_in") is not None
                    or item.get("token_out") is not None):
                raise ModelBudgetError("in-flight model attempt has invalid usage")
        try:
            ModelUsageAccounting.effective_calls(state)
            if state.get("pending_usage_correction") is not None:
                ModelUsageAccounting.effective_calls({**state, "usage_corrections": [
                    *state.get("usage_corrections", []), state["pending_usage_correction"]]})
        except (ValueError, TypeError, KeyError) as exc:
            raise ModelBudgetError("model usage correction evidence is invalid") from exc
        return state

    @staticmethod
    def _summarize(state):
        calls = state["calls"]
        raw_known = sum(
            value for row in calls for value in (row.get("token_in"), row.get("token_out"))
            if type(value) is int
        )
        effective = ModelUsageAccounting.effective_calls(state)
        known = sum(value for row in effective.values() for value in row.values() if type(value) is int)
        return {
            "attempts": len(calls),
            "successful": sum(row["status"] == "OK" for row in calls),
            "failed": sum(row["status"] == "ERROR" for row in calls),
            "unknown": sum(row["status"] == "UNKNOWN" for row in calls),
            "unresolved": sum(row["status"] == "IN_FLIGHT" for row in calls),
            "reported_tokens": known,
            "raw_reported_tokens": raw_known,
            "usage_adjustment_tokens": known - raw_known,
            "unknown_usage_attempts": sum(
                row["status"] != "IN_FLIGHT" and (
                    row.get("token_in") is None or row.get("token_out") is None
                ) for row in calls
            ),
        }

    @classmethod
    def inspect_pending(cls, state_root, research_id):
        """Snapshot a sealed ledger without provisioning a lock, key or new reservation."""
        root = Path(state_root).resolve()
        path, _ = cls.ledger_paths(root, research_id)
        if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
            raise ModelBudgetError("untrusted model ledger")
        try:
            if not path.exists():
                if has_prior_campaign_calls(root, research_id):
                    raise ModelBudgetError("model ledger missing for a recorded Campaign")
                return []
            saved = json.loads(path.read_text(encoding="utf-8"))
            ledger = cls(root, saved["policy"])
            state = ledger._load(path, research_id)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ModelBudgetError("model ledger cannot be verified") from exc
        if state.get("pending_usage_correction") is not None:
            raise ModelBudgetError("model usage correction pending")
        return pending_calls(root, state)

    def reserve(self, research_id, call_id, *, task, role=None, backend=None,
                backend_sha256=None, dataset_id=None):
        if not isinstance(call_id, str) or not call_id.strip():
            raise ModelBudgetError("model call_id required")
        if not isinstance(task, str) or not task.strip():
            raise ModelBudgetError("model task required")
        for label, value in (("role", role), ("backend", backend)):
            if value is not None and (
                    not isinstance(value, str) or not value.strip()):
                raise ModelBudgetError(f"invalid model {label}")
        if backend_sha256 is not None and (
                not isinstance(backend_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", backend_sha256) is None):
            raise ModelBudgetError("invalid model backend profile digest")
        if dataset_id is not None and (not re.fullmatch(r"regular:campaign:[0-9a-f]{32}", research_id)
                or not isinstance(dataset_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", dataset_id)):
            raise ModelBudgetError("invalid Campaign model Dataset")
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            state = self._load(path, research_id)
            usage = self._summarize(state)
            if state.get("pending_usage_correction") is not None:
                raise ModelBudgetError("model usage correction pending; reconcile saved evidence")
            if usage["unresolved"]:
                live_field_calls = concurrent_fields(research_id, dataset_id)

                def blocks(row):
                    if dataset_id is not None and row["dataset_id"] not in (None, dataset_id):
                        return False
                    return not (dataset_id and row["dataset_id"] == dataset_id
                                and task == row["task"] == "analyze_field_semantics"
                                and row["status"] == "IN_FLIGHT" and row["call_id"] in live_field_calls)

                blocking = next((row for row in pending_calls(self.state_root, state) if blocks(row)), None)
                if blocking:
                    raise ModelBudgetError(f"{UNSETTLED_CALL_REASON} {blocking['call_id']}")
            if usage["unknown"]:
                raise ModelBudgetError(
                    "unknown model outcome blocks this research; start a new research ID")
            for prior in state["calls"]:
                if role is not None and prior["role"] == role and (
                        prior.get("backend") != backend
                        or prior.get("backend_sha256") != backend_sha256):
                    raise ModelBudgetError(
                        "model backend changed within research; use a new research ID")
            if any(c["call_id"] == call_id for c in state["calls"]):
                raise ModelBudgetError("duplicate model call ID")
            state["calls"].append({
                "call_id": call_id, "task": task, "role": role,
                "backend": backend, "backend_sha256": backend_sha256,
                "status": "IN_FLIGHT",
                **({"dataset_id": dataset_id} if dataset_id else {}),
                "token_in": None, "token_out": None,
            })
            self._write(path, state)

    def settle(self, research_id, call_id, *, success, token_in=None, token_out=None):
        if type(success) is not bool:
            raise ModelBudgetError("model call settlement must be explicit")
        for value in (token_in, token_out):
            if value is not None and (type(value) is not int or value < 0):
                raise ModelBudgetError("reported model tokens must be nonnegative integers")
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            state = self._load(path, research_id)
            matching = [c for c in state["calls"] if c["call_id"] == call_id]
            if len(matching) != 1 or matching[0]["status"] != "IN_FLIGHT":
                raise ModelBudgetError("model call intent missing or already settled")
            item = matching[0]
            item.update({
                "status": "OK" if success else "ERROR",
                "token_in": token_in, "token_out": token_out,
            })
            self._write(path, state)
            return self._summarize(state)

    def reconcile_verified_response(self, research_id, call_id, *,
                                    task, role, backend, backend_sha256,
                                    success, token_in=None, token_out=None,
                                    publish_evidence=None):
        """Idempotently settle a pre-reserved attempt from verified on-disk evidence.

        Only the replay verifier may call this after checking the manifest,
        model response digest, audit identity and selected route. This method
        never reserves another attempt and never invokes a provider.
        UNKNOWN remains terminal and cannot be converted into success.
        Optional evidence publication runs after validation and before releasing
        the reservation. A failed publication leaves the reservation pending.
        """
        if type(success) is not bool:
            raise ModelBudgetError("verified model outcome must be explicit")
        if not isinstance(call_id, str) or not call_id:
            raise ModelBudgetError("verified model call ID is required")
        if not isinstance(task, str) or not task:
            raise ModelBudgetError("verified model task is required")
        for value in (token_in, token_out):
            if value is not None and (type(value) is not int or value < 0):
                raise ModelBudgetError("verified model usage must be nonnegative")
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            state = self._load(path, research_id)
            matches = [row for row in state["calls"] if row["call_id"] == call_id]
            if len(matches) != 1:
                raise ModelBudgetError(
                    "verified response has no unique budget reservation")
            attempt = matches[0]
            if (attempt["task"] != task or attempt["role"] != role
                    or attempt["backend"] != backend
                    or attempt["backend_sha256"] != backend_sha256):
                raise ModelBudgetError(
                    "verified response does not match reserved model identity")
            expected = "OK" if success else "ERROR"
            if attempt["status"] == "UNKNOWN":
                raise ModelBudgetError(
                    "operator-acknowledged unknown model outcome cannot be reconciled")
            already_settled = attempt["status"] == expected
            if already_settled:
                if (attempt.get("token_in") != token_in
                        or attempt.get("token_out") != token_out):
                    raise ModelBudgetError(
                        "verified model usage conflicts with settled budget")
            elif attempt["status"] != "IN_FLIGHT":
                raise ModelBudgetError(
                    "verified response conflicts with settled model outcome")
            if publish_evidence is not None:
                publish_evidence()
            if not already_settled:
                attempt.update({
                    "status": expected,
                    "token_in": token_in,
                    "token_out": token_out,
                })
                self._write(path, state)
            return self._summarize(state)

    def acknowledge_unknown(self, research_id, call_id, *, reason):
        """Operator-only decision: close an unresolved intent WITHOUT claiming failure.

        This permanently seals the research as blocked: a new research ID is
        needed for further model work. It is not a remote-provider reconciliation
        nor evidence that the call failed.
        """
        if not isinstance(reason, str) or len(reason.strip()) < 8:
            raise ModelBudgetError("explicit reason (at least 8 characters) required")
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            state = self._load(path, research_id)
            rows = [row for row in state["calls"] if row["call_id"] == call_id]
            if len(rows) != 1 or rows[0]["status"] != "IN_FLIGHT":
                raise ModelBudgetError("unresolved model call ID not found")
            rows[0]["status"] = "UNKNOWN"
            rows[0]["operator_reason"] = reason.strip()[:500]
            self._write(path, state)
            return self._summarize(state)

    def read(self, research_id):
        """Return validated durable attempts without changing their outcome."""
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            return self._load(path, research_id)

    def apply_usage_correction(self, research_id, correction):
        """Append verified accounting evidence without rewriting original calls."""
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            state = self._load(path, research_id)
            prior = state.get("usage_corrections", [])
            if correction in prior:
                return self._summarize(state)
            if any(row["status"] in {"IN_FLIGHT", "UNKNOWN"} for row in state["calls"]):
                raise ModelBudgetError("unresolved model calls block usage correction")
            pending = state.get("pending_usage_correction")
            if pending is not None and pending != correction:
                raise ModelBudgetError("another model usage correction is pending")
            if pending is None and correction.get("ledger_sha256_before") != state.get("state_sha256"):
                raise ModelBudgetError("model ledger changed before usage correction")
            state["usage_corrections"] = [*prior, correction]
            state.pop("pending_usage_correction", None)
            try:
                ModelUsageAccounting.effective_calls(state)
            except (ValueError, TypeError, KeyError) as exc:
                raise ModelBudgetError("invalid model usage correction") from exc
            self._write(path, state)
            return self._summarize(state)

    def begin_usage_correction(self, research_id, correction):
        """Block new calls until the validated counter import is committed."""
        path, lock = self._paths(research_id)
        with self._ledger_guard(lock):
            state = self._load(path, research_id)
            if state.get("pending_usage_correction") == correction:
                return
            if (state.get("pending_usage_correction") is not None
                    or correction.get("ledger_sha256_before") != state.get("state_sha256")
                    or any(row["status"] in {"IN_FLIGHT", "UNKNOWN"} for row in state["calls"])):
                raise ModelBudgetError("model usage correction cannot claim this ledger")
            ModelUsageAccounting.effective_calls({**state, "usage_corrections": [
                *state.get("usage_corrections", []), correction]})
            state["pending_usage_correction"] = correction
            self._write(path, state)

    def status(self, research_id):
        state = self.read(research_id)
        summary = self._summarize(state)
        return {
            "research_id": research_id,
            "policy": dict(self.policy),
            "model_call_limit": self.policy_rules.model_call_limit,
            "call_usage_mode": self.policy_rules.call_usage_mode,
            "reported_token_limit": self.policy_rules.reported_token_limit,
            "token_usage_mode": self.policy_rules.token_usage_mode,
            **summary,
            # Operator acknowledgement requires the exact durable call ID.
            # Expose IDs, not input prompts, credentials or provider output.
            "unresolved_call_ids": sorted(
                row["call_id"] for row in state["calls"]
                if row["status"] == "IN_FLIGHT"),
            "unknown_call_ids": sorted(
                row["call_id"] for row in state["calls"]
                if row["status"] == "UNKNOWN"),
            "blocked": bool(
                state.get("pending_usage_correction") is not None or
                summary["unresolved"] or summary["unknown"]
            ),
            "usage_correction_pending": state.get("pending_usage_correction") is not None,
            "estimated_cost": None,
            "currency": None,
        }
