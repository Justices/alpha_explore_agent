"""Pure, explanation-only projections of observed research evidence.

These observations never grant qualification or prove an economic cause.
Unknown checks and missing measurements remain visible.
"""
import math


METRICS = ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin",
           "two_year_sharpe", "coverage", "longCount", "shortCount")
PERFORMANCE = {
    "sharpe", "fitness", "margin", "turnover", "two_year_sharpe",
    "LOW_SHARPE", "LOW_FITNESS", "LOW_MARGIN", "HIGH_TURNOVER", "LOW_TURNOVER",
    "LOW_RETURNS", "LOW_2Y_SHARPE", "risk_neutralized_sharpe", "risk_neutralized_fitness",
}
ROBUSTNESS = {
    "two_year_sharpe", "LOW_2Y_SHARPE", "IS_LADDER_SHARPE", "CONCENTRATED_WEIGHT",
    "LOW_SUB_UNIVERSE_SHARPE", "LOW_ROBUST_UNIVERSE_SHARPE",
    "LOW_ROBUST_UNIVERSE_RETURNS", "LOW_AFTER_COST_ILLIQUID_UNIVERSE_SHARPE",
    "LOW_INVESTABILITY_CONSTRAINED_SHARPE", "LOW_GLB_AMER_SHARPE",
    "LOW_GLB_APAC_SHARPE", "LOW_GLB_EMEA_SHARPE", "LOW_ASI_JPN_SHARPE",
}
CORRELATION = {"local_self_correlation", "self_correlation", "prod_correlation",
               "SELF_CORRELATION", "PROD_CORRELATION"}


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def _correlation(value):
    number = _finite(value)
    return number if number is not None and -1 <= number <= 1 else None


