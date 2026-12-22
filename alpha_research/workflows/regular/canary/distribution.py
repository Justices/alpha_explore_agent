"""Evidence-bounded concentration diagnostics on immutable offline inputs."""
from collections import Counter, defaultdict
from datetime import date
import math
import re

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import is_sealed_state
from alpha_research.workflows.regular.canary.service import CanaryError, FIELD, SCOPE


REQUIRED = {"universe":"sector","signal":"field_value","weights":"portfolio_weight"}
CLAIMS = {"universe_complete", "signal_exhaustive", "weights_exhaustive"}
MAX_DATES = 366


def _number(text, *, nullable=False):
    if text == "" and nullable:
        return None
    if not isinstance(text, str) or not text.strip():
        raise CanaryError("evidence contains a missing numerical value")
    try:
        value = float(text)
    except ValueError as exc:
        raise CanaryError("evidence contains a nonnumeric value") from exc
    if not math.isfinite(value):
        raise CanaryError("evidence contains NaN or infinite value")
    return value


def _day(raw):
    if not isinstance(raw, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw) is None:
        raise CanaryError("invalid ISO date in evidence")
    try:
        date.fromisoformat(raw)
    except ValueError as exc:
        raise CanaryError("invalid calendar date in evidence") from exc
    return raw


def _identity(raw):
    if not isinstance(raw, str) or not raw or len(raw) > 128 or not raw.isprintable():
        raise CanaryError("invalid instrument identifier")
    return raw


def _round(value):
    return round(value, 8)


def _observed_equal_value_runs(dates, signal_by_date):
    """Lengths count consecutive export observations, not elapsed market days.

    A missing/non-null gap breaks the run; the same value reappearing after
    that gap does not establish that the signal stayed unchanged.
    """
    lengths = Counter()
    active = {}
    for day in dates:
        current = {}
        for instrument, value in signal_by_date[day].items():
            if value is None:
                continue
            previous = active.get(instrument)
            if previous is None:
                current[instrument] = (value, 1)
            elif previous[0] == value:
                current[instrument] = (value, previous[1] + 1)
            else:
                lengths[previous[1]] += 1
                current[instrument] = (value, 1)
        for instrument, (_, length) in active.items():
            if instrument not in current:
                lengths[length] += 1
        active = current
    for _, length in active.values():
        lengths[length] += 1
    return [
        {"consecutive_exported_observations": length, "run_count": count}
        for length, count in sorted(lengths.items())
    ]


