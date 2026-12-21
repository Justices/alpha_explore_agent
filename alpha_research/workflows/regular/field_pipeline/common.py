"""Shared constants and deterministic helpers for the Regular field pipeline."""
import os

from alpha_research.domain.simulation_limits import GROUP_SIZE, MAX_SLOTS, simulation_slots
from alpha_research.domain.signal_variants import MAX_REVIEW_VARIANTS, STANDALONE_POLICY
from alpha_research.workflows.regular.contracts import FIXED_FIELD_PACKET_SIZE
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired


# Construction packets count target fields. Independent reviews and BRAIN
# simulation groups each have their own expression limits.
MODEL_FIELD_PACKET_SIZE = 4
FAMILY_GROUP_POLICY = "complete_family_v1"


def _family_stages(comparison):
    if comparison.get("stage") != "signal":
        return ("baseline", "mechanism", "control")
    if "signal_count" not in comparison:
        return ("signal",)
    count = comparison["signal_count"]
    if type(count) is not int or not 2 <= count <= MAX_REVIEW_VARIANTS:
        raise BatchRecoveryRequired("invalid standalone signal count")
    return ("signal",) * count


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
        stages = _family_stages(comparison)
        family = variants[offset:offset + len(stages)]
        if len(family) != len(stages) or len(family) > capacity:
            raise BatchRecoveryRequired("signal family is incomplete or exceeds group capacity")
        shapes = set()
        for index, (item, expected) in enumerate(zip(family, stages), 1):
            current = item.get("comparison") if isinstance(item, dict) else None
            if (not isinstance(current, dict) or item.get("field_id") != field
                    or current.get("relationship_id") != family_id
                    or current.get("stage") != expected):
                raise BatchRecoveryRequired("signal family order or identity changed")
            if expected == "signal" and len(stages) > 1:
                shape = current.get("structure_fingerprint")
                if (type(current.get("signal_index")) is not int or current["signal_index"] != index
                        or type(current.get("signal_count")) is not int or current["signal_count"] != len(stages)
                        or current.get("parent_expression") is not None
                        or not isinstance(shape, str) or len(shape) != 64 or shape in shapes):
                    raise BatchRecoveryRequired("standalone signal order, size or structure changed")
                shapes.add(shape)
            elif "signal_count" in current or "signal_index" in current:
                raise BatchRecoveryRequired("unexpected standalone sibling metadata")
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
FIXED_ANCHOR_PACKING = "selected_anchors_10_v1"


def generation_ranges(fields, anchors, generation):
    """Keep the raw cursor and skip evidence, but count only selected anchors."""
    start = 0
    count = 0
    compact = generation.get("packing") in (ANCHOR_PACKING, FIXED_ANCHOR_PACKING)
    for index, field in enumerate(fields):
        if not compact or field in anchors:
            count += 1
        if count == generation["packet_size"] or index + 1 == len(fields):
            yield start, index + 1
            start, count = index + 1, 0


def field_generation_progress(saved, field_count, *, fixed=False):
    """Freeze the size at creation. A saved cursor owns its original packing."""
    if saved is None:
        if fixed:
            return {"next_field_offset": 0, "packet_size": FIXED_FIELD_PACKET_SIZE,
                    "packing": FIXED_ANCHOR_PACKING}
        return {"next_field_offset": 0, "packet_size": MODEL_FIELD_PACKET_SIZE}
    if not isinstance(saved, dict):
        raise BatchRecoveryRequired("saved field generation cursor is invalid")
    cursor, packet = saved.get("next_field_offset"), saved.get("packet_size")
    packing = saved.get("packing")
    expected = FIXED_FIELD_PACKET_SIZE if packing == FIXED_ANCHOR_PACKING else MODEL_FIELD_PACKET_SIZE
    if (type(cursor) is not int or not 0 <= cursor <= field_count
            or type(packet) is not int or packet != expected
            or packing not in (None, ANCHOR_PACKING, FIXED_ANCHOR_PACKING)
            or ("standalone_policy" in saved and saved["standalone_policy"] != STANDALONE_POLICY)
            or (not packing and cursor != field_count and cursor % packet)):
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