class ResearchDiagnostics:
    """Interpret observed failures and measurements without qualification authority."""

    def checks(self, details):
        block = details.get("is") or {}
        rows = block.get("checks") if isinstance(block, dict) else None
        return [{key: row[key] for key in ("name", "result", "value", "limit") if key in row}
                for row in rows or [] if isinstance(row, dict)] if isinstance(rows, list) else []


    def metrics(self, details):
        block = details.get("is") or {}
        if not isinstance(block, dict):
            return {}
        result = {key: _finite(block.get(key)) for key in METRICS
                  if _finite(block.get(key)) is not None}
        for key in ("max_weight", "maxWeight", "weight"):
            if _finite(block.get(key)) is not None:
                result["max_weight"] = abs(block[key])
                break
        for check in self.checks(details):
            key = {"LOW_2Y_SHARPE": "two_year_sharpe",
                   "CONCENTRATED_WEIGHT": "max_weight"}.get(check.get("name"))
            if key and key not in result and _finite(check.get("value")) is not None:
                result[key] = check["value"]
        risk = block.get("riskNeutralized")
        if isinstance(risk, dict):
            for key in ("sharpe", "fitness"):
                if _finite(risk.get(key)) is not None:
                    result["risk_neutralized_" + key] = risk[key]
        return result


    def annual(self, payload):
        if payload is None:
            return {"status": "not_measured", "reason": "yearly_stats_unavailable"}
        try:
            partial = False
            if isinstance(payload, dict):
                names = [row["name"] for row in payload["schema"]["properties"]]
                if len(set(names)) != len(names):
                    raise ValueError("duplicate columns")
                rows = [dict(zip(names, row, strict=True)) for row in payload["records"]]
                count = payload.get("count", len(rows))
                if type(count) is not int or count < len(rows):
                    raise ValueError("invalid yearly count")
                partial = bool(payload.get("next")) or count != len(rows)
            elif isinstance(payload, list):
                rows = payload
            else:
                raise ValueError("invalid yearly recordset")
            observed, years = [], set()
            for row in rows:
                year = row["year"]
                # BRAIN's type=year column uses four-digit JSON strings.
                # Normalize before duplicate checks, without altering raw evidence.
                if (isinstance(year, str) and len(year) == 4
                        and year.isascii() and year.isdecimal()):
                    year = int(year)
                if type(year) is not int or not 1900 <= year <= 9999 or year in years:
                    raise ValueError("invalid or duplicate year")
                years.add(year)
                item = {"year": year}
                for key in ("sharpe", "pnl", "returns", "turnover"):
                    if key in row and row[key] is not None:
                        value = _finite(row[key])
                        if value is None:
                            raise ValueError("non-finite annual metric")
                        item[key] = value
                if len(item) == 1:
                    raise ValueError("year has no measurements")
                observed.append(item)
            observed.sort(key=lambda row: row["year"])
            pnl = [abs(row["pnl"]) for row in observed if "pnl" in row]
            return {"status": "partial" if partial else "observed" if len(observed) >= 2 else "insufficient_history",
                    "years": observed, "year_count": len(observed),
                    "largest_absolute_pnl_share": (max(pnl) / sum(pnl)
                        if not partial and len(pnl) == len(observed) and pnl and sum(pnl) > 0 else None),
                    "limitations": ["annual_sharpes_are_not_averaged", "no_causal_or_oos_proof"]}
        except (KeyError, TypeError, ValueError):
            return {"status": "unresolved", "reason": "yearly_stats_unreadable"}


    def correlations(self, verdict, raw=None):
        parsed = verdict.get("correlations") or {}
        refs = verdict.get("evidence_refs")
        refs = refs if isinstance(refs, dict) else {}
        local = verdict.get("local_self_correlation") or refs.get("local_self_correlation") or {}
        if not isinstance(parsed, dict):
            parsed = {}
        if not isinstance(local, dict):
            local = {}
        result = {}
        for label, key in (("production", "prod"), ("platform_self", "self")):
            value = _correlation(parsed.get(key))
            result[label] = {"status": "observed" if value is not None else "not_measured",
                             "value": value, "counterparts": [], "counterparts_status": "not_supplied"}
        pairs = parsed.get("pairwise") or {}
        pairs = [(key, value) for key, value in pairs.items()
                 if isinstance(key, str) and _correlation(value) is not None] if isinstance(pairs, dict) else []
        pairs.sort(key=lambda item: abs(item[1]), reverse=True)
        result["pairwise"] = dict(pairs[:5])
        result["pairwise_omitted_count"] = max(0, len(pairs) - 5)
        value = _correlation(local.get("value"))
        rows = local.get("comparisons")
        comparisons = [
            {key: row[key] for key in ("alpha_id", "correlation", "observations") if key in row}
            for row in (rows if isinstance(rows, list) else []) if isinstance(row, dict)
            and isinstance(row.get("alpha_id"), str) and _correlation(row.get("correlation")) is not None
        ]
        comparisons.sort(key=lambda row: abs(row["correlation"]), reverse=True)
        result["local_self"] = {
            "status": "observed" if value is not None else "not_measured", "value": value,
            **{key: local[key] for key in ("limit", "complete", "comparison_count", "window_years") if key in local},
            "audit_status": local.get("status"), "counterparts": comparisons[:5],
            "counterparts_status": "observed" if isinstance(rows, list) else "unresolved",
            "omitted_counterpart_count": max(0, len(comparisons) - 5),
        }
        checks = raw.get("checks") if isinstance(raw, dict) else None
        for label, key in (("production", "production"), ("platform_self", "self")):
            block = checks.get(key) if isinstance(checks, dict) else None
            data = block.get("correlation_data") if isinstance(block, dict) else None
            if not isinstance(data, dict):
                continue
            try:
                columns = [item["name"] for item in data["schema"]["properties"]]
                if len(set(columns)) != len(columns):
                    raise ValueError("duplicate columns")
                id_key = next(key for key in ("alphaId", "alpha", "id") if key in columns)
                rows = [dict(zip(columns, row, strict=True)) for row in data["records"]]
                peers = [{"alpha_id": row[id_key], "correlation": row["correlation"]} for row in rows
                         if isinstance(row.get(id_key), str) and _correlation(row.get("correlation")) is not None]
            except (KeyError, TypeError, ValueError, StopIteration):
                result[label]["counterparts_status"] = "unresolved"
                continue
            peers.sort(key=lambda row: abs(row["correlation"]), reverse=True)
            result[label].update(counterparts=peers[:5], omitted_counterpart_count=max(0, len(peers) - 5),
                                 counterparts_status="partial" if data.get("next") or len(peers) != data.get("count", len(rows)) else "observed")
        return result

    def analyze(self, *, verdict, details, yearly_stats=None, correlation_raw=None):
        failures = list(dict.fromkeys(verdict.get("failures") or []))
        pending = list(dict.fromkeys(verdict.get("pending") or []))
        checks = self.checks(details)
        # Platform FAILs are observations; WARNING/PENDING must not become failures.
        observed_failures = failures + ["ra:" + row["name"] for row in checks
            if isinstance(row.get("name"), str) and row.get("result") == "FAIL"
            and "ra:" + row["name"] not in failures]
        groups = {key: [] for key in ("performance", "correlation", "robustness")}
        unknown = []
        for failure in observed_failures:
            code = failure.split(":", 1)[-1] if failure.startswith(("ra:", "platform_check:")) else failure
            matched = False
            for category, condition in (
                ("performance", code in PERFORMANCE),
                ("correlation", code in CORRELATION or code.startswith("pairwise:")),
                ("robustness", code in ROBUSTNESS),
            ):
                if condition:
                    groups[category].append(failure)
                    matched = True
            if not matched:
                unknown.append(failure)
        categories = [key for key, value in groups.items() if value]
        metrics = self.metrics(details)
        return {"schema_version": 1, "qualification_status": verdict.get("status"),
                "primary_blocker": (categories[0] if categories else "unclassified" if unknown
                                    else "evidence_pending" if pending else None),
                "categories": categories, "category_failures": groups,
                "failures": failures, "pending": pending, "unclassified_failures": unknown,
                "evidence_state": "partial" if pending or unknown else "available",
                "metrics": metrics, "checks": checks, "overfitting_proven": False,
                "correlations": self.correlations(verdict, correlation_raw),
                "robustness": {
                    "time_stability": self.annual(yearly_stats),
                    "concentration": {"status": "observed" if "max_weight" in metrics else "not_measured",
                                      "max_weight": metrics.get("max_weight"), "top_ten_weight": None},
                    "parameter_sensitivity": {"status": "not_measured"},
                }}