def _measure(universe, signals, weights, completeness):
    universe_keys = set(universe)
    if not set(signals).issubset(universe_keys) or not set(weights).issubset(universe_keys):
        raise CanaryError("signal/weights contain an instrument outside the dated universe")
    dates = sorted({day for day, _ in universe})
    signals_dates = {day for day, _ in signals}
    weights_dates = {day for day, _ in weights}
    if signals_dates != set(dates) or weights_dates != set(dates):
        raise CanaryError("signal/weights dates do not match the provided universe")
    if completeness["signal_exhaustive"] and set(signals) != universe_keys:
        raise CanaryError("manifest claims exhaustive signal export but rows are missing")
    if not completeness["weights_exhaustive"]:
        # Normalizing only a portfolio subset gives misleading HHI/top-weight.
        weight_validity = "SAMPLE_ONLY_NO_PORTFOLIO_CONCENTRATION_INFERENCE"
    else:
        weight_validity = "EXHAUSTIVE_AS_ATTESTED_NOT_INDEPENDENTLY_VERIFIED"
    universe_by_date = defaultdict(list)
    weight_by_date = defaultdict(dict)
    signal_by_date = defaultdict(dict)
    for (day, instrument), sector in universe.items():
        universe_by_date[day].append((instrument, sector))
    for (day, instrument), value in weights.items():
        weight_by_date[day][instrument] = value
    for (day, instrument), value in signals.items():
        signal_by_date[day][instrument] = value
    per_date = []
    per_date_sector = []
    group_totals = defaultdict(lambda: [0, 0])
    normalized_weights = {}
    for day in dates:
        members = universe_by_date[day]
        nonnull = sum(signals.get((day, instrument)) is not None
                      and (day, instrument) in signals
                      for instrument, _ in members)
        sector_rows = defaultdict(lambda: [0, 0])
        sector_by_instrument = {}
        for instrument, sector in members:
            sector_by_instrument[instrument] = sector
            group_totals[sector][0] += 1
            sector_rows[sector][0] += 1
            if (day, instrument) in signals and signals[(day, instrument)] is not None:
                group_totals[sector][1] += 1
                sector_rows[sector][1] += 1
        for sector, (count, valid) in sorted(sector_rows.items()):
            per_date_sector.append({
                "date": day, "sector": sector,
                "universe_rows": count, "nonnull_signal_rows": valid,
                "nonnull_fraction": _round(valid / count),
            })
        day_weights = weight_by_date[day]
        try:
            gross = math.fsum(abs(v) for v in day_weights.values())
            net = math.fsum(day_weights.values())
        except OverflowError as exc:
            raise CanaryError("portfolio weight exposure overflows finite range") from exc
        if not math.isfinite(gross) or not math.isfinite(net):
            raise CanaryError("portfolio weight exposure is nonfinite")
        if gross <= 0:
            raise CanaryError("daily portfolio gross weight is zero")
        # A partial signal export cannot distinguish absent evidence from a
        # truly null source field, even if portfolio weights are exhaustive.
        source_field_weight_overlap = (
            _round(math.fsum(abs(value) for instrument, value in day_weights.items()
                            if signals.get((day, instrument)) is not None) / gross)
            if completeness["signal_exhaustive"] and
               completeness["weights_exhaustive"] else None
        )
        shares = sorted((abs(v) / gross for v in day_weights.values()), reverse=True)
        sector_gross = defaultdict(float)
        for instrument, value in day_weights.items():
            sector_gross[sector_by_instrument[instrument]] += abs(value) / gross
        sector_gross_shares = [
            {"sector": sector, "gross_weight_share": _round(share)}
            for sector, share in sorted(sector_gross.items())]
        hhi = sum(x * x for x in shares)
        normalized_weights[day] = {
            "max_gross_weight_share": _round(shares[0]),
            "top5_gross_weight_share": _round(sum(shares[:5])),
            "gross_weight_hhi": _round(hhi),
            "effective_gross_holdings": _round(1 / hhi),
            "gross_exposure_input_units": _round(gross),
            "net_exposure_input_units": _round(net),
            "portfolio_constituents_in_export": len(day_weights),
            "sector_gross_weight_shares": sector_gross_shares,
            "max_sector_gross_weight_share": _round(max(sector_gross.values())),
            "gross_weight_share_on_nonnull_source_field": source_field_weight_overlap,
            "gross_weight_share_on_missing_source_field": (
                _round(1 - source_field_weight_overlap)
                if source_field_weight_overlap is not None else None),
        }
        per_date.append({
            "date": day,
            "universe_rows": len(members),
            "signal_rows": sum((day, instrument) in signals for instrument, _ in members),
            "nonnull_signal_rows": nonnull,
            "nonnull_fraction_of_exported_universe": _round(nonnull / len(members)),
            "portfolio": normalized_weights[day] if completeness["weights_exhaustive"] else None,
        })
    sector_coverage = [
        {"sector": sec, "universe_instrument_dates": n,
         "nonnull_instrument_dates": valid,
         "nonnull_fraction": _round(valid / n)}
        for sec, (n, valid) in sorted(group_totals.items())
    ]
    # Only adjacent exported days are compared. No inference of market-day
    # cadence and no assumption that missing values were unchanged.
    updates = []
    for prior, following in zip(dates, dates[1:]):
        previous_values = signal_by_date[prior]
        next_values = signal_by_date[following]
        eligible = [
            inst for inst, value in previous_values.items()
            if value is not None and inst in next_values
            and next_values[inst] is not None]
        changes = sum(previous_values[inst] != next_values[inst]
                      for inst in eligible)
        updates.append({
            "from_date": prior, "to_date": following,
            "nonnull_pairs": len(eligible),
            "changed_pairs": changes,
            "change_fraction_of_comparable_pairs": (
                _round(changes / len(eligible)) if eligible else None),
        })
    full_scope_claimed = (completeness["universe_complete"]
                          and completeness["signal_exhaustive"])
    return {
        "dates": per_date,
        "by_sector": sector_coverage,
        "by_date_sector": per_date_sector,
        "signal_changes_between_exported_dates": updates,
        "observed_equal_value_runs": _observed_equal_value_runs(dates, signal_by_date),
        "signal_run_length_unit": "CONSECUTIVE_EXPORTED_DATES_NOT_MARKET_DAYS",
        "source_field_weight_overlap_interpretation": (
            "LOCAL_EXPORT_ASSOCIATION_NOT_PLATFORM_CAUSATION"
            if completeness["signal_exhaustive"] and
               completeness["weights_exhaustive"] else
            "INCOMPLETE_EXPORT_NO_WEIGHT_SIGNAL_OVERLAP_INFERENCE"),
        "coverage_interpretation": (
            "FULL_EXPORTED_UNIVERSE_AS_SELF_ATTESTED"
            if full_scope_claimed else "SAMPLE_ONLY_UNKNOWN_TRUE_UNIVERSE_COVERAGE"),
        "portfolio_interpretation": weight_validity,
        "date_count": len(dates),
        "date_range": [dates[0], dates[-1]],
        "actual_BRAIN_distribution_equivalence_verified": False,
        "concentrated_weight_RA_root_cause_established": False,
        "daily_cadence_verified": False,
    }



