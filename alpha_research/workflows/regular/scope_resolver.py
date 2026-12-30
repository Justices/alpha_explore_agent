"""Validate and resolve the effective Regular research scope."""

import math
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.scope import (
    regular_delay, exact_catalog_scope,
)
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.settings_validation import validate_test_period


def regular_settings(config, objective, decisions, batch, facts):
    return _settings(config, batch, facts["settings"], objective=objective, decisions=decisions)


def diagnostic_settings(config, batch, options):
    """Resolve the fixed diagnostic profile without granting any model calls."""
    return _settings(config, batch, options, objective="Field diagnostic preparation", diagnostic=True)


def _settings(config, batch, options, *, objective, decisions=None, diagnostic=False):
    resolver = RegularScopeResolver(gateway=None, config=config, decisions=decisions)
    resolver.validate_policy()
    resolver.validate_authorization()
    scope = {k: batch[k] for k in ("region", "universe", "delay", "dataset_id")}
    effective = resolver.resolve(objective, scope, options=options, dataset_id=scope["dataset_id"],
                                 identity=None if diagnostic else decisions.identity, diagnostic_only=diagnostic)
    return platform_settings(effective, probe=diagnostic)


class RegularScopeResolver:
    def __init__(self, *, gateway, config, decisions):
        self.gateway = gateway
        self.config = config
        self.decisions = decisions

    def validate_policy(self):
        configured = self.config.get("gate")
        if not isinstance(configured, dict):
            raise ResearchError("gate configuration is missing or invalid")
        legacy_defaults = {
            "risk_neutralized_sharpe_min",
            "risk_neutralized_fitness_min",
        }
        values = {}
        for name, default in DEFAULT_CONFIG["gate"].items():
            value = configured.get(name, default if name in legacy_defaults else None)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ResearchError(f"invalid gate threshold: {name}")
            try:
                finite = math.isfinite(value)
            except OverflowError:
                finite = False
            if not finite:
                raise ResearchError(f"invalid gate threshold: {name}")
            values[name] = value
        for name in (
            "turnover_min",
            "turnover_max",
            "prod_corr_max",
            "self_corr_max",
            "pairwise_corr_max",
        ):
            if not 0 <= values[name] <= 1:
                raise ResearchError(f"invalid gate threshold: {name}")
        if values["turnover_min"] > values["turnover_max"]:
            raise ResearchError("turnover_min exceeds turnover_max")

    def validate_authorization(self):
        mode = (self.config.get("auth") or {}).get("mode", "auto")
        if mode != "auto":
            raise ResearchError(
                f"authorization mode {mode} is not implemented for unattended execution"
            )

    def resolve(self, objective, scope_override=None, *, identity, options=None,
                dataset_id=None, dataset_scope_proof=None, diagnostic_only=False):
        scope = dict(self.config.get("scope") or {})
        for key, value in (scope_override or {}).items():
            if scope.get(key) is not None and scope[key] != value:
                raise ResearchError(f"fixed case scope conflicts with config: {key}")
            scope[key] = value
        if not scope.get("region"):
            raise ResearchError("Region is required before platform research")
        scope["delay"] = regular_delay(scope.get("delay"))
        if options is None:
            options = self.gateway.call(
                "get_platform_setting_options", include_schema=True
            )
        combos = (
            options.get("instrument_options") if isinstance(options, dict) else None
        )
        if not isinstance(combos, list) or not combos:
            raise ResearchError("live platform setting options unavailable")
        effective = dict(scope)
        if effective.get("test_period") is None:
            effective.pop("test_period", None)
            effective.pop("_test_period_evidence", None)
        schema = options.get("simulation_settings_schema")
        if schema is None:
            schema = self.gateway.call("get_simulation_settings_schema")
        if not isinstance(schema, dict):
            raise ResearchError("live simulation settings schema unavailable")
        setting_schema_keys = {
            "decay": "decay",
            "truncation": "truncation",
            "pasteurization": "pasteurization",
            "unit_handling": "unitHandling",
            "nan_handling": "nanHandling",
            "max_trade": "maxTrade",
        }
        selected_keys = ("universe", "delay", "neutralization", *setting_schema_keys)
        if diagnostic_only:
            if not effective.get("universe") or not dataset_id:
                raise ResearchError("field prestudy requires a fixed universe and Dataset")
            defaults = {"neutralization": "NONE", "decay": 0, "truncation": 0.08,
                        "pasteurization": "ON", "unit_handling": "VERIFY", "nan_handling": "OFF", "max_trade": "OFF"}
            for key, value in defaults.items():
                if effective.get(key) is None:
                    effective[key] = value
            effective["_settings_reason"] = "Explicit diagnostic-only defaults; validate against live schema"
        if any(effective.get(key) is None for key in selected_keys):
            if diagnostic_only:
                raise ResearchError("incomplete diagnostic settings")
            if dataset_scope_proof is not None:
                self._validate_dataset_proof(scope, dataset_id, dataset_scope_proof)
            selected = (
                _decision := self.decisions.decide(
                    "select_scope",
                    {
                        "objective": objective,
                        "supplied_scope": scope,
                        "supported_combinations": combos,
                        "supported_settings_schema": {
                            key: schema.get(platform_key)
                            for key, platform_key in setting_schema_keys.items()
                        },
                        "missing_settings": [
                            key for key in selected_keys if effective.get(key) is None
                        ],
                    },
                    identity=identity,
                )
            ).decision
            if (
                not isinstance(selected.get("reason"), str)
                or not selected["reason"].strip()
            ):
                raise ResearchError(
                    "effective setting selection needs an economic reason"
                )
            effective["_settings_reason"] = selected["reason"]
            for key in selected_keys:
                if effective.get(key) is None:
                    effective[key] = selected.get(key)
            missing = [key for key in selected_keys if effective.get(key) is None]
            if missing:
                raise ResearchError(
                    "missing effective scope settings: " + ", ".join(missing)
                )
        selected_row = next(
            (
                row
                for row in combos
                if isinstance(row, dict)
                and row.get("InstrumentType") == "EQUITY"
                and row.get("Region") == effective["region"]
                and row.get("Delay") == effective.get("delay")
                and effective.get("universe") in (row.get("Universe") or [])
                and effective.get("neutralization") in (row.get("Neutralization") or [])
            ),
            None,
        )
        if selected_row is None:
            raise ResearchError("effective scope is not a live supported combination")
        effective["_supported_neutralizations"] = selected_row["Neutralization"]
        for key in ("decay", "truncation"):
            rule = schema.get(key)
            value = effective.get(key)
            expected = int if key == "decay" else (int, float)
            if (
                not isinstance(rule, dict)
                or not isinstance(value, expected)
                or isinstance(value, bool)
                or not isinstance(rule.get("minValue"), (int, float))
                or not isinstance(rule.get("maxValue"), (int, float))
                or not rule["minValue"] <= value <= rule["maxValue"]
            ):
                raise ResearchError(f"{key} out of range for live simulation settings")
        for key, platform_key in (
            ("pasteurization", "pasteurization"),
            ("unit_handling", "unitHandling"),
            ("nan_handling", "nanHandling"),
            ("max_trade", "maxTrade"),
        ):
            rule = schema.get(platform_key)
            choices = rule.get("choices") if isinstance(rule, dict) else None
            if not isinstance(choices, list) or effective.get(key) not in {
                row.get("value") for row in choices if isinstance(row, dict)
            }:
                raise ResearchError(f"{key} is not a live supported setting")
        for key in (
            "decay",
            "truncation",
            "pasteurization",
            "unit_handling",
            "nan_handling",
            "max_trade",
        ):
            if effective.get(key) is None:
                raise ResearchError(f"missing effective scope setting: {key}")
        if effective.get("test_period") is not None:
            effective["_test_period_evidence"] = validate_test_period(
                effective["test_period"], schema.get("testPeriod")
            )
        return effective

    def _validate_dataset_proof(self, scope, dataset_id, proof):
        """Validate scope without fetching catalogs unused by setting selection.

        Preparation captures the field/operator evidence once, bound to the
        selected Dataset and effective settings, before expression construction.
        """
        if (not dataset_id or not isinstance(proof, dict)
                or proof.get("dataset_id") != dataset_id
                or not all(scope.get(key) is not None for key in ("region", "delay", "universe"))
                or exact_catalog_scope(proof.get("detail_scope"), scope) is None):
            raise ResearchError("Campaign Dataset evidence does not match the exact scope")
