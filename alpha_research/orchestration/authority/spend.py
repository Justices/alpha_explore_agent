"""isolated reference global model spend ledger, never an SDK dispatcher.

The service must be deployed and provisioned independently; the research
application does NOT instantiate it. Atomic reservations are held through
uncertain outcomes. No caller-supplied report can increase signed ceilings.
"""
import json
from datetime import datetime, timezone

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.postgresql import authority_store
from alpha_research.orchestration.admission.research import parse_utc
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.orchestration.authority.canary import assert_research_canary_not_stopped


class ReferenceExternalSpendLedger:
    """Transactionally reserve strict budgets; no release of unknown charges."""

    def __init__(self, dsn, *, grant_id, max_model_calls,
                 max_total_cost_usd_micros,
                 global_max_total_cost_usd_micros,
                 require_canary_arm=False):
        if (not isinstance(grant_id, str) or len(grant_id) != 32
                or any(c not in "0123456789abcdef" for c in grant_id)
                or type(max_model_calls) is not int or max_model_calls < 1
                or type(max_total_cost_usd_micros) is not int
                or max_total_cost_usd_micros < 1
                or type(global_max_total_cost_usd_micros) is not int
                or global_max_total_cost_usd_micros < 1
                or type(require_canary_arm) is not bool):
            raise ResearchControlError("external spend ledger grant budget invalid")
        self._transaction = authority_store(dsn).spend
        self.grant_id = grant_id
        self.max_model_calls = max_model_calls
        self.max_total_cost_usd_micros = max_total_cost_usd_micros
        self.global_max_total_cost_usd_micros = global_max_total_cost_usd_micros
        self.require_canary_arm = require_canary_arm

    def initialize_schema(self):
        with self._transaction(initialize=True) as db:
            try:
                for scope, calls, cap in (
                    ("GLOBAL", 0, self.global_max_total_cost_usd_micros),
                    (self.grant_id, self.max_model_calls,
                     self.max_total_cost_usd_micros),
                ):
                    db.add_limit(scope, calls, cap)
                self._verify_limits(db)
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "external spend ledger immutable policy conflict") from exc

    def _verify_limits(self, db):
        global_limit = db.limits("GLOBAL")
        grant_limit = db.limits(self.grant_id)
        if (global_limit is None or global_limit.calls != 0
                or global_limit.cap != self.global_max_total_cost_usd_micros
                or grant_limit is None or grant_limit.calls != self.max_model_calls
                or grant_limit.cap != self.max_total_cost_usd_micros):
            raise ResearchControlError(
                "external spend ledger limits differ from persisted policy")

    def reserve_once(self, *, task_id, attempt_id, worst_case_usd_micros,
                     expected_grant_ack_sha256=None):
        if (not isinstance(task_id, str) or len(task_id) != 32
                or any(c not in "0123456789abcdef" for c in task_id)
                or not isinstance(attempt_id, str) or len(attempt_id) != 32
                or any(c not in "0123456789abcdef" for c in attempt_id)
                or type(worst_case_usd_micros) is not int
                or worst_case_usd_micros < 1
                or worst_case_usd_micros > self.max_total_cost_usd_micros):
            raise ResearchControlError("external spend reservation input invalid")
        with self._transaction(write=True) as db:
            try:
                self._verify_limits(db)
                if self.require_canary_arm:
                    assert_research_canary_not_stopped(db)
                if expected_grant_ack_sha256 is not None:
                    if (not isinstance(expected_grant_ack_sha256, str)
                            or len(expected_grant_ack_sha256) != 64
                            or any(c not in "0123456789abcdef"
                                   for c in expected_grant_ack_sha256)):
                        raise ResearchControlError("spend reservation ACK digest invalid")
                    grant, revoked = db.consumed(self.grant_id)
                    if not grant or revoked or not grant.ack:
                        raise ResearchControlError("grant not consumed or revoked")
                    ack = json.loads(grant.ack)
                    receipt = json.loads(grant.receipt)
                    if (fingerprint_json(ack) != expected_grant_ack_sha256
                            or fingerprint_json(receipt) != grant.digest
                            or ack["claims"]["task_id"] != task_id
                            or ack["claims"]["grant_id"] != self.grant_id
                            or ack["claims"]["research_receipt_sha256"] != grant.digest
                            or parse_utc(ack["claims"]["expires_at"])
                               <= datetime.now(timezone.utc)):
                        raise ResearchControlError("grant ACK expired or scope mismatch")
                usage = db.totals(self.grant_id)
                global_committed = db.committed()
                if (usage.calls >= self.max_model_calls
                        or usage.reserved + worst_case_usd_micros
                        > self.max_total_cost_usd_micros
                        or global_committed + worst_case_usd_micros
                        > self.global_max_total_cost_usd_micros):
                    raise ResearchControlError("external model call or USD cap exhausted")
                db.reserve(self.grant_id, task_id, attempt_id, worst_case_usd_micros)
                return {
                    "status": "SPEND_RESERVED_REFERENCE_ONLY",
                    "grant_id": self.grant_id, "task_id": task_id,
                    "attempt_id": attempt_id,
                    "reserved_usd_micros": worst_case_usd_micros,
                    "provider_invoked": False,
                    "permission_to_dispatch": False,
                }
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "external model spend reservation rejected or unavailable") from exc

    def mark_unknown(self, attempt_id, *, task_id=None):
        """Quarantine exact reserved attempt; revoked Grants can still quarantine.

        The operation is transition-once, and never returns reserved capacity.
        Pilot transport must supply a Task ID to prevent cross-Task edits.
        """
        if (not isinstance(attempt_id, str) or len(attempt_id) != 32
                or any(c not in "0123456789abcdef" for c in attempt_id)
                or (task_id is not None and (
                    not isinstance(task_id, str) or len(task_id) != 32
                    or any(c not in "0123456789abcdef" for c in task_id)))):
            raise ResearchControlError("external spend quarantine identity invalid")
        with self._transaction(write=True) as db:
            try:
                self._verify_limits(db)
                if not db.quarantine(self.grant_id, attempt_id, task_id):
                    raise ResearchControlError(
                        "external spend attempt not reservable as unknown")
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "external spend quarantine failed closed") from exc
        return {"status": "UNKNOWN_REQUIRES_MANUAL_RECONCILIATION",
                "automatic_retry_allowed": False, "permission_to_dispatch": False}

    def settle_once(self, attempt_id, charged_usd_micros):
        """Settlement requires external provider evidence checked elsewhere.

        The recorded worst-case reservation is never freed or reused.
        """
        if type(charged_usd_micros) is not int or charged_usd_micros < 0:
            raise ResearchControlError("external provider charge invalid")
        with self._transaction(write=True) as db:
            try:
                self._verify_limits(db)
                row = db.attempt(self.grant_id, attempt_id)
                if (row is None or row.status != "RESERVED"
                        or charged_usd_micros > row.reserved):
                    raise ResearchControlError("external spend reconciliation requires review")
                db.settle(self.grant_id, attempt_id, charged_usd_micros)
            except ResearchControlError as exc:
                raise ResearchControlError("external spend settlement rejected") from exc
        return {"status": "SETTLED_REFERENCE_ONLY",
                "provider_invoice_independently_verified": False,
                "automatic_retry_allowed": False,
                "permission_to_dispatch": False}

    def snapshot(self):
        """One transaction/snapshot for global and per-Grant accounting."""
        with self._transaction() as db:
            try:
                self._verify_limits(db)
                global_committed = db.committed()
                rows = db.by_status(self.grant_id)
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "research spend snapshot unavailable or policy drift") from exc
        return {
            "grant_id": self.grant_id,
            "max_model_calls": self.max_model_calls,
            "max_total_cost_usd_micros": self.max_total_cost_usd_micros,
            "global_max_total_cost_usd_micros": self.global_max_total_cost_usd_micros,
            "global_committed_reservation_usd_micros": global_committed,
            "reserved_attempts": sum(r.attempts for r in rows),
            "committed_reservation_usd_micros": sum(r.reserved for r in rows),
            "by_status": {r.status: r.attempts for r in rows},
            "remote_provider_billing_attested": False,
            "permission_to_dispatch": False,
        }
