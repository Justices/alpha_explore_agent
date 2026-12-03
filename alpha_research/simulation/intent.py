"""Simulation aggregate: immutable request evidence and legal state transitions."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from alpha_research.state.fingerprint import fingerprint_json


_TRANSITIONS = {
    "PREPARED": {"POSTING", "STOPPED_BEFORE_SUBMISSION"},
    "STOPPED_BEFORE_SUBMISSION": {"POSTING"},
    "POSTING": {"RESPONSE_RECEIVED", "OUTCOME_UNKNOWN"},
    "RESPONSE_RECEIVED": {"READ_BACK", "OUTCOME_UNKNOWN"},
    "READ_BACK": set(),
    # Reconciliation may settle an unknown outcome; reposting is never allowed.
    "OUTCOME_UNKNOWN": {"RESPONSE_RECEIVED"},
}


def _digest(value):
    return fingerprint_json(value)


def _now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class SimulationIntent:
    record_json: str

    @classmethod
    def from_record(cls, record):
        if not isinstance(record, dict) or record.get("schema_version") != 1:
            raise ValueError("simulation intent does not match the current schema")
        if record.get("workflow") not in {
            "regular",
            "diagnostic",
            "super",
            "optimization",
        }:
            raise ValueError("unsupported simulation workflow")
        if record.get("status") not in _TRANSITIONS:
            raise ValueError("simulation intent has an invalid status")
        for key in ("run_id", "batch_id"):
            if not isinstance(record.get(key), str) or not record[key].strip():
                raise ValueError(f"{key} is required")
        if not isinstance(record.get("request"), dict) or not isinstance(
            record.get("settings"), dict
        ):
            raise ValueError("request and settings must be objects")
        if _digest(
            {"request": record["request"], "settings": record["settings"]}
        ) != record.get("request_sha256"):
            raise ValueError("simulation intent request fingerprint changed")
        if not isinstance(record.get("history"), list) or not record["history"]:
            raise ValueError("simulation intent history is missing")
        if not isinstance(record.get("metadata"), dict):
            raise ValueError("simulation intent metadata must be an object")
        previous = None
        for item in record["history"]:
            if not isinstance(item, dict) or not isinstance(item.get("at"), str):
                raise ValueError("simulation intent history is malformed")
            current = item.get("status")
            if previous is None:
                valid = current == "PREPARED" and "from" not in item
            else:
                valid = item.get("from") == previous and current in _TRANSITIONS.get(
                    previous, set()
                )
            if not valid:
                raise ValueError("simulation intent history has an invalid transition")
            previous = current
        if previous != record["status"]:
            raise ValueError("simulation intent status conflicts with its history")
        return cls(json.dumps(record, ensure_ascii=False, allow_nan=False))

    @classmethod
    def prepare(cls, *, workflow, run_id, batch_id, request, settings, metadata=None):
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("metadata must be an object")
        metadata = dict(metadata or {})
        metadata.setdefault(
            "runner",
            {
                "case_key": run_id,
                "run_id": run_id,
                "batch_id": batch_id,
                "label": "super"
                if "selection" in request
                else request.get("label", "production"),
            },
        )
        now = _now()
        return cls.from_record(
            {
                "schema_version": 1,
                "workflow": workflow,
                "run_id": run_id,
                "batch_id": batch_id,
                "status": "PREPARED",
                "request_sha256": _digest({"request": request, "settings": settings}),
                "request": request,
                "settings": settings,
                "metadata": metadata or {},
                "receipt_ref": None,
                "history": [{"status": "PREPARED", "at": now}],
                "created_at": now,
                "updated_at": now,
            }
        )

    @property
    def snapshot(self):
        return json.loads(self.record_json)

    @property
    def status(self):
        return self.snapshot["status"]

    def advance(
        self,
        *,
        expected_status,
        status,
        receipt_ref=None,
        response_sha256=None,
        response_ref=None,
        alpha_ids=None,
    ):
        record = self.snapshot
        if self.status != expected_status:
            raise ValueError(
                f"simulation intent state mismatch: expected {expected_status}, found {self.status}"
            )
        if status not in _TRANSITIONS.get(expected_status, set()):
            raise ValueError(
                f"invalid simulation intent transition: {expected_status} -> {status}"
            )
        if status == "READ_BACK":
            if not isinstance(receipt_ref, str) or not receipt_ref.strip():
                raise ValueError("READ_BACK requires a receipt reference")
            record["receipt_ref"] = receipt_ref
        if response_ref is not None:
            if not isinstance(response_ref, str) or not response_ref.strip():
                raise ValueError("response_ref must be a nonempty path")
            record["response_ref"] = response_ref
        if response_sha256 is not None:
            if (
                not isinstance(response_sha256, str)
                or len(response_sha256) != 64
                or any(c not in "0123456789abcdef" for c in response_sha256)
            ):
                raise ValueError("response_sha256 must be a SHA-256 hex digest")
            record["response_sha256"] = response_sha256
        if alpha_ids is not None:
            if (
                status != "READ_BACK"
                or not isinstance(alpha_ids, list)
                or not alpha_ids
                or any(not isinstance(x, str) or not x for x in alpha_ids)
                or len(set(alpha_ids)) != len(alpha_ids)
            ):
                raise ValueError("READ_BACK requires distinct Alpha identities")
            record["alpha_ids"] = list(alpha_ids)
        record["status"] = status
        record["updated_at"] = _now()
        record["history"].append(
            {"from": expected_status, "status": status, "at": record["updated_at"]}
        )
        return self.from_record(record)
