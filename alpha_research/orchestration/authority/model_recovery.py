"""durable, non-executable provider operation and recovery observation ledger.

All incoming provider operation IDs are **untrusted** until a separately
signed readback matches the specific receipt, ACK, Task and attempt. Even a
valid signature is an audit assertion, NOT evidence of provider billing custody.
Neither settlement nor refund nor SDK retry exists in this reference module.
"""
import re
from datetime import datetime, timezone

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.postgresql import authority_store
from alpha_research.orchestration.recovery.remote import inspect_research_remote_reconciliation
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_PROVIDER_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}\Z")


def initialize_recovery_schema(dsn):
    with authority_store(dsn).recovery(initialize=True):
        pass


def _hex32(value):
    return isinstance(value, str) and bool(_HEX32.fullmatch(value))


class ReferenceExternalModelRecovery:
    """Operate on the SAME independently controlled PostgreSQL as the spend ledger."""

    def __init__(self, dsn, *, grant_id):
        if not _hex32(grant_id):
            raise ResearchControlError("model recovery Grant ID invalid")
        self._transaction = authority_store(dsn).recovery
        self.grant_id = grant_id

    def initialize_schema(self):
        # Explicit deployment migration. Never performed by the research Agent.
        with self._transaction(initialize=True):
            pass

    def _attempt(self, db, task_id, attempt_id):
        if not _hex32(task_id) or not _hex32(attempt_id):
            raise ResearchControlError("model recovery Task/attempt ID invalid")
        row = db.attempt(self.grant_id, task_id, attempt_id)
        if row is None:
            raise ResearchControlError("model recovery attempt not reserved")
        return row

    def bind_operation(self, *, task_id, attempt_id, provider_operation_id,
                       source="SDK_REPORTED"):
        """Persist a provider ID after SDK receipt; no execution or transition.

        Reject replay even when the same ID is supplied again. If this write
        is ambiguous, only readback may recover it; never re-run the model.
        """
        if (not isinstance(provider_operation_id, str)
                or not _PROVIDER_ID.fullmatch(provider_operation_id)
                or source not in {"SDK_REPORTED", "SIGNED_READBACK"}):
            raise ResearchControlError("model recovery operation ID invalid")
        with self._transaction(write=True) as db:
            try:
                self._attempt(db, task_id, attempt_id)
                db.bind_operation(attempt_id, provider_operation_id, source, datetime.now(timezone.utc).isoformat())
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "model operation binding replay, conflict or unavailable"
                ) from exc
        return {
            "status": "PROVIDER_OPERATION_ID_RECORDED_AUDIT_ONLY",
            "task_id": task_id, "attempt_id": attempt_id,
            "provider_operation_id": provider_operation_id,
            "provider_id_independently_verified": False,
            "automatic_retry_allowed": False, "permission_to_dispatch": False,
        }

    def snapshot(self, *, task_id, attempt_id):
        with self._transaction() as db:
            reservation = self._attempt(db, task_id, attempt_id)
            op = db.operation(attempt_id)
            count, last = db.observations(attempt_id)
        return {
            "schema_version": 1, "task_id": task_id, "attempt_id": attempt_id,
            "grant_id": self.grant_id, "spend_state": reservation.status,
            "reserved_usd_micros": reservation.reserved,
            "provider_operation_id": op.operation_id if op else None,
            "provider_operation_source": op.source if op else None,
            "signed_observation_count": count,
            "latest_reconciliation_evidence_sha256": last.digest if last else None,
            "latest_reconciliation_verdict": last.verdict if last else None,
            "billing_independently_settled": False,
            "reservation_released": False,
            "safe_to_retry": False, "automatic_retry_allowed": False,
            "permission_to_dispatch": False,
        }

    def record_signed_readback(self, *, task_id, attempt_id, receipt, ack,
                               evidence, trust, now=None):
        """Verify remote readback claims; append one immutable signed observation.

        Any anomaly stays quarantined for manual review. A signature by a
        configured source is NOT an independently verified provider invoice.
        """
        clock = datetime.now(timezone.utc) if now is None else now
        claims = receipt["claims"]
        audit = inspect_research_remote_reconciliation(
            task_id, receipt, ack, attempt_id, evidence, trust,
            max_input_tokens=claims["max_input_tokens_per_call"],
            max_output_tokens=claims["max_output_tokens_per_call"],
            max_total_cost_usd_micros=claims["max_total_cost_usd_micros"],
            now=clock)
        signed_claims = evidence["claims"]
        provider_id = signed_claims["provider_operation_id"]
        if (signed_claims["remote_status"] == "NOT_FOUND"
                and any(signed_claims[key] != 0 for key in (
                    "prompt_tokens", "completion_tokens", "total_tokens",
                    "charged_usd_micros"))):
            raise ResearchControlError(
                "remote NOT_FOUND must not assert observed provider billing")
        if not _PROVIDER_ID.fullmatch(provider_id):
            raise ResearchControlError("model recovery provider operation ID invalid")
        digest = fingerprint_json(evidence)
        with self._transaction(write=True) as db:
            try:
                reservation = self._attempt(db, task_id, attempt_id)
                # Never convert a report into release/settlement. A charge
                # greater than the committed reservation is an incident.
                verdict = audit["status"]
                if (signed_claims["charged_usd_micros"] > reservation.reserved
                        and verdict == "REMOTE_SETTLED_SIGNATURE_VERIFIED_AUDIT_ONLY"):
                    verdict = "RECONCILIATION_REQUIRED_RESERVATION_EXCEEDED"
                op = db.operation(attempt_id)
                if op is not None and op.operation_id != provider_id:
                    raise ResearchControlError(
                        "remote provider operation differs from durable SDK ID")
                # A NOT_FOUND report is not proof of the operation's ID.
                observed_at = clock.astimezone(timezone.utc).isoformat()
                if op is None and signed_claims["remote_status"] != "NOT_FOUND":
                    db.bind_operation(attempt_id, provider_id, "SIGNED_READBACK", observed_at)
                db.observe(attempt_id, signed_claims["evidence_id"], digest,
                           canonical_json_bytes(evidence).decode("utf-8"), verdict, observed_at)
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "remote recovery evidence replay, drift or ledger unavailable"
                ) from exc
        return {
            "schema_version": 1, "task_id": task_id, "attempt_id": attempt_id,
            "status": "REMOTE_OBSERVATION_COMMITTED_AUDIT_ONLY",
            "reconciliation_verdict": verdict,
            "remote_status": signed_claims["remote_status"],
            "evidence_sha256": digest, "recorded_spend_state": reservation.status,
            "reserved_usd_micros": reservation.reserved,
            "provider_invoice_independently_verified": False,
            "spend_settled": False, "reservation_released": False,
            "safe_to_retry": False, "automatic_retry_allowed": False,
            "permission_to_dispatch": False,
        }
