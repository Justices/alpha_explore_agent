"""separately deployable reference backend for an atomic research Grant.

This is a database/service *component*, not an in-process production
authorization bypass. No orchestrator or BRAIN/LLM client imports it.
Operators must deploy the service independently with custodied signing keys,
independent issuer trust, authentication, durable backups and revocation
distribution. The application never imports or invokes this reference.
"""
import base64
import copy
import json
import secrets
from datetime import datetime, timedelta, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.postgresql import authority_store
from alpha_research.orchestration.authority.canary import assert_research_canary_not_stopped
from alpha_research.orchestration.authorization.consumption import ACK_CONTEXT
from alpha_research.orchestration.admission.research import (
    GRANT_CONTEXT, GRANT_OPERATION, GRANT_CLAIMS, cost_envelope, trusted_public_key, parse_utc,
)
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


class ReferenceExternalGrantLedger:
    """Transactionally serialized consumption; isolated deployment required."""

    def __init__(self, dsn, *, signer, operator_trust,
                 consumer_id, key_id, ledger_id, require_canary_arm=False):
        if (type(require_canary_arm) is not bool
                or not isinstance(signer, Ed25519PrivateKey)
                or not all(isinstance(s, str) and
                           s.replace("_", "").replace("-", "").isalnum()
                           and 1 <= len(s) <= 80
                           for s in (consumer_id, key_id, ledger_id))):
            raise ResearchControlError("reference global ledger deployment invalid")
        self._transaction = authority_store(dsn).grants
        self.signer = signer
        self.operator_trust = copy.deepcopy(operator_trust)
        self.consumer_id = consumer_id
        self.key_id = key_id
        self.ledger_id = ledger_id
        # Pilot-only: consuming a Grant and latching Stop must serialize
        # against one another on the same independently operated PostgreSQL DB.
        self.require_canary_arm = require_canary_arm

    def initialize_schema(self):
        """Explicit deployment migration; not called by the research app."""
        with self._transaction(initialize=True):
            pass

    def verify_grant(self, handoff, receipt, now):
        if (not isinstance(receipt, dict)
                or set(receipt) != {"claims", "signature"}
                or not isinstance(receipt["claims"], dict)
                or set(receipt["claims"]) != GRANT_CLAIMS
                or not isinstance(handoff, dict)
                or handoff.get("status") != "AWAITING_INDEPENDENT_GLOBAL_CONSUMER"
                or not isinstance(handoff.get("fixed_claims"), dict)):
            raise ResearchControlError("external Grant request schema invalid")
        claims = receipt["claims"]
        if (type(claims["schema_version"]) is not int
                or claims["schema_version"] != 1
                or claims["operation"] != GRANT_OPERATION
                or claims["allow_brain_simulation"] is not False
                or claims["allow_alpha_submission"] is not False
                or type(claims["max_model_calls"]) is not int
                or (claims["max_reported_tokens"] is not None
                    and type(claims["max_reported_tokens"]) is not int)):
            raise ResearchControlError("external Grant operation is not read-only")
        clock = now.astimezone(timezone.utc)
        issued, expires = parse_utc(claims["issued_at"]), parse_utc(claims["expires_at"])
        if (issued > clock or expires <= clock
                or expires - issued > timedelta(minutes=15)):
            raise ResearchControlError("external Grant expired or future")
        cost_envelope(claims)
        try:
            signature = base64.b64decode(receipt["signature"], validate=True)
            if len(signature) != 64:
                raise ValueError("invalid signature length")
            trusted_public_key(self.operator_trust, claims).verify(
                signature, GRANT_CONTEXT + canonical_json_bytes(claims))
        except (InvalidSignature, ValueError, TypeError, ResearchControlError) as exc:
            # Do not turn untrusted bytes into an accepted grant.
            raise ResearchControlError("external Grant issuer signature invalid") from exc
        fixed = {
            "schema_version": 1,
            "operation": "consume_research_grant_once",
            "task_id": claims["task_id"],
            "workflow": claims["workflow"],
            "grant_id": claims["grant_id"],
            "operator_approval_id": claims["operator_approval_id"],
            "research_receipt_sha256": fingerprint_json(receipt),
            "research_scope_sha256": fingerprint_json(claims["scope"]),
            "model_profile_sha256": claims["model_profile_sha256"],
            "price_evidence_sha256": claims["price_evidence_sha256"],
            "max_model_calls": claims["max_model_calls"],
            "max_total_cost_usd_micros": claims["max_total_cost_usd_micros"],
        }
        if (canonical_json_bytes(handoff["fixed_claims"]) != canonical_json_bytes(fixed)
                or handoff.get("fixed_claims_sha256") != fingerprint_json(fixed)):
            raise ResearchControlError("external Grant handoff binding mismatch")
        return fixed, expires

    def consume_once(self, handoff, receipt, *, now=None):
        """Persist ACK before returning it. Parallel or replayed calls conflict.

        Requires a preinitialized schema. No retry on transport uncertainty:
        a caller must independently read back the ledger instead.
        """
        clock = datetime.now(timezone.utc) if now is None else now
        if not isinstance(clock, datetime) or clock.tzinfo is None:
            raise ResearchControlError("external ledger clock invalid")
        fixed, grant_end = self.verify_grant(handoff, receipt, clock)
        at = clock.astimezone(timezone.utc)
        ack_expiry = min(at + timedelta(seconds=90), grant_end)
        consumption_id = secrets.token_hex(16)
        with self._transaction(write=True) as db:
            try:
                if self.require_canary_arm:
                    assert_research_canary_not_stopped(db)
                if db.revoked(fixed["grant_id"]):
                    raise ResearchControlError("external research Grant revoked")
                sequence = db.consume(
                    fixed["grant_id"], fixed["operator_approval_id"], consumption_id,
                    fixed["research_receipt_sha256"], canonical_json_bytes(receipt).decode("utf-8"))
                claims = {
                    **fixed,
                    "consumer_id": self.consumer_id,
                    "key_id": self.key_id,
                    "consumption_id": consumption_id,
                    "ledger_id": self.ledger_id,
                    "ledger_sequence": sequence,
                    "consumed_at": at.isoformat(),
                    "expires_at": ack_expiry.isoformat(),
                    "outcome": "CONSUMED_ONCE",
                }
                ack = {
                    "claims": claims,
                    "signature": base64.b64encode(
                        self.signer.sign(ACK_CONTEXT + canonical_json_bytes(claims))
                    ).decode(),
                }
                db.acknowledge(sequence, canonical_json_bytes(ack).decode())
                return ack
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "external research Grant already consumed, revoked or ledger unavailable"
                ) from exc

    def read_consumption(self, grant_id):
        """Read existing committed ACK without a second consumption."""
        with self._transaction() as db:
            found, ack = db.acknowledgement(grant_id)
            revoked = db.revoked(grant_id)
        return {
            "status": "REVOKED" if revoked else ("CONSUMED_ONCE" if found else "NOT_FOUND"),
            "ack": json.loads(ack) if ack else None,
            "dispatch_authorized": False,
        }

    def revoke(self, grant_id, *, now=None):
        """Operator-controlled revocation; a consumed ACK is not erased."""
        clock = datetime.now(timezone.utc) if now is None else now
        if not isinstance(clock, datetime) or clock.tzinfo is None:
            raise ResearchControlError("external ledger clock invalid")
        with self._transaction(write=True) as db:
            db.revoke(grant_id, clock.astimezone(timezone.utc).isoformat())
