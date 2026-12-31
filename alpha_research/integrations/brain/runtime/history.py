"""Read completed IS/OS definitions from one verified BRAIN session."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from alpha_research.domain.simulation_limits import SIMULATION_TERMINAL_FAILURES
from alpha_research.integrations.brain.common import PlatformError, path_component
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.simulation.platform_cache import observed_settings
from alpha_research.simulation.settings import simulation_payload


HISTORY_CAP = 1000
_ALIASES = {wire: key for key, wire in SETTING_KEYS.items()}
_INCOMPLETE = SIMULATION_TERMINAL_FAILURES | {"PENDING", "RUNNING", "SUBMITTING", "QUEUED"}


class HistoryUnavailable(PlatformError):
    """A missing page or an unresolvable time window prevents publication."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _read(channel, path):
    return channel.json(channel.request("GET", path))


def _page(channel, stage, start, end, offset):
    params = {"stage": stage, "order": "dateCreated", "limit": 50, "offset": offset,
              "dateCreated<": end.isoformat().replace("+00:00", "Z")}
    if start:
        params["dateCreated>"] = (start - timedelta(microseconds=1)).isoformat().replace("+00:00", "Z")
    try:
        page = _read(channel, "/users/self/alphas?" + urlencode(params))
    except PlatformError:
        raise HistoryUnavailable("HISTORY_PAGE_UNAVAILABLE") from None
    if (not isinstance(page, dict) or page.get("error") or page.get("partial") is True
            or type(page.get("count")) is not int or page["count"] < 0
            or not isinstance(page.get("results"), list) or len(page["results"]) > params["limit"]
            or not all(isinstance(row, dict) for row in page["results"])):
        raise HistoryUnavailable("HISTORY_PAGE_INCOMPLETE")
    return page


def _created(row):
    try:
        stamp = datetime.fromisoformat(row["dateCreated"])
        if stamp.utcoffset() is not None:
            return stamp.astimezone(timezone.utc)
    except (TypeError, KeyError, ValueError, OverflowError):
        pass
    raise HistoryUnavailable("HISTORY_WINDOW_UNRESOLVED")


def history_stage(channel, stage, cutoff):
    """Split a capped listing into half-open UTC intervals, keeping equal timestamps together."""
    windows = [(None, cutoff)]
    scanned = minimum = 0
    while windows:
        start, end = windows.pop()
        page = _page(channel, stage, start, end, 0)
        total = page["count"]
        if start is None:
            minimum = total
        if total >= HISTORY_CAP:
            if not page["results"]:
                raise HistoryUnavailable("HISTORY_PAGE_INCOMPLETE")
            start = start or _created(page["results"][0])
            middle = start + (end - start) / 2
            if not start < middle < end:
                raise HistoryUnavailable("HISTORY_WINDOW_UNRESOLVED")
            windows.extend(((middle, end), (start, middle)))
            continue
        offset = 0
        while True:
            rows = page["results"]
            if page["count"] != total or offset + len(rows) > total or (not rows and offset < total):
                raise HistoryUnavailable("HISTORY_PAGE_INCOMPLETE")
            for row in rows:
                if row.get("stage", stage) != stage:
                    raise HistoryUnavailable("HISTORY_SCOPE_MISMATCH")
                if start is not None or "dateCreated" in row:
                    created = _created(row)
                    if created >= end or (start is not None and created < start):
                        raise HistoryUnavailable("HISTORY_SCOPE_MISMATCH")
                yield row
            offset += len(rows)
            scanned += len(rows)
            if offset == total:
                if page.get("next") or page.get("complete") is False:
                    raise HistoryUnavailable("HISTORY_PAGE_INCOMPLETE")
                break
            page = _page(channel, stage, start, end, offset)
    if scanned < minimum:
        raise HistoryUnavailable("HISTORY_PAGE_INCOMPLETE")


def history_payload(alpha):
    """Keep explicit settings only, without inventing a missing test period."""
    if alpha.get("type") != "REGULAR" or not isinstance(alpha.get("settings"), dict):
        return None
    expression = alpha.get("regular")
    if isinstance(expression, dict):
        expression = expression.get("code")
    if not isinstance(expression, str) or not expression.strip():
        return None
    original = observed_settings(alpha["settings"])
    settings = {_ALIASES.get(k, k): v for k, v in original.items()}
    try:
        SimulationSettings.validate(settings)
    except PlatformError:
        return None
    payload = simulation_payload("REGULAR", settings, {"expression": expression})
    return payload if payload["settings"] == original else None


def _definition(channel, alpha, identity):
    if alpha.get("type") == "SUPER":
        return None, "SUPER"
    if alpha.get("status") in _INCOMPLETE:
        return None, "HISTORY_NOT_COMPLETE"
    payload = history_payload(alpha)
    if not payload:
        alpha = _read(channel, "/alphas/" + identity)
        if not isinstance(alpha, dict) or alpha.get("id") != identity:
            raise HistoryUnavailable("HISTORY_ALPHA_MISMATCH")
        if alpha.get("type") == "SUPER":
            return None, "SUPER"
        payload = history_payload(alpha)
        if alpha.get("status") in _INCOMPLETE:
            return None, "HISTORY_NOT_COMPLETE"
    return (payload, None) if payload else (None, "HISTORY_DEFINITION_INCOMPLETE")


def collect_history(channel, cutoff):
    """Read both stages completely before starting the fingerprint transaction."""
    scanned, seen, entries, unresolved = {}, set(), [], []
    duplicates = skipped = 0
    for stage in ("IS", "OS"):
        stage_ids = set()
        for alpha in history_stage(channel, stage, cutoff):
            identity = path_component(alpha.get("id"), "Alpha ID")
            if identity in stage_ids:
                raise HistoryUnavailable("HISTORY_DUPLICATE_ALPHA")
            stage_ids.add(identity)
            if identity in seen:
                duplicates += 1
                continue
            seen.add(identity)
            payload, reason = _definition(channel, alpha, identity)
            if payload:
                entries.append(dict(alpha_id=identity, stage=stage, payload=payload))
            else:
                skipped += 1
                if reason != "SUPER":
                    unresolved.append(dict(alpha_id=identity, stage=stage, reason=reason))
        scanned[stage] = len(stage_ids)
    channel.validate()
    return dict(cutoff=cutoff.isoformat(), scanned=scanned, entries=entries, eligible=len(entries),
                skipped=skipped, duplicate_across_stages=duplicates, unresolved=unresolved)
