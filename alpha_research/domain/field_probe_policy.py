"""Shared domain limits for deterministic field diagnostic planning."""

# One canonical diagnostic template budget per selected field.
MAX_PROBES_PER_FIELD = 12
MAX_FIELDS_PER_PRESTUDY = 100
MAX_PRESTUDY_DATASETS = 16
MAX_PRESTUDY_SIMULATIONS = MAX_FIELDS_PER_PRESTUDY * MAX_PROBES_PER_FIELD
DEFAULT_DIAGNOSTIC_POLICY = {"max_probes": 0, "production_reserve": 3, "ttl_days": 7}


def valid_probe_ttl(days):
    return type(days) is int and 1 <= days <= 365
