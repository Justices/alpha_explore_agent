"""Shared constants and deterministic helpers for the Regular field pipeline."""
import os

from alpha_research.domain.simulation_limits import GROUP_SIZE, MAX_SLOTS, simulation_slots
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired


# Model output includes full research rationale for up to three variants per
# field. Keep this budget separate from the BRAIN submission group size.
MODEL_FIELD_PACKET_SIZE = 4
FAMILY_GROUP_POLICY = "complete_family_v1"


def pack_signal_families(variants, *, capacity=GROUP_SIZE, single_family=False):
    """Pack approved contiguous families in order without splitting one."""
    if type(capacity) is not int or not 1 <= capacity <= GROUP_SIZE:
        raise ValueError("invalid signal group capacity")
    groups, group, seen = [], [], set()
    offset = 0
    while offset < len(variants):
        first = variants[offset]
        comparison = first.get("comparison") if isinstance(first, dict) else None
        if not isinstance(comparison, dict):
            raise BatchRecoveryRequired("signal family comparison is missing")
        family_id, field = comparison.get("relationship_id"), first.get("field_id")
        if (not isinstance(family_id, str) or not family_id
                or not isinstance(field, str) or not field or family_id in seen):
            raise BatchRecoveryRequired("signal family identity is invalid or repeated")
        stages = ("signal",) if comparison.get("stage") == "signal" else ("baseline", "mechanism", "control")
        family = variants[offset:offset + len(stages)]
        if len(family) != len(stages) or len(family) > capacity:
            raise BatchRecoveryRequired("signal family is incomplete or exceeds group capacity")
        for item, expected in zip(family, stages):
            current = item.get("comparison") if isinstance(item, dict) else None
            if (not isinstance(current, dict) or item.get("field_id") != field
                    or current.get("relationship_id") != family_id
                    or current.get("stage") != expected):
                raise BatchRecoveryRequired("signal family order or identity changed")
        seen.add(family_id)
        if group and (single_family or len(group) + len(family) > capacity):
            groups.append(group)
            group = []
        group.extend(family)
        offset += len(family)
    if group:
        groups.append(group)
    return groups


ANCHOR_PACKING = "selected_anchors_v1"


def generation_ranges(fields, anchors, generation):
    """Keep the raw cursor and skip evidence, but count only selected anchors."""
    start = 0
    count = 0
    compact = generation.get("packing") == ANCHOR_PACKING
    for index, field in enumerate(fields):
        if not compact or field in anchors:
            count += 1
        if count == generation["packet_size"] or index + 1 == len(fields):
            yield start, index + 1
            start, count = index + 1, 0


def field_generation_progress(saved, field_count):
    """Resume only a cursor created under the current model packet contract."""
    if saved is None:
        return {"next_field_offset": 0, "packet_size": MODEL_FIELD_PACKET_SIZE}
    if not isinstance(saved, dict):
        raise BatchRecoveryRequired("saved field generation cursor is invalid")
    cursor, packet = saved.get("next_field_offset"), saved.get("packet_size")
    if (type(cursor) is not int or not 0 <= cursor <= field_count
            or type(packet) is not int
            or packet != MODEL_FIELD_PACKET_SIZE
            or saved.get("packing") not in (None, ANCHOR_PACKING)
            or (not saved.get("packing") and cursor != field_count and cursor % packet)):
        raise BatchRecoveryRequired("saved field generation cursor is invalid")
    return dict(saved)


def research_slots(value=None):
    raw = os.environ.get("ALPHA_SIMULATION_SLOTS", str(MAX_SLOTS)) if value is None else str(value)
    try:
        if not raw.isascii() or not raw.isdecimal() or str(int(raw)) != raw:
            raise ValueError
        return simulation_slots(int(raw))
    except ValueError as exc:
        raise ResearchError(f"ALPHA_SIMULATION_SLOTS must be an integer from 1 to {MAX_SLOTS}") from exc



