"""Immutable simulation receipts and local evidence verification."""

from alpha_research.state.filesystem import LocalFileSystem
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json


class SimulationReadbackError(ValueError):
    """The platform response does not prove a complete simulation result."""


@dataclass(frozen=True)
class SimulationResponse:
    result_json: str
    response_ref: Path
    response_sha256: str

    @property
    def result(self):
        return json.loads(self.result_json)


@dataclass(frozen=True)
class SimulationReadback:
    rows_json: str
    receipt_ref: Path

    @property
    def rows(self):
        return json.loads(self.rows_json)


def valid_single_readback(rows, *, source_alpha_id=None):
    """Validate the result identity before settling a non-idempotent Intent."""
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return False
    row = rows[0]
    alpha_id = row.get("alpha_id")
    details = row.get("details")
    return (
        isinstance(alpha_id, str)
        and bool(alpha_id.strip())
        and alpha_id != source_alpha_id
        and row.get("success") is not False
        and isinstance(details, dict)
        and details.get("id", alpha_id) == alpha_id
    )


class SimulationReceiptStore:
    def __init__(self, intents):
        self.intents = intents

    def response(self, path):
        record = self.intents.load(path).snapshot
        ref = record.get("response_ref")
        if not isinstance(ref, str):
            raise SimulationReadbackError("recorded response is unavailable")
        response_path = self.intents.resolve(ref)
        if response_path.parent != self.intents.resolve(path).parent:
            raise SimulationReadbackError(
                "response is outside the simulation evidence directory"
            )
        result = json.loads(LocalFileSystem.path(response_path).read_text(encoding="utf-8"))
        raw = json.dumps(
            result, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if digest != record.get("response_sha256"):
            raise SimulationReadbackError(
                "recorded simulation response fingerprint changed"
            )
        return SimulationResponse(raw, response_path, digest)

    def readback(self, path, *, expected_count=1, source_alpha_id=None):
        record = self.intents.load(path).snapshot
        if record["status"] != "READ_BACK":
            raise SimulationReadbackError("simulation has no completed readback")
        response = self.response(path)
        ref = self.intents.resolve(record["receipt_ref"])
        if ref.parent != self.intents.resolve(path).parent:
            raise SimulationReadbackError(
                "receipt is outside the simulation evidence directory"
            )
        receipt = json.loads(LocalFileSystem.path(ref).read_text(encoding="utf-8"))
        rows = [receipt] if expected_count == 1 else receipt
        if (
            not isinstance(rows, list)
            or len(rows) != expected_count
            or rows != response.result.get("results")
            or not all(
                valid_single_readback([row], source_alpha_id=source_alpha_id)
                for row in rows
            )
            or len({row["alpha_id"] for row in rows}) != expected_count
        ):
            raise SimulationReadbackError("READ_BACK response and receipt do not agree")
        return response, SimulationReadback(
            json.dumps(rows, ensure_ascii=False, allow_nan=False), ref
        )
