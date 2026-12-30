"""Validate declared Regular comparisons before novelty checks and economic review."""

from itertools import groupby

from alpha_research.errors import BatchRecoveryRequired


# Siblings in a declared comparison, independent of the model and simulation packet sizes.
MAX_SIGNAL_SIBLINGS = 6


def selection_units(variants):
    """Keep controls together. Each independently proposed signal can pass or fail on its own."""
    for declared, run in groupby(variants, key=lambda row: "comparison" in row):
        if not declared:
            yield from ([row] for row in run)
            continue
        for family in _declared_families(list(run)):
            if family[0]["comparison"]["stage"] == "signal":
                yield from ([row] for row in family)
            else:
                yield family


def _family_stages(comparison):
    if comparison.get("stage") != "signal":
        return ("baseline", "mechanism", "control")
    if "signal_count" not in comparison:
        return ("signal",)
    count = comparison["signal_count"]
    if type(count) is not int or not 2 <= count <= MAX_SIGNAL_SIBLINGS:
        raise BatchRecoveryRequired("invalid standalone signal count")
    return ("signal",) * count


def _declared_families(variants):
    seen = set()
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
        if len(family) != len(stages):
            raise BatchRecoveryRequired("signal family is incomplete")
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
        yield family
        offset += len(family)
