"""Shared domain limits for deterministic field diagnostic planning."""

# One canonical diagnostic template budget per selected field.
MAX_PROBES_PER_FIELD = 12
MAX_FIELDS_PER_PRESTUDY = 100
MAX_PRESTUDY_DATASETS = 16
MAX_PRESTUDY_SIMULATIONS = MAX_FIELDS_PER_PRESTUDY * MAX_PROBES_PER_FIELD
DEFAULT_DIAGNOSTIC_POLICY = {"max_probes": 0, "production_reserve": 3, "ttl_days": 7}

# Field diagnostic evidence IDs and mandatory dimensions are domain contracts.
FIELD_EVIDENCE_KEYS = {
    "nominal_coverage": "coverage",
    "usable_observations": "zeroFraction",
}
REQUIRED_FIELD_DIMENSIONS = ("nominal_coverage",)
