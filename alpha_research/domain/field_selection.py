"""Explicit field identities and definition fingerprints for diagnostic tasks."""
import re

from alpha_research.domain.field_probe_policy import MAX_FIELDS_PER_PRESTUDY, MAX_PROBES_PER_FIELD


def prestudy_fields(rows):
    """Number eligible fields once across the entire validated partition."""
    return sorted(
        (row for row in rows if row.get("type") in ("MATRIX", "VECTOR")
         and isinstance(row.get("description"), str) and row["description"].strip()),
        key=lambda row: row["id"],
    )


def field_refs(values):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_FIELDS_PER_PRESTUDY:
        raise ValueError("field selection requires 1–100 explicit references")
    result = []
    for row in values:
        if isinstance(row, str):
            name, separator, digest = row.partition("=")
            if not separator:
                raise ValueError("field reference requires ID=SHA256")
        elif isinstance(row, (list, tuple)) and len(row) == 2:
            name, digest = row
        else:
            raise ValueError("invalid field reference")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", name)
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("invalid field identity or definition digest")
        result.append((name, digest))
    if len({name for name, _ in result}) != len(result):
        raise ValueError("duplicate field selection")
    return tuple(sorted(result))


def validate_selection(offset, count, refs):
    if refs is not None:
        if offset is not None or count is not None:
            raise ValueError("explicit fields cannot be combined with an offset/count selection")
        return field_refs(refs)
    if type(offset) is not int or offset < 0 or type(count) is not int or not 1 <= count <= MAX_FIELDS_PER_PRESTUDY:
        raise ValueError("field prestudy requires a bounded selection")
    return None


def validate_missing_probes(keys, refs, limit):
    if keys is None:
        return None
    if (not refs or len(refs) != 1 or not isinstance(keys, (list, tuple))
            or not 1 <= len(keys) <= MAX_PROBES_PER_FIELD or len(keys) != limit
            or any(not isinstance(k, str) or not re.fullmatch(r"[a-f0-9]{64}", k) for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError("补测必须绑定一个字段及与预算一致的唯一条件")
    return tuple(sorted(keys))
