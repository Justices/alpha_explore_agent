"""Shared domain limits for deterministic field diagnostic planning."""

# One canonical diagnostic template budget per selected field.
MAX_PROBES_PER_FIELD = 12
MAX_FIELDS_PER_PRESTUDY = 100
MAX_PRESTUDY_DATASETS = 16
MAX_PRESTUDY_SIMULATIONS = MAX_FIELDS_PER_PRESTUDY * MAX_PROBES_PER_FIELD
