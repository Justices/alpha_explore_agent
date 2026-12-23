"""System-owned research defaults with a user-selectable research Scope.

Scope and the bounded field-diagnostic budget are configurable. Gate thresholds, preference
criteria, authentication mechanism, knowledge layout and model governance are
owned by the application and reconstructed from DEFAULT_CONFIG on load.
"""
import copy
import json
import math
from pathlib import Path

from alpha_research.agents.registry import load_role_profile


DEFAULT_CONFIG = {
    "scope": {
        "region": None,
        "dataset_id": None,
        "category": None,
        "universe": None,
        "delay": None,
        "decay": None,
        "neutralization": None,
        "truncation": None,
        "pasteurization": None,
        "unit_handling": None,
        "nan_handling": None,
        "test_period": None,
        "max_trade": None,
        "is_start": None,
        "is_end": None,
    },
    "gate": {
        "sharpe_min": 1.58,
        "china_sharpe_min": 2.08,
        "fitness_min": 1.0,
        "two_year_sharpe_min": 1.60,
        "margin_min": 0.0005,
        "risk_neutralized_sharpe_min": 1.0,
        "risk_neutralized_fitness_min": 0.7,
        "turnover_min": 0.05,
        "turnover_max": 0.30,
        "prod_corr_max": 0.70,
        "self_corr_max": 0.70,
        "pairwise_corr_max": 0.40,
    },
    "preferred": {
        "sharpe_min": 1.25,
        "fitness_min": 1.0,
        "turnover_min": 0.01,
        "turnover_max": 0.70,
        "weight_max": 0.10,
        "require_sub_universe_pass": True,
    },
    "probe": {"windows": [5, 66]},
    "field_diagnostics": {"max_probes": 0, "production_reserve": 3, "ttl_days": 7},
    "exec": {"multisim_wait_threshold_s": 1200},
    "review_freshness_seconds": 3600,
    "auth": {"mode": "auto", "credential_env": "BRAIN_CREDENTIALS_FILE"},
    "model": load_role_profile(),
    "knowledge": {},
    "model_governance": {
        # These values retain the identity of existing sealed configurations
        # and call ledgers. They are historical metadata, not execution caps;
        # effective call/token limits are always None (statistics only).
        "max_calls": 80,
        "max_reported_tokens": 250000,
        "failover": "manual",
    },
}

# Scope and bounded diagnostic policy are user-controlled; gates remain system-owned.
SCOPE_KEYS = {"scope"}


class ConfigError(ValueError):
    """The persisted research Scope is malformed or unsupported."""


def default_config() -> dict:
    """Return an isolated copy of the canonical system defaults."""
    return copy.deepcopy(DEFAULT_CONFIG)


def _canonical_config(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("research configuration must be a JSON object")
    scope = raw.get("scope")
    if scope is None:
        scope = {}
    if not isinstance(scope, dict):
        raise ConfigError("research configuration scope must be an object")
    unknown = set(scope) - set(DEFAULT_CONFIG["scope"])
    if unknown:
        raise ConfigError(
            "unsupported research scope keys: " + ", ".join(sorted(unknown)))
    for key, value in scope.items():
        if isinstance(value, (dict, list)):
            raise ConfigError(f"research scope value must be scalar: {key}")
        if isinstance(value, float) and not math.isfinite(value):
            raise ConfigError(f"research scope value must be finite: {key}")
    effective = default_config()
    effective["scope"].update(scope)
    from alpha_research.workflows.regular.field_probe_plan import diagnostic_policy
    try:
        effective["field_diagnostics"] = diagnostic_policy(raw.get("field_diagnostics"))
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    return effective


def load_config(path=None, *, initialize=True) -> dict:
    """Read deployment defaults. Only a task admission persists effective settings."""
    if path is None:
        return default_config()
    target = Path(path)
    if target.is_symlink() or target.parent.is_symlink():
        raise ConfigError("research configuration symlinks are forbidden")
    if not target.is_file():
        if target.exists() or not initialize:
            raise FileNotFoundError(f"research configuration file not found: {target}")
        return default_config()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"research configuration is unreadable: {target}") from exc
    return _canonical_config(raw)


def backtest_settings(cfg: dict) -> dict:
    """The settings dict handed to simulation calls, from the selected Scope."""
    scope = cfg["scope"]
    return {
        "region": scope["region"],
        "universe": scope["universe"],
        "delay": scope["delay"],
        "decay": scope["decay"],
        "neutralization": scope["neutralization"],
        "truncation": scope["truncation"],
        "pasteurization": scope["pasteurization"],
        "start_date": scope["is_start"],
        "end_date": scope["is_end"],
    }
