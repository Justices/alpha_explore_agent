"""Shared platform field metadata predicates over an exact catalog snapshot.

No platform calls, inferred theme membership, or underutilization thresholds.
Missing metadata never satisfies an active filter.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import math
import re

FIELD_FILTER_KEYS = frozenset({
    "coverage_min", "coverage_max", "date_coverage_min", "date_coverage_max",
    "alpha_count_min", "alpha_count_max", "date_created_from", "date_created_to",
    "date_added_from", "date_added_to",  # legacy query aliases
    "theme", "underutilized",
})


def _number(value, *, count=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("字段数值筛选无效")
    if count:
        if not re.fullmatch(r"[0-9]{1,16}", str(value)):
            raise ValueError("Alpha 数量必须为非负整数")
        result = int(value)
        if result > 9007199254740991:
            raise ValueError("Alpha 数量超出安全整数范围")
    else:
        result = float(value)
        if not math.isfinite(result) or not 0 <= result <= 100:
            raise ValueError("Coverage 百分比必须在 0–100 之间")
    return result


def _timestamp(value, *, allow_day=False, end_day=False):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("Date created 必须为日期或带时区的 ISO 时间")
    if allow_day and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        # UI date inputs follow the observed BRAIN Eastern-midnight convention.
        day = date.fromisoformat(value) + timedelta(days=int(end_day))
        stamp = datetime.combine(day, time.min, ZoneInfo("America/New_York"))
    else:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            raise ValueError("Date created 时间必须带时区")
    return stamp.astimezone(timezone.utc)


def _created(row):
    try:
        return _timestamp(row.get("dateCreated"), allow_day=True)
    except (ValueError, TypeError, OverflowError):
        return None


def _flag(row, *keys):
    # Support explicit boolean metadata only; contradictory aliases are unknown.
    values = [row[key] for key in keys if key in row]
    if not values or any(type(value) is not bool for value in values) or len(set(values)) != 1:
        return None
    return values[0]


def _themes(row):
    """Preserve native theme membership; missing/malformed is not an empty list."""
    values = row.get("themes")
    if not isinstance(values, list):
        return None
    if any(not ((isinstance(value, str) and value.strip()) or
                (isinstance(value, dict) and any(isinstance(value.get(key), str)
                 and value[key].strip() for key in ("id", "name"))))
           for value in values):
        return None
    return values


def field_filter_metadata(row):
    stamp = _created(row)
    original = row.get("dateCreated")
    created = (original if isinstance(original, str) and len(original) == 10
               else stamp.astimezone(ZoneInfo("America/New_York")).isoformat()) if stamp else None
    themes = _themes(row)
    theme = (bool(themes) if themes is not None else
             None if "themes" in row else _flag(row, "theme", "isTheme"))
    return {"themes": themes, "theme": theme,
            "underutilized": _flag(row, "underutilized", "isUnderutilized"),
            "date_created": created}


def _entity(value):
    if isinstance(value, str) and value.strip():
        return {"id": value, "name": None}
    if not isinstance(value, dict):
        return None
    identity = {key: value.get(key) if isinstance(value.get(key), str) and value[key].strip()
                else None for key in ("id", "name")}
    return identity if any(identity.values()) else None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _finite(value, *, unit_interval=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return value if not unit_interval or value <= 1 else None


def field_catalog_metadata(row):
    """Single display projection of native fields, without changing evidence bytes."""
    return {
        "dataset": _entity(row.get("dataset")),
        "category": _entity(row.get("category")),
        "subcategory": _entity(row.get("subcategory")),
        "region": row.get("region") if isinstance(row.get("region"), str) else None,
        "delay": row.get("delay") if type(row.get("delay")) is int else None,
        "universe": row.get("universe") if isinstance(row.get("universe"), str) else None,
        "alpha_count": _count(row.get("alphaCount")),
        "user_count": _count(row.get("userCount")),
        "coverage": _finite(row.get("coverage"), unit_interval=True),
        "date_coverage": _finite(row.get("dateCoverage"), unit_interval=True),
        "pyramid_multiplier": _finite(row.get("pyramidMultiplier")),
        # Some legacy datasets provide units. Keep it available to consumers,
        # but do not treat it as a required platform column.
        "units": row.get("units") if isinstance(row.get("units"), str) else None,
        **field_filter_metadata(row),
    }


class FieldFilters:
    def __init__(self, *, q="", field_type=None, filters=None):
        if not isinstance(q, str) or len(q) > 200 or field_type not in (None, "", "MATRIX", "VECTOR", "GROUP"):
            raise ValueError("字段搜索或类型无效")
        if filters is None:
            filters = {}
        if not isinstance(filters, dict) or set(filters) - FIELD_FILTER_KEYS:
            raise ValueError("字段筛选参数无效")
        filters = dict(filters)
        for suffix in ('from', 'to'):
            old, new = 'date_added_' + suffix, 'date_created_' + suffix
            if old in filters:
                if new in filters and filters[new] != filters[old]:
                    raise ValueError('创建日期筛选参数冲突')
                filters[new] = filters.pop(old)
        criteria = {}
        for key, value in filters.items():
            if value is None or value == "":
                continue
            if key in {"theme", "underutilized"}:
                if value not in ("1", "0"):
                    raise ValueError("字段标记筛选无效")
                if value == "1":
                    criteria[key] = True
            elif key.startswith("date_created_"):
                criteria[key] = _timestamp(value, allow_day=True, end_day=key == "date_created_to").isoformat()
            else:
                criteria[key] = _number(value, count=key.startswith("alpha_count_"))
        for lower, upper in (("coverage_min", "coverage_max"), ("date_coverage_min", "date_coverage_max"),
                             ("alpha_count_min", "alpha_count_max"), ("date_created_from", "date_created_to")):
            if lower in criteria and upper in criteria and criteria[lower] > criteria[upper]:
                raise ValueError("字段筛选下限不能大于上限")
        self.search = q
        self.q = q.casefold()
        self.field_type = field_type or None
        self.criteria = criteria

    def platform_parameters(self):
        """Exact observed /data-fields parameter names; no scope or pagination here."""
        params = {}
        if self.search:
            params["search"] = self.search
        if self.field_type:
            params["type"] = self.field_type
        for prefix, name in (("coverage", "coverage"), ("date_coverage", "dateCoverage"), ("alpha_count", "alphaCount")):
            for suffix, operator in (("_min", ">"), ("_max", "<")):
                value = self.criteria.get(prefix + suffix)
                if value is not None:
                    params[name + operator] = value if prefix == "alpha_count" else value / 100
        for key, operator in (("date_created_from", ">"), ("date_created_to", "<")):
            if key in self.criteria:
                params["dateCreated" + operator] = _timestamp(self.criteria[key]).astimezone(ZoneInfo("America/New_York")).isoformat()
        for key in ("theme", "underutilized"):
            if self.criteria.get(key):
                params[key] = "true"
        return params

    def missing_metadata(self, rows):
        """Count unknown metadata for enabled platform-only criteria, before pagination."""
        keys = [key for key in ("theme", "underutilized") if self.criteria.get(key)]
        if any(key.startswith("date_created_") for key in self.criteria):
            keys.append("date_created")
        counts = {}
        for row in rows:
            metadata = field_filter_metadata(row)
            for key in keys:
                if metadata[key] is None:
                    counts[key] = counts.get(key, 0) + 1
        return counts

    def matches(self, row):
        if self.field_type is not None and row.get("type") != self.field_type:
            return False
        if self.q not in (row["id"] + " " + str(row.get("description") or "")).casefold():
            return False
        for prefix, raw_key in (("coverage", "coverage"), ("date_coverage", "dateCoverage"), ("alpha_count", "alphaCount")):
            low, high = self.criteria.get(prefix + "_min"), self.criteria.get(prefix + "_max")
            if low is None and high is None:
                continue
            value = row.get(raw_key)
            if prefix == "alpha_count":
                if type(value) is not int or value < 0:
                    return False
            else:
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
                    return False
                # Compare in fraction units to avoid rounding the displayed percentage.
                low = low / 100 if low is not None else None
                high = high / 100 if high is not None else None
            if (low is not None and value < low) or (high is not None and value > high):
                return False
        metadata = field_filter_metadata(row)
        for key in ("theme", "underutilized"):
            if self.criteria.get(key) and metadata[key] is not True:
                return False
        low, high = self.criteria.get("date_created_from"), self.criteria.get("date_created_to")
        if low is not None or high is not None:
            value = _created(row)
            if (value is None or (low is not None and value < _timestamp(low))
                    or (high is not None and value >= _timestamp(high))):
                return False
        return True