def _rows(kind, records):
    if not isinstance(records,list) or not 1 <= len(records) <= 2_000_000:
        raise CanaryError("invalid number of observations")
    result, dates = {}, set()
    for values in records:
        if not isinstance(values,list) or len(values) != 3:
            raise CanaryError("invalid observation")
        row = dict(zip(("date","instrument_id",REQUIRED[kind]),values,strict=True))
        day = _day(row["date"])
        instrument = _identity(row["instrument_id"])
        key = (day, instrument)
        if key in result:
            raise CanaryError("duplicate instrument-date evidence row")
        if "sector" in row:
            sector = row["sector"]
            if not sector or len(sector) > 128 or not sector.isprintable():
                raise CanaryError("invalid sector label")
            value = sector
        elif "field_value" in row:
            value = _number(row["field_value"], nullable=True)
        else:
            value = _number(row["portfolio_weight"])
        result[key] = value
        dates.add(day)
        if len(dates) > MAX_DATES:
            raise CanaryError("evidence spans too many dates")
    return result


def distribution_manifest(plan_id, alpha_id, records, sources, *, claims=None):
    if set(records) != set(REQUIRED):
        raise CanaryError("missing distribution inputs")
    return {"schema_version":1,"plan_id":plan_id,"alpha_id":alpha_id,"field_id":FIELD,
            "scope":dict(SCOPE),"source_descriptions":sources,
            "completeness":dict.fromkeys(CLAIMS,False) if claims is None else claims,
            "digests":{k:fingerprint_json(records[k]) for k in REQUIRED}}


def audit_distribution(journal, plan_id, alpha_id, records, manifest):
    """Compute from exact supplied observations. Never open a path or authorize a simulation."""
    common={"simulation_invoked":False,"simulation_authorized":False,"candidate_eligible":False,
            "alpha_submission_invoked":False,"source_provenance_verified":False,"model_invoked":False}
    missing = [name for name in REQUIRED if name not in records]
    if not manifest:
        missing.append("manifest")
    if missing:
        return {**common,"status":"DISTRIBUTION_EVIDENCE_MISSING","missing_inputs":missing,"computed_metrics":None}
    if not isinstance(manifest,dict):
        raise CanaryError("missing distribution manifest")
    claims,sources=manifest.get("completeness"),manifest.get("source_descriptions")
    if (not isinstance(claims,dict) or set(claims)!=CLAIMS or any(type(x) is not bool for x in claims.values())
            or not isinstance(sources,dict) or set(sources)!=set(REQUIRED)
            or any(not isinstance(v,str) or not v.strip() or len(v)>512 for v in sources.values())):
        raise CanaryError("missing source or completeness")
    expected=distribution_manifest(plan_id,alpha_id,records,sources,claims=claims)
    if manifest.get("digests")!=expected["digests"]:
        raise CanaryError("hash differs from manifest")
    if fingerprint_json(manifest)!=fingerprint_json(expected):
        raise CanaryError("manifest identity or scope is inconsistent")
    key="distribution:"+plan_id
    signature=fingerprint_json(manifest)
    values=[_rows(k,records[k]) for k in REQUIRED]
    metrics=_measure(*values,claims)
    report={**common,"computed_metrics":metrics,"manifest_sha256":signature,
            "status":"DISTRIBUTION_METRICS_COMPUTED_PROVENANCE_REVIEW_REQUIRED"}
    state={"request":{"research_id":key},"mode":"offline_mock","manifest":manifest,
           "records":records,"status":"complete","report":report}
    with journal.claim(key):
        prior=journal.read(key)
        if (fingerprint_json(manifest)!=signature or
            distribution_manifest(plan_id,alpha_id,records,sources,claims=claims)!=expected):
            raise CanaryError("evidence changed during offline audit")
        if prior is not None:
            if not is_sealed_state(prior) or prior.get("report")!=report or prior.get("records")!=records:
                raise CanaryError("report differs from prior evidence")
            return prior["report"]
        journal.save(state)
    return report
