"""Discover Regular scope from current or frozen catalogs without choosing defaults."""

from datetime import datetime, timezone

from alpha_research.domain.catalog import dataset_category, category_matches


class ScopeDiscoveryError(ValueError):
    pass


SCOPE_KEYS = ("region", "delay", "universe")


def regular_delay(value):
    if value is not None and (type(value) is not int or value != 1):
        raise ScopeDiscoveryError("Regular research supports Delay 1 only")
    return 1


def exact_catalog_scope(row, scope):
    if isinstance(row, dict) and all(row.get(key) == scope[key] for key in SCOPE_KEYS):
        return {key: row[key] for key in SCOPE_KEYS}
    return None


def discover_regular_scope(gateway, *, region, dataset_ids=None, category=None,
                           delay=None, universe=None, options=None):
    """Return every proven eligible Dataset/Delay/Universe combination.

    A supplied Dataset or Category whose eligibility cannot be proved is
    unresolved, never substituted with a different Dataset.
    """
    if not isinstance(region, str) or not region:
        raise ScopeDiscoveryError("Region is required")
    delay = regular_delay(delay)
    if dataset_ids is not None:
        if (not isinstance(dataset_ids, list) or not dataset_ids or
                any(not isinstance(item, str) or not item for item in dataset_ids) or
                len(set(dataset_ids)) != len(dataset_ids)):
            raise ScopeDiscoveryError("dataset_ids must be a nonempty unique list")
    if options is None:
        options = gateway.call("get_platform_setting_options")
    rows = options.get("instrument_options") if isinstance(options, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ScopeDiscoveryError("platform settings are unavailable")
    settings = []
    for row in rows:
        if not isinstance(row, dict) or row.get("InstrumentType") != "EQUITY":
            continue
        if row.get("Region") != region:
            continue
        current_delay = row.get("Delay")
        if current_delay != delay:
            continue
        universes = row.get("Universe")
        if not isinstance(universes, list):
            raise ScopeDiscoveryError("platform Universe choices are unreadable")
        for current_universe in universes:
            if universe is None or current_universe == universe:
                settings.append((current_delay, current_universe))
    settings = sorted(set(settings), key=lambda item: (str(item[0]), item[1]))
    if not settings:
        available = sorted({
            value for row in rows
            if isinstance(row, dict) and row.get("InstrumentType") == "EQUITY"
            and row.get("Region") == region and row.get("Delay") == delay
            for value in row.get("Universe", []) if isinstance(value, str)})
        raise ScopeDiscoveryError(
            f"no platform-valid settings match Region={region!r}, Delay={delay}, "
            f"Universe={universe!r}; available Universes: {available}")

    discovered = {}
    unresolved = []
    catalogs = []
    for current_delay, current_universe in settings:
        scope = {"instrument_type": "EQUITY", "region": region,
                 "delay": current_delay, "universe": current_universe}
        catalog = gateway.call("get_datasets", **scope)
        if not isinstance(catalog, list):
            unresolved.append({"scope": scope, "reason": "dataset_catalog_unavailable",
                               "catalog_error_code": "CATALOG_INVALID_PAGE"})
            continue
        catalogs.append({"scope": scope, "count": len(catalog)})
        by_id = {item.get("id"): item for item in catalog
                 if isinstance(item, dict) and isinstance(item.get("id"), str)}
        selected_ids = dataset_ids if dataset_ids is not None else sorted(by_id)
        for dataset_id in selected_ids:
            catalog_row = by_id.get(dataset_id)
            if catalog_row is None:
                # An exact, complete catalog excludes only this Universe.
                continue
            category_value = catalog_row.get("category")
            actual_category = dataset_category(category_value)
            evidence = exact_catalog_scope(catalog_row, scope)
            if actual_category is None:
                unresolved.append({"dataset_id": dataset_id, "scope": scope,
                                   "reason": "category_unverified"})
                continue
            if category is not None and not category_matches(category_value, category):
                continue
            if evidence is None:
                unresolved.append({"dataset_id": dataset_id, "scope": scope,
                                   "reason": "dataset_scope_unverified"})
                continue
            discovered.setdefault(dataset_id, {
                "dataset_id": dataset_id, "category": actual_category,
                "combinations": []})["combinations"].append({
                    "region": region, "delay": current_delay,
                    "universe": current_universe, "category": actual_category, "detail_scope": evidence,
                    "scope_evidence_source": "exact_catalog",
                    "dataset_description": catalog_row.get("description") or None})
    if dataset_ids and len(catalogs) == len(settings):
        uncertain = {issue.get("dataset_id") for issue in unresolved}
        for dataset_id in dataset_ids:
            if dataset_id not in discovered and dataset_id not in uncertain:
                unresolved.append({"dataset_id": dataset_id, "reason": "NO_VALID_COMBINATION"})
    if not discovered and not unresolved:
        unresolved.append({"reason": "no_eligible_dataset_confirmed"})
    return {"region": region, "requested": {
                "dataset_ids": dataset_ids, "category": category,
                "delay": delay, "universe": universe},
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "datasets": [discovered[key] for key in (dataset_ids or sorted(discovered))
                         if key in discovered],
            "unresolved": unresolved, "catalogs": catalogs,
            "coverage_complete": not unresolved}
