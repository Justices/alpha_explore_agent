"""Preserve platform diagnostics for research recovery and capacity reconciliation."""

from datetime import datetime, timezone
from uuid import uuid4

from alpha_research.integrations.brain.common import (
    PlatformError, PlatformNetworkError, PlatformSimulationError,
    SIMULATION_TERMINAL_FAILURES,
)
from alpha_research.integrations.brain.runtime.evidence import simulation_path, read_platform_json
from alpha_research.integrations.brain.runtime.terminal_capacity import terminal_failure_evidence
from alpha_research.state.store import atomic_write_json, file_sha256


def save_simulation_failure(collector, request, paths, progress, failure):
    evidence = {
        "schema_version": 1,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "request_sha256": progress["request_sha256"],
        "receipt_sha256": progress["receipt_sha256"],
        "resume_url": progress["resume_url"],
        "failed_location": failure.location,
        "response": failure.response,
        "children": [],
    }
    output = paths["output"]
    code = failure.code

    def remember_terminal():
        marker = paths.get("post_started")
        if marker is not None:
            try:
                proof = terminal_failure_evidence(marker, read_platform_json(marker), progress)
                if proof is not None:
                    progress["terminal_failure"] = proof
                    return proof
            except PlatformError:
                pass  # Missing evidence must retain occupancy.

    # Preserve an already verified historical observation before replacing
    # last_failure with an incomplete observation from another recovery read.
    previous_terminal = remember_terminal()

    def persist():
        nonlocal previous_terminal
        # Publish a new immutable observation before moving the progress pointer.
        # Interrupted pointer writes must leave its previous digest valid.
        target = output.with_name(f"{output.stem}.failure.{uuid4().hex}.json")
        evidence["error_code"] = code
        atomic_write_json(target, evidence)
        # A failure is diagnostic evidence, never a COMPLETE receipt. The
        # ledger frees capacity only after every original child is terminal.
        progress["last_failure"] = {
            "operation": "READ_SIMULATION", "error_code": code,
            "evidence_ref": str(target), "evidence_sha256": file_sha256(target),
        }
        # Timestamp only the first newly verified full terminal observation.
        # An older proof without timing remains unknown, not backdated.
        verified = remember_terminal()
        if verified is not None and verified != previous_terminal:
            progress["terminal_capacity_observed_at"] = datetime.now(timezone.utc).isoformat()
            progress["terminal_capacity_evidence_sha256"] = verified["evidence_sha256"]
        previous_terminal = verified
        atomic_write_json(paths["progress"], progress)

    persist()  # Preserve the parent even if a subsequent child read is interrupted.
    parent_location = simulation_path(progress["resume_url"])
    parent = failure.response
    if simulation_path(failure.location) != parent_location:
        try:
            parent = collector.transport.json(collector._readback_request(parent_location))
            if not isinstance(parent, dict):
                raise PlatformError("unreadable simulation parent diagnostic")
            evidence["parent_response"] = parent
        except PlatformNetworkError as exc:
            evidence["parent_read_error"] = exc.recovery_code
            parent = {}
        except PlatformError:
            evidence["parent_read_error"] = "SIMULATION_DIAGNOSTIC_UNAVAILABLE"
            parent = {}
        persist()
    children = parent.get("children")
    if (isinstance(children, list)
            and 1 < len(children) <= 8
            and len(children) == len(request["variants"])):
        for child in children:
            entry = {}
            evidence["children"].append(entry)
            location = (child.get("location") or child.get("id")) if isinstance(child, dict) else child
            try:
                if isinstance(location, str) and not location.startswith(("/", "https://")):
                    location = "/simulations/" + location
                location = simulation_path(location)
            except PlatformError:
                entry["read_error"] = "INVALID_SIMULATION_LOCATION"
                persist()
                continue
            entry["location"] = location
            try:
                response = collector.transport.json(collector._readback_request(location))
                if not isinstance(response, dict):
                    raise PlatformError("unreadable simulation diagnostic")
                entry["response"] = response
                if str(response.get("status") or "").upper() in SIMULATION_TERMINAL_FAILURES:
                    child_failure = PlatformSimulationError(location, response)
                    if child_failure.code == "SIMULATION_RESOURCE_LIMIT":
                        code = child_failure.code
            except PlatformNetworkError as exc:
                entry["read_error"] = exc.recovery_code
            except PlatformError:
                entry["read_error"] = "SIMULATION_DIAGNOSTIC_UNAVAILABLE"
            persist()
    return PlatformSimulationError(failure.location, failure.response, code=code)
