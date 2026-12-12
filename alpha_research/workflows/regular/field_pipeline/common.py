"""Shared constants and deterministic helpers for the Regular field pipeline."""
import hashlib
import os

from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired


MAX_SLOTS = 8
GROUP_SIZE = 8
# Model output includes full research rationale for up to three variants per
# field. Keep this budget separate from the BRAIN submission group size.
MODEL_FIELD_PACKET_SIZE = 4
_LEGACY_MODEL_PACKET_SIZES = {8, 16}


def field_generation_progress(saved, field_count):
    """Validate the original cursor before shrinking future model requests."""
    if saved is None:
        return {"next_field_offset": 0, "packet_size": MODEL_FIELD_PACKET_SIZE}
    if not isinstance(saved, dict):
        raise BatchRecoveryRequired("saved field generation cursor is invalid")
    cursor, packet = saved.get("next_field_offset"), saved.get("packet_size")
    if (type(cursor) is not int or not 0 <= cursor <= field_count
            or type(packet) is not int
            or packet not in (_LEGACY_MODEL_PACKET_SIZES | {MODEL_FIELD_PACKET_SIZE})
            or (cursor != field_count and cursor % packet)):
        raise BatchRecoveryRequired("saved field generation cursor is invalid")
    # Both legacy sizes are multiples of four. No previously accepted field
    # is revisited and the original group index/receipts remain untouched.
    return {**saved, "packet_size": MODEL_FIELD_PACKET_SIZE}


def research_slots(value=None):
    raw = os.environ.get("ALPHA_SIMULATION_SLOTS", "8") if value is None else str(value)
    if raw not in {str(i) for i in range(1, MAX_SLOTS + 1)}:
        raise ResearchError("ALPHA_SIMULATION_SLOTS must be an integer from 1 to 8")
    return int(raw)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
