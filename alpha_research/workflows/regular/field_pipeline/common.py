"""Shared constants and deterministic helpers for the Regular field pipeline."""

from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.domain.signal_variants import MAX_REVIEW_VARIANTS
from alpha_research.workflows.regular.errors import BatchRecoveryRequired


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
