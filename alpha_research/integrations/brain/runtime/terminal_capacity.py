"""Verify terminal failure observations without claiming a successful readback."""

from pathlib import Path
import re

from alpha_research.integrations.brain.common import PlatformError, SIMULATION_TERMINAL_FAILURES
from alpha_research.integrations.brain.runtime.evidence import read_platform_json, simulation_path
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.store import file_sha256


def _location(value):
    if isinstance(value, dict):
        value = value.get("location") or value.get("id")
    if isinstance(value, str) and not value.startswith(("/", "https://")):
        value = "/simulations/" + value
    return simulation_path(value)


def _terminal(response, location):
    return (isinstance(response, dict)
            and str(response.get("status") or "").upper() in SIMULATION_TERMINAL_FAILURES | {"COMPLETE"}
            and response.get("id", location.rsplit("/", 1)[-1]) == location.rsplit("/", 1)[-1]
            and not response.get("children"))


def terminal_failure_settled(marker_path, marker, progress):
    """False means retain occupancy, including missing or altered evidence.

    Historical failure receipts are sufficient when every original child has
    an observed terminal response. No POST marker, intent or result is changed.
    """
    return terminal_failure_evidence(marker_path, marker, progress) is not None


def terminal_failure_evidence(marker_path, marker, progress):
    if not isinstance(progress, dict):
        return None
    for last in (progress.get("terminal_failure"), progress.get("last_failure")):
        if _verified_observation(marker_path, marker, progress, last):
            return last
    return None


def _verified_observation(marker_path, marker, progress, last):
    try:
        if not isinstance(progress, dict) or progress.get("status") != "SUBMITTED":
            return False
        base = marker_path.with_suffix("").with_suffix("")
        if not isinstance(last, dict) or last.get("operation") != "READ_SIMULATION":
            return False
        evidence_path = Path(last["evidence_ref"])
        if (evidence_path.parent.resolve() != marker_path.parent.resolve()
                or not re.fullmatch(re.escape(base.name) + r"\.failure\.[a-f0-9]{32}\.json", evidence_path.name)):
            return False
        request_path = base.with_suffix(".request.json")
        receipt_path = base.with_suffix(".admission.json")
        for path in (request_path, receipt_path, evidence_path):
            target = LocalFileSystem.path(path)
            if target.is_symlink() or not target.is_file() or target.stat().st_size > 5 * 1024 * 1024:
                return False
        if file_sha256(evidence_path) != last.get("evidence_sha256"):
            return False
        evidence = read_platform_json(evidence_path)
        for key, path in (("request_sha256", request_path), ("receipt_sha256", receipt_path)):
            digest = file_sha256(path)
            if any(value.get(key) != digest for value in (marker, progress, evidence)):
                return False
        if marker.get("submission_attempt_id") != progress.get("submission_attempt_id"):
            return False
        parent_location = simulation_path(progress["resume_url"])
        if simulation_path(evidence["resume_url"]) != parent_location:
            return False
        failed_location = simulation_path(evidence["failed_location"])
        variants = read_platform_json(request_path).get("variants")
        if not isinstance(variants, list) or not 1 <= len(variants) <= 8:
            return False
        failure = evidence["response"]
        parent = failure if failed_location == parent_location else evidence.get("parent_response")
        if (not isinstance(parent, dict)
                or str(parent.get("status") or "").upper() not in SIMULATION_TERMINAL_FAILURES | {"COMPLETE"}
                or parent.get("id", parent_location.rsplit("/", 1)[-1]) != parent_location.rsplit("/", 1)[-1]):
            return False
        if (not isinstance(failure, dict)
                or str(failure.get("status") or "").upper() not in SIMULATION_TERMINAL_FAILURES):
            return False
        if len(variants) == 1:
            return failed_location == parent_location and _terminal(parent, parent_location)
        children = parent.get("children")
        if not isinstance(children, list) or len(children) != len(variants):
            return False
        locations = [_location(child) for child in children]
        if len(set(locations)) != len(locations) or parent_location in locations:
            return False
        if failed_location != parent_location and (
                failed_location not in locations or not _terminal(failure, failed_location)):
            return False
        observations = evidence.get("children")
        if not isinstance(observations, list) or len(observations) != len(locations):
            return False
        observed = []
        for child in observations:
            location = simulation_path(child["location"])
            if child.get("read_error") or not _terminal(child.get("response"), location):
                return False
            observed.append(location)
        return sorted(observed) == sorted(locations)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, PlatformError):
        return False
