"""Immutable execution state shared by native research aggregates.

This is research state, not the account's platform occupancy ledger. A readback
spends the experiment even when qualification remains unresolved.
"""

import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone


def advanced_time(previous=None):
    now = datetime.now(timezone.utc)
    if previous is not None:
        before = datetime.fromisoformat(previous)
        if before.tzinfo is None:
            raise ValueError("execution timestamps require a timezone")
        now = max(now, before + timedelta(microseconds=1))
    return now.isoformat()


@dataclass(frozen=True)
class NativeExecution:
    status: str
    created_at: str
    updated_at: str
    batch_id: str | None = None
    prereg_ref: str | None = None
    simulation_intent_ref: str | None = None
    response_ref: str | None = None
    readback_ref: str | None = None
    audit_ref: str | None = None
    candidate_alpha_id: str | None = None
    runner_json: str = "null"
    manifest_ref: str | None = None
    simulation_invoked: bool = False
    reserved: int = 0
    used: int = 0
    unresolved_json: str = "[]"
    candidate_id: str | None = None
    candidate_status: str | None = None
    preferred_status: str | None = None
    policy_sha256: str | None = None
    candidate_record_ref: str | None = None
    preferred_record_ref: str | None = None

    def __post_init__(self):
        if not isinstance(json.loads(self.unresolved_json), list):
            raise ValueError("unresolved evidence must be a list")
        if type(self.simulation_invoked) is not bool:
            raise ValueError("simulation state must be explicit")
        created, updated = (
            datetime.fromisoformat(value)
            for value in (self.created_at, self.updated_at)
        )
        if created.tzinfo is None or updated.tzinfo is None or updated < created:
            raise ValueError("native execution timestamps are invalid")
        if type(self.reserved) is not int or type(self.used) is not int:
            raise ValueError("experiment counters must be integers")
        if min(self.reserved, self.used) < 0 or self.reserved + self.used > 1:
            raise ValueError("native execution exceeds its single experiment")
        if self.candidate_alpha_id and not self.readback_ref:
            raise ValueError("candidate identity requires a readback")
        if self.status == "candidate_evaluated" and not all(
            (
                self.candidate_alpha_id,
                self.candidate_id,
                self.candidate_status,
                self.preferred_status,
                self.candidate_record_ref,
                self.preferred_record_ref,
            )
        ):
            raise ValueError("evaluated execution requires published qualification")

    @classmethod
    def start(cls, status="prepared", *, unresolved=()):
        now = advanced_time()
        return cls(
            status,
            now,
            now,
            unresolved_json=json.dumps(list(unresolved), allow_nan=False),
        )

    @property
    def unresolved(self):
        return tuple(json.loads(self.unresolved_json))

    @property
    def budget(self):
        return {
            "limits": {"experiments": 1},
            "reserved": {"experiments": self.reserved},
            "used": {"experiments": self.used},
        }

    def _advance(self, **changes):
        if "unresolved" in changes:
            changes["unresolved_json"] = json.dumps(
                list(changes.pop("unresolved")), allow_nan=False
            )
        return replace(self, updated_at=advanced_time(self.updated_at), **changes)

    def _before_submission(self):
        if self.simulation_intent_ref or self.simulation_invoked or self.used:
            raise ValueError("recorded submission must be reconciled before new work")

    def preregister(self, batch_id, prereg_ref):
        self._before_submission()
        if not batch_id or not prereg_ref or self.batch_id:
            raise ValueError("preregistration requires a new batch and evidence")
        return self._advance(
            status="definition_validated", batch_id=batch_id, prereg_ref=str(prereg_ref)
        )

    def await_authorization(self, manifest_ref):
        self._before_submission()
        if not self.prereg_ref or not manifest_ref:
            raise ValueError(
                "authorization handoff requires preregistration and manifest"
            )
        return self._advance(
            status="awaiting_independent_authorization", manifest_ref=str(manifest_ref)
        )

    def stop(self, reason="stop_requested_before_simulation"):
        self._before_submission()
        return self._advance(status="user_stopped", unresolved=(reason,))

    def reject_duplicate(self):
        self._before_submission()
        return self._advance(
            status="duplicate_proposal_blocked",
            unresolved=("duplicate_candidate_definition",),
        )

    def prepare_submission(self, intent_ref):
        self._before_submission()
        if not self.batch_id or not self.prereg_ref or not intent_ref:
            raise ValueError("submission requires preregistration")
        if self.status != "definition_validated":
            raise ValueError("only a validated definition can enter submission")
        return self._advance(
            status="simulation_prepared",
            simulation_intent_ref=str(intent_ref),
            reserved=1,
        )

    def begin_submission(self):
        if self.status != "simulation_prepared" or not self.simulation_intent_ref:
            raise ValueError("submission must follow a durable intent")
        return self._advance(status="simulation_posting", simulation_invoked=True)

    def unknown(self, reason):
        if not self.simulation_intent_ref:
            raise ValueError("unknown operation requires its original intent")
        return self._advance(status="outcome_unknown", unresolved=(reason,))

    def read_back(self, *, alpha_id, intent_ref, response_ref, readback_ref, runner):
        if self.simulation_intent_ref != str(intent_ref):
            raise ValueError("readback belongs to a different intent")
        if self.candidate_alpha_id not in (None, alpha_id):
            raise ValueError("readback cannot replace the candidate identity")
        if not alpha_id or not readback_ref:
            raise ValueError("readback requires a verified candidate identity")
        # Reconciliation may reuse a finished readback. Keep its qualification
        # until a replacement is completely published.
        status = (
            self.status
            if self.status == "candidate_evaluated"
            else "simulated_pending_audit"
        )
        return self._advance(
            status=status,
            candidate_alpha_id=alpha_id,
            response_ref=str(response_ref),
            readback_ref=str(readback_ref),
            runner_json=json.dumps(runner, allow_nan=False),
            simulation_invoked=True,
            reserved=0,
            used=1,
            unresolved=(),
        )

    def attach_audit(self, audit_ref):
        if not self.readback_ref or not audit_ref:
            raise ValueError("audit must follow verified readback")
        return self._advance(audit_ref=str(audit_ref))

    def evaluate(self, qualification, policy_sha256):
        if not self.audit_ref or qualification.alpha_id != self.candidate_alpha_id:
            raise ValueError("qualification does not match the audited readback")
        return self._advance(
            status="candidate_evaluated",
            candidate_id=qualification.candidate_id,
            candidate_status=qualification.candidate_status,
            preferred_status=qualification.preferred["status"],
            policy_sha256=policy_sha256,
            candidate_record_ref=qualification.candidate_ref,
            preferred_record_ref=qualification.preferred_ref,
            unresolved=tuple(qualification.candidate_pending),
        )
